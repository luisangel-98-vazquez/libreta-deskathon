"""Orquestador: el recorrido de un mensaje por los agentes (ORQ-01).

Cada paso registra su evento para el panel (`datos` según docs/contratos.md). Pasos:

1. Recepcionista.alta_o_buscar por teléfono; si es nuevo, textos.BIENVENIDA y fin.
2. Botón guardar:<id> -> movimientos.aprobar                   [aprobacion, respuesta]
   Botón corregir:<id> -> textos.PEDIR_CORRECCION; la próxima nota corrige ese movimiento.
3. Audio -> canal.descargar_audio (en esta misma tarea: la URL de WhatsApp caduca en 5 min)
   -> stt.transcribir                                          [transcripcion]
4. Recepcionista.clasificar(texto)                             [intencion]
   pregunta_identidad -> textos.QUIEN_SOY.
5a. registrar_cargo / registrar_abono:
    Escucha.extraer                                            [extraccion]
    completar.completar_precios                                [completado_con_historial]
    movimientos.datos_calculo (suma con contador.py)           [calculo]
    movimientos.crear_borrador + canal.enviar_botones          [borrador, respuesta]
5b. consultar: Memoria.responder                               [consulta, respuesta]
5c. corregir: Escucha.extraer + movimientos.corregir sobre el último movimiento vigente.
5d. otro, o Escucha no pudo leer la nota: textos.NO_ENTENDI.

La única pregunta: si falta un precio nuevo (PRODUCTO_NUEVO), el cliente (o hay varios
parecidos) o el monto, se pregunta UNA vez y la nota queda pendiente en memoria del proceso
(`VIGENCIA_PENDIENTE_S`). La respuesta del dueño se une al texto de la nota y vuelve a pasar por
Escucha: el LLM extrae, el código suma, y nada se inventa. Una pregunta sobre saldos no borra la
nota pendiente.

Errores esperados: registran `error` con {paso, detalle: nombre de la excepción} (nunca trazas
ni llaves) y el dueño recibe un texto de app/textos.py. Lo inesperado sube a quien llamó
(app/main.py y scripts/telegram_polling.py lo registran igual).
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlmodel import Session, select

from app import contador, eventos, textos
from app.agentes import escucha, memoria, recepcionista
from app.canales.base import Canal
from app.canales.telegram import Telegram, TelegramError
from app.canales.whatsapp import WhatsApp, WhatsAppError
from app.config import config
from app.contratos import (
    Boton,
    Concepto,
    EstadoMovimiento,
    Extraccion,
    Intencion,
    MensajeEntrante,
    TipoEvento,
    TipoMensaje,
    TipoMovimiento,
)
from app.db import Audio, Cliente, Movimiento, Negocio, Precio, engine
from app.ia import llm, stt  # por módulo: los fixtures de tests/fakes.py los reemplazan
from app.libreta import completar, movimientos
from app.libreta.movimientos import (
    ClienteAmbiguo,
    ClienteFaltante,
    MontoFaltante,
    MovimientoNoAprobable,
    MovimientoNoEncontrado,
    MovimientoYaAnulado,
)

log = logging.getLogger("libreta.orquestador")

CARPETA_AUDIOS = Path("audios")  # ignorada por git
VIGENCIA_PENDIENTE_S = 10 * 60
MAX_PREGUNTAS = 1  # la regla es UNA sola pregunta por nota
GIRO_POR_DEFECTO = "tiendita"
_MAX_VOCABULARIO = 40
_MAX_ENTENDIDO = 80

_FABRICAS_CANAL: dict[str, Callable[[], Canal]] = {"whatsapp": WhatsApp, "telegram": Telegram}
_REGISTRABLES = (Intencion.registrar_cargo, Intencion.registrar_abono)
_INTENCION_POR_TIPO = {
    TipoMovimiento.cargo: Intencion.registrar_cargo,
    TipoMovimiento.abono: Intencion.registrar_abono,
}

# Excepciones que se contestan con una pregunta y dejan la nota pendiente.
_PREGUNTAS = (contador.PrecioFaltante, ClienteAmbiguo, ClienteFaltante, MontoFaltante)


class MovimientoYaGuardado(ValueError):
    """Sólo se corrigen borradores: lo aprobado no se anula sin que el dueño pulse Guardar."""


class _NoEsNotaCompleta(Exception):
    """Interna: el mensaje solo no es una nota que se pueda anotar."""


class SinBorradores(MovimientoNoEncontrado):
    """El dueño quiere corregir, pero no hay ningún borrador por guardar."""


_NOTA_NO_VIGENTE = (MovimientoNoEncontrado, MovimientoNoAprobable, MovimientoYaAnulado)
_ERRORES_DE_CANAL = (WhatsAppError, TelegramError)


class BotonDesconocido(ValueError):
    """El id del botón no es `<accion>:<movimiento_id>` con una acción conocida."""


# ---------------------------------------------------------------------------------------------
# Estado de un mensaje y notas pendientes
# ---------------------------------------------------------------------------------------------
@dataclass
class _Turno:
    s: Session
    canal: Canal
    mensaje: MensajeEntrante
    negocio: Negocio | None = None
    paso: str = "recepcionista"
    audio: Audio | None = None
    nota: tuple[str, int | None] | None = None  # (texto, id a corregir) de la nota en curso
    preguntas_previas: int = 0  # preguntas ya hechas por la nota pendiente que se completa

    @property
    def negocio_id(self) -> int | None:
        return self.negocio.id if self.negocio else None

    @property
    def clave(self) -> tuple[str, str]:
        return self.mensaje.canal, self.mensaje.telefono.strip()


@dataclass
class _Pendiente:
    texto: str
    corrige_id: int | None
    creado: float
    preguntas: int = 0


_pendientes: dict[tuple[str, str], _Pendiente] = {}


def _pendiente_vigente(t: _Turno) -> _Pendiente | None:
    pendiente = _pendientes.get(t.clave)
    if pendiente and time.monotonic() - pendiente.creado > VIGENCIA_PENDIENTE_S:
        _pendientes.pop(t.clave, None)
        return None
    return pendiente


def _guardar_pendiente(t: _Turno, texto: str, corrige_id: int | None, preguntas: int = 0) -> None:
    _pendientes[t.clave] = _Pendiente(texto, corrige_id, time.monotonic(), preguntas)


def _olvidar_pendiente(t: _Turno) -> None:
    _pendientes.pop(t.clave, None)


def olvidar_pendientes() -> None:
    """Borra todas las notas pendientes (pruebas y reinicio de la demo)."""
    _pendientes.clear()


# ---------------------------------------------------------------------------------------------
# Entrada
# ---------------------------------------------------------------------------------------------
def _canal_para(nombre: str) -> Canal:
    try:
        return _FABRICAS_CANAL[nombre]()
    except KeyError:
        raise ValueError(f"Canal desconocido: {nombre!r}") from None


async def procesar(
    mensaje: MensajeEntrante, canal: Canal | None = None, s: Session | None = None
) -> None:
    """Lleva un mensaje de principio a fin. `canal` y `s` sólo se pasan en pruebas."""
    canal = canal or _canal_para(mensaje.canal)
    if s is not None:
        await _atender(_Turno(s, canal, mensaje))
        return
    with Session(engine) as sesion:
        await _atender(_Turno(sesion, canal, mensaje))


async def _atender(t: _Turno) -> None:
    try:
        await _recorrido(t)
    except _PREGUNTAS as e:
        _registrar_error(t, e)
        if t.preguntas_previas >= MAX_PREGUNTAS:  # ya se preguntó: se pide la nota completa
            _olvidar_pendiente(t)
            await _avisar(t, textos.NOTA_INCOMPLETA)
        else:
            if t.nota is not None:
                _guardar_pendiente(t, *t.nota, preguntas=t.preguntas_previas + 1)
            await _avisar(t, _pregunta(e))
    except MovimientoYaGuardado as e:
        _registrar_error(t, e)
        _olvidar_pendiente(t)
        await _avisar(t, textos.YA_GUARDADA)
    except SinBorradores as e:
        _registrar_error(t, e)
        _olvidar_pendiente(t)
        await _avisar(t, textos.NADA_QUE_CORREGIR)
    except _NOTA_NO_VIGENTE as e:
        _registrar_error(t, e)
        _olvidar_pendiente(t)
        await _avisar(t, textos.NOTA_NO_VIGENTE)
    except BotonDesconocido as e:
        _registrar_error(t, e)
        log.warning("Botón que el orquestador no atiende: %r", t.mensaje.boton_id)
    except stt.TranscripcionError as e:
        _registrar_error(t, e)
        await _avisar(t, textos.NO_TE_ESCUCHE)
    except llm.LLMError as e:  # incluye llm.LLMLimiteError (cuota del plan gratuito)
        _registrar_error(t, e)
        await _avisar(t, textos.INTENTA_EN_UN_MOMENTO)
    except _ERRORES_DE_CANAL as e:
        fallo_al_enviar = t.paso == "enviar"
        _registrar_error(t, e)
        if not fallo_al_enviar:  # p. ej. no bajó el audio: tal vez sí se puede contestar
            await _avisar(t, textos.INTENTA_EN_UN_MOMENTO)


async def _recorrido(t: _Turno) -> None:
    t.paso = "recepcionista"
    t.negocio, es_nuevo = recepcionista.alta_o_buscar(
        t.s, t.mensaje.telefono, t.mensaje.nombre_perfil
    )
    if es_nuevo:
        await _responder(t, textos.BIENVENIDA)
        return

    if t.mensaje.tipo == TipoMensaje.boton:
        await _atender_boton(t)
        return

    texto = await _texto_del_mensaje(t)

    t.paso = "recepcionista"
    clasificacion = await recepcionista.clasificar(texto)
    _registrar(t, TipoEvento.intencion, {"intencion": clasificacion.intencion.value})
    if clasificacion.pregunta_identidad:
        await _responder(t, textos.QUIEN_SOY)
        return
    if clasificacion.intencion == Intencion.consultar:
        await _consultar(t, texto)
        return

    pendiente = _pendiente_vigente(t)
    if pendiente is not None and await _es_nota_nueva(t, pendiente, clasificacion.intencion, texto):
        return
    if pendiente is not None:
        # La respuesta a la única pregunta completa la nota que quedó pendiente.
        t.preguntas_previas = pendiente.preguntas
        await _anotar(t, _unir(pendiente.texto, texto), pendiente.corrige_id)
    elif clasificacion.intencion in _REGISTRABLES:
        await _anotar(t, texto, None)
    elif clasificacion.intencion == Intencion.corregir:
        t.paso = "correccion"
        anterior = _ultimo_vigente(t)
        await _anotar(t, _unir(_texto_original(anterior), texto), anterior.id)
    else:
        await _no_entendi(t, texto)


# ---------------------------------------------------------------------------------------------
# Pasos
# ---------------------------------------------------------------------------------------------
async def _texto_del_mensaje(t: _Turno) -> str:
    if t.mensaje.tipo != TipoMensaje.audio:
        return (t.mensaje.texto or "").strip()
    if not t.mensaje.audio_id:
        raise stt.TranscripcionError("El mensaje de audio no trae el id del medio.")

    t.paso = "audio"
    destino = CARPETA_AUDIOS / _nombre_audio(t.mensaje)
    ruta = await t.canal.descargar_audio(t.mensaje.audio_id, destino)

    t.paso = "transcripcion"
    texto = await stt.transcribir(ruta, _vocabulario(t))
    audio = Audio(ruta=str(ruta), transcripcion=texto)
    t.s.add(audio)
    t.s.commit()
    t.s.refresh(audio)
    t.audio = audio
    _registrar(t, TipoEvento.transcripcion, {"texto": texto, "duracion_s": audio.duracion_s})
    return texto


def _nombre_audio(mensaje: MensajeEntrante) -> str:
    """Nombre de archivo seguro. Telegram entrega .oga (Ogg Opus): se guarda como .ogg.

    A WhatsApp no se le da extensión: el canal pone la de su tipo de medio.
    """
    marca = mensaje.recibido_en.strftime("%Y%m%d%H%M%S")
    audio_id = re.sub(r"[^A-Za-z0-9_-]", "_", mensaje.audio_id or "")[:80]
    extension = ".ogg" if mensaje.canal == "telegram" else ""
    return f"{mensaje.canal}-{marca}-{audio_id}{extension}"


async def _consultar(t: _Turno, pregunta: str) -> None:
    """Memoria contesta con las herramientas de consultas.py; el evento lista las que usó."""
    t.paso = "consulta"
    usadas: list[str] = []
    respuesta = await memoria.responder(t.s, t.negocio_id, pregunta, _hoy(t.mensaje), usadas)
    _registrar(t, TipoEvento.consulta, {"pregunta": pregunta, "herramientas": usadas})
    await _responder(t, respuesta)


async def _es_nota_nueva(
    t: _Turno, pendiente: _Pendiente, intencion: Intencion, texto: str
) -> bool:
    """¿El mensaje es una nota completa por sí sola, sin relación con la pendiente?

    Sólo si se clasificó como cargo o abono (y la pendiente no es una corrección por botón) y
    anotarlo solo no hace falta ninguna pregunta. Entonces se anota (queda su borrador) y se
    descarta la pendiente. Si le falta algo, es la respuesta a la pregunta y se une.
    """
    if intencion not in _REGISTRABLES or pendiente.corrige_id is not None:
        return False
    try:
        await _anotar(t, texto, None, tentativa=True)
    except (*_PREGUNTAS, _NoEsNotaCompleta):
        t.s.rollback()
        return False
    _olvidar_pendiente(t)
    return True


async def _anotar(t: _Turno, texto: str, corrige_id: int | None, tentativa: bool = False) -> None:
    """Escucha → completar → calcular → borrador con botones (o corrección de `corrige_id`).

    Con `tentativa` no contesta "no entendí": lanza _NoEsNotaCompleta y no toca la pendiente.
    """
    t.nota = (texto, corrige_id)

    t.paso = "escucha"
    extraccion = await escucha.extraer(
        texto,
        _hoy(t.mensaje),
        t.negocio.giro or GIRO_POR_DEFECTO,
        _clientes_conocidos(t),
    )
    _registrar(t, TipoEvento.extraccion, {"extraccion": extraccion.model_dump(mode="json")})
    if extraccion.dudas == [escucha.DUDA_SIN_EXTRACCION]:
        if tentativa:
            raise _NoEsNotaCompleta
        _olvidar_pendiente(t)
        await _no_entendi(t, texto)
        return

    if corrige_id is not None and extraccion.intencion == Intencion.corregir:
        # "No, eran tres": es cargo o abono según el movimiento que se corrige.
        anterior = _movimiento_del_negocio(t, corrige_id)
        extraccion = extraccion.model_copy(update={"intencion": _INTENCION_POR_TIPO[anterior.tipo]})
    if extraccion.intencion not in _REGISTRABLES:
        if tentativa:
            raise _NoEsNotaCompleta
        _olvidar_pendiente(t)
        await _no_entendi(t, texto)
        return

    t.paso = "completar"
    completada = completar.completar_precios(extraccion, t.negocio_id, t.s)
    _registrar(t, TipoEvento.completado_con_historial, completar.datos_completado(completada))

    t.paso = "calculo"
    calculo = movimientos.datos_calculo(completada)
    _registrar(t, TipoEvento.calculo, calculo)

    t.paso = "borrador"
    if corrige_id is None:
        movimiento = movimientos.crear_borrador(t.s, t.negocio_id, completada)
    else:
        _borrador_a_corregir(t, corrige_id)  # pudo guardarse mientras la nota esperaba
        movimiento = movimientos.corregir(t.s, corrige_id, t.negocio_id, completada)
    _olvidar_pendiente(t)
    if t.audio is not None:
        movimiento.audio_id = t.audio.id
        t.s.add(movimiento)
        t.s.commit()
        t.s.refresh(movimiento)

    cliente = t.s.get(Cliente, movimiento.cliente_id)
    texto_borrador = _texto_borrador(cliente.nombre, movimiento, completada, calculo)
    await _responder(t, texto_borrador, _botones_borrador(movimiento.id))


async def _atender_boton(t: _Turno) -> None:
    t.paso = "boton"
    accion, _, resto = (t.mensaje.boton_id or "").partition(":")
    atender = ACCIONES_BOTON.get(accion)
    if atender is None or not resto.isdigit():
        raise BotonDesconocido(accion)
    await atender(t, int(resto))


async def _guardar(t: _Turno, movimiento_id: int) -> None:
    """Botón Guardar: el único camino de borrador a aprobado."""
    t.paso = "aprobacion"
    movimiento = movimientos.aprobar(t.s, movimiento_id, t.negocio_id)
    pendiente = _pendiente_vigente(t)
    if pendiente is not None and pendiente.corrige_id == movimiento_id:
        _olvidar_pendiente(t)

    cliente = t.s.get(Cliente, movimiento.cliente_id)
    saldo = movimientos.saldo_de_cliente(t.s, t.negocio_id, movimiento.cliente_id)
    if movimiento.tipo == TipoMovimiento.abono:
        texto = textos.ABONO.format(
            cliente=cliente.nombre,
            monto=contador.formato_pesos(movimiento.total_centavos),
            saldo=contador.formato_pesos(saldo),
        )
    else:
        texto = textos.GUARDADO.format(cliente=cliente.nombre, saldo=contador.formato_pesos(saldo))
    await _responder(t, texto)


async def _pedir_correccion(t: _Turno, movimiento_id: int) -> None:
    """Botón Corregir: la siguiente nota del dueño corrige este movimiento."""
    t.paso = "correccion"
    anterior = _borrador_a_corregir(t, movimiento_id)
    _guardar_pendiente(t, _texto_original(anterior), anterior.id)
    await _responder(t, textos.PEDIR_CORRECCION)


# Acciones de botón `<accion>:<movimiento_id>` (docs/contratos.md §3). LIB-06 / PAN-03 agregan
# aquí `detalle`, `ya_pago` y `recordar_lunes`.
ACCIONES_BOTON: dict[str, Callable[[_Turno, int], Awaitable[None]]] = {
    "guardar": _guardar,
    "corregir": _pedir_correccion,
}


# ---------------------------------------------------------------------------------------------
# Respuestas
# ---------------------------------------------------------------------------------------------
async def _responder(t: _Turno, texto: str, botones: list[Boton] | None = None) -> None:
    """Manda el texto (con botones si hay) y registra el evento `respuesta`."""
    t.paso = "enviar"
    telefono = t.mensaje.telefono
    if botones:
        await t.canal.enviar_botones(telefono, texto, botones)
    else:
        await t.canal.enviar_texto(telefono, texto)
    _registrar(t, TipoEvento.respuesta, {"texto": texto})


async def _avisar(t: _Turno, texto: str) -> None:
    """Como `_responder`, pero si el canal falla sólo registra el error (ya se está fallando)."""
    try:
        await _responder(t, texto)
    except _ERRORES_DE_CANAL as e:
        _registrar_error(t, e)


async def _no_entendi(t: _Turno, texto: str) -> None:
    await _responder(t, textos.NO_ENTENDI.format(entendido=_recortar(texto)))


def _pregunta(e: Exception) -> str:
    if isinstance(e, contador.PrecioFaltante):
        return textos.PRODUCTO_NUEVO.format(producto=_enumerar(e.descripciones, "y"))
    if isinstance(e, ClienteAmbiguo):
        return textos.CLIENTE_AMBIGUO.format(nombres=_enumerar(e.nombres, "o"))
    if isinstance(e, ClienteFaltante):
        return textos.CLIENTE_FALTANTE
    return textos.MONTO_FALTANTE


def _texto_borrador(
    cliente: str, movimiento: Movimiento, extraccion: Extraccion, calculo: dict
) -> str:
    fecha = (
        textos.BORRADOR_FECHA.format(fecha=_fecha_legible(movimiento.fecha_pago))
        if movimiento.fecha_pago
        else ""
    )
    if movimiento.tipo == TipoMovimiento.abono:
        return textos.BORRADOR_ABONO.format(cliente=cliente, monto=calculo["total"])
    if not extraccion.conceptos:
        return textos.BORRADOR_CARGO_MONTO.format(
            cliente=cliente, total=calculo["total"], fecha=fecha
        )
    diferencia = ""
    if calculo["diferencia_centavos"]:
        diferencia = textos.BORRADOR_DIFERENCIA.format(
            dicho=contador.formato_pesos(extraccion.monto_mencionado_centavos),
            total=calculo["total"],
        )
    return textos.BORRADOR_CARGO.format(
        cliente=cliente,
        detalle=", ".join(_linea(c) for c in extraccion.conceptos),
        total=calculo["total"],
        diferencia=diferencia,
        fecha=fecha,
    )


def _linea(concepto: Concepto) -> str:
    """'2 Coca-Cola 600 ml $36'; el importe sale de contador.py, nunca de aquí."""
    importe = contador.formato_pesos(contador.total_conceptos([concepto]))
    linea = f"{concepto.cantidad} {concepto.descripcion} {importe}"
    return f"{linea} ({textos.DE_SIEMPRE})" if concepto.precio_sugerido else linea


def _botones_borrador(movimiento_id: int) -> list[Boton]:
    return [
        Boton(id=f"guardar:{movimiento_id}", titulo=textos.BOTON_GUARDAR),
        Boton(id=f"corregir:{movimiento_id}", titulo=textos.BOTON_CORREGIR),
    ]


# ---------------------------------------------------------------------------------------------
# Apoyos
# ---------------------------------------------------------------------------------------------
def _registrar(t: _Turno, tipo: TipoEvento, datos: dict) -> None:
    eventos.registrar(t.s, tipo, datos, negocio_id=t.negocio_id)


def _registrar_error(t: _Turno, e: Exception) -> None:
    """Evento `error` sólo con el paso y el nombre de la excepción: nunca trazas ni llaves."""
    log.warning("Paso %s: %s", t.paso, type(e).__name__)
    t.s.rollback()
    _registrar(t, TipoEvento.error, {"paso": t.paso, "detalle": type(e).__name__})


def _hoy(mensaje: MensajeEntrante) -> date:
    """Fecha del mensaje en la zona horaria del negocio (ZONA_HORARIA)."""
    return mensaje.recibido_en.astimezone(ZoneInfo(config.zona_horaria)).date()


def _clientes_conocidos(t: _Turno) -> list[str]:
    consulta = select(Cliente.nombre).where(Cliente.negocio_id == t.negocio_id).order_by(Cliente.id)
    return list(t.s.exec(consulta).all())


def _vocabulario(t: _Turno) -> list[str]:
    """Nombres de clientes y productos del catálogo, para que la transcripción acierte."""
    productos = t.s.exec(
        select(Precio.concepto).where(Precio.negocio_id == t.negocio_id).order_by(Precio.id.desc())
    ).all()
    return (_clientes_conocidos(t) + list(productos))[:_MAX_VOCABULARIO]


def _movimiento_del_negocio(t: _Turno, movimiento_id: int) -> Movimiento:
    movimiento = t.s.get(Movimiento, movimiento_id)
    if movimiento is None or movimiento.negocio_id != t.negocio_id:
        raise MovimientoNoEncontrado(f"No hay movimiento {movimiento_id} en este negocio")
    return movimiento


def _borrador_a_corregir(t: _Turno, movimiento_id: int) -> Movimiento:
    """El movimiento a corregir, sólo si sigue en borrador (lo aprobado no se anula solo)."""
    movimiento = _movimiento_del_negocio(t, movimiento_id)
    if movimiento.estado == EstadoMovimiento.anulado:
        raise MovimientoYaAnulado(f"El movimiento {movimiento_id} ya está anulado")
    if movimiento.estado != EstadoMovimiento.borrador:
        raise MovimientoYaGuardado(f"El movimiento {movimiento_id} ya está guardado")
    return movimiento


def _ultimo_vigente(t: _Turno) -> Movimiento:
    """El borrador más reciente: al que se refiere "no, eran tres" (IA-07: el último borrador)."""
    movimiento = t.s.exec(
        select(Movimiento)
        .where(
            Movimiento.negocio_id == t.negocio_id,
            Movimiento.estado == EstadoMovimiento.borrador,
        )
        .order_by(Movimiento.id.desc())
    ).first()
    if movimiento is None:
        raise SinBorradores("No hay borradores para corregir")
    return movimiento


def _texto_original(movimiento: Movimiento) -> str:
    return str((movimiento.detalle_json or {}).get("texto_original") or "")


def _unir(anterior: str, nuevo: str) -> str:
    anterior, nuevo = anterior.strip(), nuevo.strip()
    if not anterior:
        return nuevo
    if not nuevo:
        return anterior
    separador = " " if anterior[-1] in ".?!" else ". "
    return f"{anterior}{separador}{nuevo}"


def _recortar(texto: str) -> str:
    texto = " ".join(texto.split())
    return texto if len(texto) <= _MAX_ENTENDIDO else texto[: _MAX_ENTENDIDO - 1].rstrip() + "…"


def _enumerar(nombres: list[str], conjuncion: str) -> str:
    """['a', 'b', 'c'] → 'a, b y c'."""
    if len(nombres) <= 1:
        return "".join(nombres)
    return f"{', '.join(nombres[:-1])} {conjuncion} {nombres[-1]}"


def _fecha_legible(fecha: date) -> str:
    return f"{escucha.dia_semana(fecha)} {fecha.day}"
