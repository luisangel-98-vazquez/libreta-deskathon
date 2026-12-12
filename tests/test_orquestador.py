"""Orquestador (ORQ-01) de punta a punta con canal, LLM y transcripción falsos (tests/fakes.py).

Sin red ni llaves: `llm_falso` contesta en orden lo que pide cada paso (primero Recepcionista,
luego Escucha), `stt_falso` transcribe y `canal_falso` guarda lo que se le "envía".
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, create_engine, select

from app import eventos, orquestador, textos
from app.agentes import memoria
from app.canales.telegram import Telegram, TelegramError
from app.canales.whatsapp import WhatsApp, WhatsAppError
from app.contratos import (
    Cliente,
    Concepto,
    EstadoMovimiento,
    Extraccion,
    Intencion,
    MensajeEntrante,
    TipoMensaje,
    TipoMovimiento,
)
from app.db import Audio, Movimiento, Negocio, Precio, crear_tablas
from app.db import Cliente as ClienteDB
from app.ia import llm, stt
from app.libreta import movimientos

TEL = "5215550000001"
# Martes 15 de diciembre de 2026, 13:00 en Cancún (UTC-5).
AHORA = datetime(2026, 12, 15, 18, 0, tzinfo=UTC)
NOTA = "Don Pepe se llevó dos Coca de 600 y un pan de ocho, me paga el viernes"


# --- Fixtures y apoyos ------------------------------------------------------------------------
@pytest.fixture
def s() -> Iterator[Session]:
    motor = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    crear_tablas(motor)
    with Session(motor) as sesion:
        yield sesion


@pytest.fixture(autouse=True)
def _aislado(monkeypatch, tmp_path: Path) -> Iterator[None]:
    monkeypatch.setattr(orquestador, "CARPETA_AUDIOS", tmp_path / "audios")
    orquestador.olvidar_pendientes()
    yield
    orquestador.olvidar_pendientes()


def _negocio(s: Session) -> Negocio:
    negocio = Negocio(telefono=TEL, nombre="Tiendita Lupita", giro="tiendita")
    s.add(negocio)
    s.commit()
    s.refresh(negocio)
    return negocio


def _cliente(s: Session, negocio: Negocio, nombre: str) -> ClienteDB:
    cliente = ClienteDB(negocio_id=negocio.id, nombre=nombre)
    s.add(cliente)
    s.commit()
    s.refresh(cliente)
    return cliente


def _mensaje(
    texto: str | None = None,
    *,
    tipo: TipoMensaje = TipoMensaje.texto,
    audio_id: str | None = None,
    boton_id: str | None = None,
    canal: str = "whatsapp",
) -> MensajeEntrante:
    return MensajeEntrante(
        canal=canal,
        telefono=TEL,
        tipo=tipo,
        texto=texto,
        audio_id=audio_id,
        boton_id=boton_id,
        nombre_perfil="Lupita",
        recibido_en=AHORA,
    )


def _boton(boton_id: str) -> MensajeEntrante:
    return _mensaje(tipo=TipoMensaje.boton, boton_id=boton_id)


def _correr(s: Session, canal, mensaje: MensajeEntrante) -> None:
    asyncio.run(orquestador.procesar(mensaje, canal=canal, s=s))


def _clasificacion(intencion: Intencion, identidad: bool = False) -> dict[str, Any]:
    return {"intencion": intencion.value, "pregunta_identidad": identidad}


def _extraccion(**campos: Any) -> dict[str, Any]:
    return Extraccion(intencion=Intencion.registrar_cargo, **campos).model_dump(mode="json")


def _nota_pepe() -> dict[str, Any]:
    return _extraccion(
        cliente=Cliente(nombre="Don Pepe"),
        conceptos=[
            Concepto(descripcion="Coca-Cola 600 ml", cantidad=2),
            Concepto(descripcion="pan", cantidad=1, precio_unitario_centavos=800),
        ],
        fecha_pago="2026-12-18",
    )


def _tipos(s: Session, desde: int = 0) -> list[str]:
    return [e.tipo.value for e in eventos.listar(s, desde=desde)]


def _ultimo_evento_id(s: Session) -> int:
    lista = eventos.listar(s)
    return lista[-1].id if lista else 0


def _errores(s: Session) -> list[dict]:
    return [e.datos for e in eventos.listar(s) if e.tipo.value == "error"]


def _movimientos(s: Session) -> list[Movimiento]:
    return list(s.exec(select(Movimiento).order_by(Movimiento.id)).all())


def _preparar_pepe(s: Session) -> Negocio:
    """Negocio con Don Pepe y la Coca de 600 a $18 en su catálogo."""
    negocio = _negocio(s)
    _cliente(s, negocio, "Don Pepe")
    s.add(Precio(negocio_id=negocio.id, concepto="coca cola 600 ml", precio_centavos=1800))
    s.commit()
    return negocio


def _anotar_nota_pepe(s: Session, canal, llm_falso) -> Movimiento:
    llm_falso.json_respuestas += [_clasificacion(Intencion.registrar_cargo), _nota_pepe()]
    _correr(s, canal, _mensaje(NOTA))
    return _movimientos(s)[-1]


# --- Punta a punta ----------------------------------------------------------------------------
def test_nota_borrador_guardar_saldo_y_pregunta(s, canal_falso, llm_falso, monkeypatch):
    negocio = _preparar_pepe(s)

    # 1. Nota → borrador con botones. Nada se aprueba todavía.
    movimiento = _anotar_nota_pepe(s, canal_falso, llm_falso)
    assert _tipos(s) == [
        "intencion",
        "extraccion",
        "completado_con_historial",
        "calculo",
        "borrador",
        "respuesta",
    ]
    assert movimiento.estado == EstadoMovimiento.borrador
    assert movimiento.total_centavos == 4400  # 2 × $18 (catálogo) + $8 (dicho)
    assert movimientos.saldo_de_cliente(s, negocio.id, movimiento.cliente_id) == 0
    enviado = canal_falso.ultimo
    assert enviado.telefono == TEL
    assert enviado.texto == (
        "Anoto a Don Pepe: 2 Coca-Cola 600 ml $36 (de siempre), 1 pan $8. Total $44. "
        "Paga el viernes 18."
    )
    assert [(b.id, b.titulo) for b in enviado.botones] == [
        (f"guardar:{movimiento.id}", textos.BOTON_GUARDAR),
        (f"corregir:{movimiento.id}", textos.BOTON_CORREGIR),
    ]
    datos = {e.tipo.value: e.datos for e in eventos.listar(s)}
    assert datos["intencion"] == {"intencion": "registrar_cargo"}
    assert datos["extraccion"]["extraccion"]["texto_original"] == NOTA
    assert datos["completado_con_historial"] == {
        "sugeridos": [{"descripcion": "Coca-Cola 600 ml", "precio_centavos": 1800, "precio": "$18"}]
    }
    assert datos["calculo"] == {"total_centavos": 4400, "total": "$44", "diferencia_centavos": None}
    assert datos["respuesta"] == {"texto": enviado.texto}
    assert all(e.negocio_id == negocio.id for e in eventos.listar(s))
    # Escucha recibió la fecha del negocio, el giro y los clientes conocidos.
    sistema_escucha = llm_falso.llamadas[1].sistema
    assert "2026-12-15" in sistema_escucha and "Don Pepe" in sistema_escucha

    # 2. Guardar → aprobado y saldo.
    desde = _ultimo_evento_id(s)
    _correr(s, canal_falso, _boton(f"guardar:{movimiento.id}"))
    s.refresh(movimiento)
    assert movimiento.estado == EstadoMovimiento.aprobado
    assert movimientos.saldo_de_cliente(s, negocio.id, movimiento.cliente_id) == 4400
    assert canal_falso.ultimo.texto == textos.GUARDADO.format(cliente="Don Pepe", saldo="$44")
    assert _tipos(s, desde) == ["aprobacion", "recordatorio_programado", "respuesta"]
    assert len(llm_falso.llamadas) == 2  # el botón no pasa por el LLM

    # 3. Pregunta → respuesta, con la Memoria real (IA-06) y el LLM falso.
    llm_falso.json_respuestas.append(_clasificacion(Intencion.consultar))
    llm_falso.herramientas_a_llamar = [("saldo_cliente", {"nombre": "Don Pepe"})]
    llm_falso.textos.append("Don Pepe te debe $44.")
    desde = _ultimo_evento_id(s)
    _correr(s, canal_falso, _mensaje("¿Cuánto me debe Don Pepe?"))
    assert canal_falso.ultimo.texto == "Don Pepe te debe $44."
    assert llm_falso.resultados_herramientas[0][1]["saldo"] == "$44"
    assert _tipos(s, desde) == ["intencion", "consulta", "respuesta"]
    consulta = eventos.listar(s, desde)[1].datos
    assert consulta == {"pregunta": "¿Cuánto me debe Don Pepe?", "herramientas": ["saldo_cliente"]}


def test_negocio_nuevo_recibe_bienvenida_y_termina(s, canal_falso, llm_falso):
    _correr(s, canal_falso, _mensaje(NOTA))
    assert [e.texto for e in canal_falso.enviados] == [textos.BIENVENIDA]
    assert llm_falso.llamadas == []
    assert _movimientos(s) == []
    assert _tipos(s) == ["respuesta"]
    negocio = s.exec(select(Negocio)).one()
    assert negocio.telefono == TEL and negocio.nombre == "Lupita"


def test_procesar_abre_su_propia_sesion(canal_falso):
    crear_tablas()
    telefono = f"orq-{uuid.uuid4().hex}"  # siempre nuevo: termina en la bienvenida, sin LLM
    mensaje = _mensaje("hola").model_copy(update={"telefono": telefono})
    asyncio.run(orquestador.procesar(mensaje, canal=canal_falso))
    assert canal_falso.ultimo.texto == textos.BIENVENIDA


# --- Audio ------------------------------------------------------------------------------------
@pytest.mark.parametrize(("canal", "extension"), [("telegram", ".ogg"), ("whatsapp", "")])
def test_audio_se_descarga_transcribe_y_liga_al_borrador(
    s, canal_falso, llm_falso, stt_falso, canal, extension
):
    _preparar_pepe(s)
    stt_falso.transcripciones.append(NOTA)
    llm_falso.json_respuestas += [_clasificacion(Intencion.registrar_cargo), _nota_pepe()]

    _correr(s, canal_falso, _mensaje(tipo=TipoMensaje.audio, audio_id="AwAC/x-1", canal=canal))

    assert canal_falso.audios_descargados == ["AwAC/x-1"]
    ruta = stt_falso.rutas[0]
    assert ruta.suffix == extension
    assert ruta.exists() and ruta.parent == orquestador.CARPETA_AUDIOS
    assert "/" not in ruta.name
    assert llm_falso.llamadas[0].usuario == NOTA
    audio = s.exec(select(Audio)).one()
    assert audio.transcripcion == NOTA and audio.ruta == str(ruta)
    assert _movimientos(s)[-1].audio_id == audio.id
    transcripcion = eventos.listar(s)[0]
    assert transcripcion.tipo.value == "transcripcion"
    assert transcripcion.datos == {"texto": NOTA, "duracion_s": None}


def test_audio_pasa_el_vocabulario_del_negocio_a_la_transcripcion(
    s, canal_falso, llm_falso, stt_falso, monkeypatch
):
    _preparar_pepe(s)
    recibido: list[list[str] | None] = []

    async def transcribir(ruta, vocabulario=None):
        recibido.append(vocabulario)
        return "hola"

    monkeypatch.setattr(stt, "transcribir", transcribir)
    llm_falso.json_respuestas.append(_clasificacion(Intencion.otro))
    _correr(s, canal_falso, _mensaje(tipo=TipoMensaje.audio, audio_id="M1"))
    assert recibido == [["Don Pepe", "coca cola 600 ml"]]


# --- Recepcionista ----------------------------------------------------------------------------
def test_pregunta_de_identidad(s, canal_falso, llm_falso):
    _negocio(s)
    llm_falso.json_respuestas.append(_clasificacion(Intencion.otro, identidad=True))
    _correr(s, canal_falso, _mensaje("¿Quién eres?"))
    assert canal_falso.ultimo.texto == textos.QUIEN_SOY
    assert len(llm_falso.llamadas) == 1


def test_otro_no_entendi(s, canal_falso, llm_falso):
    _negocio(s)
    llm_falso.json_respuestas.append(_clasificacion(Intencion.otro))
    _correr(s, canal_falso, _mensaje("  qué   calor hace "))
    assert canal_falso.ultimo.texto == textos.NO_ENTENDI.format(entendido="qué calor hace")
    assert _movimientos(s) == []


def test_escucha_sin_extraccion_no_crea_borrador(s, canal_falso, llm_falso):
    _negocio(s)
    invalida = {"intencion": "no-existe"}
    llm_falso.json_respuestas += [_clasificacion(Intencion.registrar_cargo), invalida, invalida]
    _correr(s, canal_falso, _mensaje("Don Pepe algo algo"))
    assert canal_falso.ultimo.texto == textos.NO_ENTENDI.format(entendido="Don Pepe algo algo")
    assert canal_falso.ultimo.botones == []
    assert _movimientos(s) == []
    assert _tipos(s) == ["intencion", "extraccion", "respuesta"]


def test_escucha_dice_que_no_es_registrable(s, canal_falso, llm_falso):
    _negocio(s)
    otro = Extraccion(intencion=Intencion.otro).model_dump(mode="json")
    llm_falso.json_respuestas += [_clasificacion(Intencion.registrar_cargo), otro]
    _correr(s, canal_falso, _mensaje("apunta eso"))
    assert canal_falso.ultimo.texto.startswith("Entendí")
    assert _movimientos(s) == []


# --- La única pregunta ------------------------------------------------------------------------
def test_precio_faltante_pregunta_una_vez_y_la_respuesta_completa_la_nota(
    s, canal_falso, llm_falso
):
    _preparar_pepe(s)
    sin_precio = _extraccion(
        cliente=Cliente(nombre="Don Pepe"), conceptos=[Concepto(descripcion="chicle", cantidad=2)]
    )
    llm_falso.json_respuestas += [_clasificacion(Intencion.registrar_cargo), sin_precio]
    _correr(s, canal_falso, _mensaje("Don Pepe se llevó dos chicles"))

    assert canal_falso.ultimo.texto == textos.PRODUCTO_NUEVO.format(producto="chicle")
    assert _movimientos(s) == []
    assert _errores(s) == [{"paso": "calculo", "detalle": "PrecioFaltante"}]

    con_precio = _extraccion(
        cliente=Cliente(nombre="Don Pepe"),
        conceptos=[Concepto(descripcion="chicle", cantidad=2, precio_unitario_centavos=500)],
    )
    llm_falso.json_respuestas += [_clasificacion(Intencion.otro), con_precio]
    _correr(s, canal_falso, _mensaje("a cinco pesos"))

    assert llm_falso.llamadas[-1].usuario == "Don Pepe se llevó dos chicles. a cinco pesos"
    movimiento = _movimientos(s)[-1]
    assert movimiento.estado == EstadoMovimiento.borrador
    assert movimiento.total_centavos == 1000
    assert canal_falso.ultimo.botones[0].id == f"guardar:{movimiento.id}"
    assert orquestador._pendientes == {}


def test_pregunta_sobre_saldos_no_borra_la_nota_pendiente(s, canal_falso, llm_falso, monkeypatch):
    _preparar_pepe(s)
    sin_precio = _extraccion(
        cliente=Cliente(nombre="Don Pepe"), conceptos=[Concepto(descripcion="chicle")]
    )
    llm_falso.json_respuestas += [_clasificacion(Intencion.registrar_cargo), sin_precio]
    _correr(s, canal_falso, _mensaje("Don Pepe se llevó un chicle"))

    async def memoria_falsa(*_):
        return "Nadie te debe."

    monkeypatch.setattr(memoria, "responder", memoria_falsa)
    llm_falso.json_respuestas.append(_clasificacion(Intencion.consultar))
    _correr(s, canal_falso, _mensaje("¿quién me debe?"))
    assert canal_falso.ultimo.texto == "Nadie te debe."
    assert list(orquestador._pendientes.values())[0].texto == "Don Pepe se llevó un chicle"


def test_pendiente_caduca(s, canal_falso, llm_falso, monkeypatch):
    _preparar_pepe(s)
    sin_precio = _extraccion(
        cliente=Cliente(nombre="Don Pepe"), conceptos=[Concepto(descripcion="chicle")]
    )
    llm_falso.json_respuestas += [_clasificacion(Intencion.registrar_cargo), sin_precio]
    _correr(s, canal_falso, _mensaje("Don Pepe se llevó un chicle"))
    monkeypatch.setattr(orquestador, "VIGENCIA_PENDIENTE_S", -1)
    llm_falso.json_respuestas.append(_clasificacion(Intencion.otro))
    _correr(s, canal_falso, _mensaje("gracias"))
    assert canal_falso.ultimo.texto == textos.NO_ENTENDI.format(entendido="gracias")


def _chicle_sin_precio() -> dict[str, Any]:
    return _extraccion(
        cliente=Cliente(nombre="Don Pepe"), conceptos=[Concepto(descripcion="chicle", cantidad=2)]
    )


def test_nota_nueva_completa_descarta_la_pendiente(s, canal_falso, llm_falso):
    _preparar_pepe(s)
    llm_falso.json_respuestas += [_clasificacion(Intencion.registrar_cargo), _chicle_sin_precio()]
    _correr(s, canal_falso, _mensaje("Don Pepe se llevó dos chicles"))
    assert len(orquestador._pendientes) == 1

    llm_falso.json_respuestas += [_clasificacion(Intencion.registrar_cargo), _nota_pepe()]
    _correr(s, canal_falso, _mensaje(NOTA))

    assert llm_falso.llamadas[-1].usuario == NOTA  # no se unió a los chicles
    assert _movimientos(s)[-1].total_centavos == 4400
    assert orquestador._pendientes == {}


def test_respuesta_clasificada_como_nota_se_une_a_la_pendiente(s, canal_falso, llm_falso):
    _preparar_pepe(s)
    llm_falso.json_respuestas += [_clasificacion(Intencion.registrar_cargo), _chicle_sin_precio()]
    _correr(s, canal_falso, _mensaje("Don Pepe se llevó dos chicles"))

    sola = _extraccion(conceptos=[Concepto(descripcion="chicle", precio_unitario_centavos=500)])
    unida = _extraccion(
        cliente=Cliente(nombre="Don Pepe"),
        conceptos=[Concepto(descripcion="chicle", cantidad=2, precio_unitario_centavos=500)],
    )
    llm_falso.json_respuestas += [_clasificacion(Intencion.registrar_cargo), sola, unida]
    _correr(s, canal_falso, _mensaje("a cinco pesos"))

    assert llm_falso.llamadas[-1].usuario == "Don Pepe se llevó dos chicles. a cinco pesos"
    assert _movimientos(s)[-1].total_centavos == 1000
    assert orquestador._pendientes == {}


def test_la_pregunta_no_se_repite(s, canal_falso, llm_falso):
    _preparar_pepe(s)
    llm_falso.json_respuestas += [_clasificacion(Intencion.registrar_cargo), _chicle_sin_precio()]
    _correr(s, canal_falso, _mensaje("Don Pepe se llevó dos chicles"))
    assert canal_falso.ultimo.texto == textos.PRODUCTO_NUEVO.format(producto="chicle")

    # La respuesta tampoco completa la nota: no se vuelve a preguntar.
    llm_falso.json_respuestas += [_clasificacion(Intencion.otro), _chicle_sin_precio()]
    _correr(s, canal_falso, _mensaje("pues no sé"))
    assert canal_falso.ultimo.texto == textos.NOTA_INCOMPLETA
    assert orquestador._pendientes == {}
    assert _movimientos(s) == []


def test_cliente_ambiguo_pregunta_cual(s, canal_falso, llm_falso):
    negocio = _negocio(s)
    _cliente(s, negocio, "Pepe Ruiz")
    _cliente(s, negocio, "Pepe López")
    nota = _extraccion(
        cliente=Cliente(nombre="Pepe"),
        conceptos=[Concepto(descripcion="pan", precio_unitario_centavos=800)],
    )
    llm_falso.json_respuestas += [_clasificacion(Intencion.registrar_cargo), nota]
    _correr(s, canal_falso, _mensaje("Pepe se llevó un pan de ocho"))

    assert canal_falso.ultimo.texto == textos.CLIENTE_AMBIGUO.format(
        nombres="Pepe López o Pepe Ruiz"
    )
    assert _movimientos(s) == []
    assert _errores(s) == [{"paso": "borrador", "detalle": "ClienteAmbiguo"}]
    assert len(s.exec(select(ClienteDB)).all()) == 2  # no se creó un tercero


@pytest.mark.parametrize(
    ("nota", "texto", "detalle"),
    [
        (
            {"conceptos": [Concepto(descripcion="pan", precio_unitario_centavos=800)]},
            textos.CLIENTE_FALTANTE,
            "ClienteFaltante",
        ),
        ({"cliente": Cliente(nombre="Don Pepe")}, textos.MONTO_FALTANTE, "MontoFaltante"),
    ],
)
def test_faltan_datos_pregunta(s, canal_falso, llm_falso, nota, texto, detalle):
    _preparar_pepe(s)
    llm_falso.json_respuestas += [_clasificacion(Intencion.registrar_cargo), _extraccion(**nota)]
    _correr(s, canal_falso, _mensaje("se llevó algo"))
    assert canal_falso.ultimo.texto == texto
    assert _errores(s)[0]["detalle"] == detalle
    assert _movimientos(s) == []


# --- Correcciones y abonos --------------------------------------------------------------------
def test_boton_corregir_y_la_siguiente_nota_corrige(s, canal_falso, llm_falso):
    _preparar_pepe(s)
    original = _anotar_nota_pepe(s, canal_falso, llm_falso)

    _correr(s, canal_falso, _boton(f"corregir:{original.id}"))
    assert canal_falso.ultimo.texto == textos.PEDIR_CORRECCION

    corregida = Extraccion(
        intencion=Intencion.corregir,
        cliente=Cliente(nombre="Don Pepe"),
        conceptos=[
            Concepto(descripcion="Coca-Cola 600 ml", cantidad=3),
            Concepto(descripcion="pan", precio_unitario_centavos=800),
        ],
    ).model_dump(mode="json")
    llm_falso.json_respuestas += [_clasificacion(Intencion.corregir), corregida]
    _correr(s, canal_falso, _mensaje("no, eran tres cocas"))

    assert llm_falso.llamadas[-1].usuario == f"{NOTA}. no, eran tres cocas"
    s.refresh(original)
    assert original.estado == EstadoMovimiento.anulado
    nuevo = _movimientos(s)[-1]
    assert nuevo.estado == EstadoMovimiento.borrador
    assert nuevo.tipo == TipoMovimiento.cargo
    assert nuevo.total_centavos == 6200  # 3 × $18 + $8
    assert canal_falso.ultimo.botones[0].id == f"guardar:{nuevo.id}"
    borrador = [e for e in eventos.listar(s) if e.tipo.value == "borrador"][-1]
    assert borrador.datos["corrige_movimiento_id"] == original.id


def test_corregir_por_voz_toma_el_ultimo_movimiento(s, canal_falso, llm_falso):
    _preparar_pepe(s)
    original = _anotar_nota_pepe(s, canal_falso, llm_falso)
    corregida = _extraccion(
        cliente=Cliente(nombre="Don Pepe"),
        conceptos=[Concepto(descripcion="pan", precio_unitario_centavos=800)],
    )
    llm_falso.json_respuestas += [_clasificacion(Intencion.corregir), corregida]
    _correr(s, canal_falso, _mensaje("quítale las cocas"))
    s.refresh(original)
    assert original.estado == EstadoMovimiento.anulado
    assert _movimientos(s)[-1].total_centavos == 800


def test_corregir_por_voz_sin_movimientos(s, canal_falso, llm_falso):
    _negocio(s)
    llm_falso.json_respuestas.append(_clasificacion(Intencion.corregir))
    _correr(s, canal_falso, _mensaje("no, eran tres"))
    assert canal_falso.ultimo.texto == textos.NADA_QUE_CORREGIR
    assert _errores(s) == [{"paso": "correccion", "detalle": "SinBorradores"}]


def test_corregir_un_movimiento_anulado(s, canal_falso, llm_falso):
    _preparar_pepe(s)
    movimiento = _anotar_nota_pepe(s, canal_falso, llm_falso)
    movimiento.estado = EstadoMovimiento.anulado
    s.add(movimiento)
    s.commit()
    _correr(s, canal_falso, _boton(f"corregir:{movimiento.id}"))
    assert canal_falso.ultimo.texto == textos.NOTA_NO_VIGENTE
    assert _errores(s)[-1] == {"paso": "correccion", "detalle": "MovimientoYaAnulado"}


def test_corregir_por_voz_no_anula_lo_guardado(s, canal_falso, llm_falso):
    negocio = _preparar_pepe(s)
    guardado = _anotar_nota_pepe(s, canal_falso, llm_falso)
    movimientos.aprobar(s, guardado.id, negocio.id)
    llm_falso.json_respuestas.append(_clasificacion(Intencion.corregir))
    _correr(s, canal_falso, _mensaje("no, eran tres"))
    s.refresh(guardado)
    assert guardado.estado == EstadoMovimiento.aprobado
    assert canal_falso.ultimo.texto == textos.NADA_QUE_CORREGIR
    assert _errores(s)[-1] == {"paso": "correccion", "detalle": "SinBorradores"}


def test_boton_corregir_sobre_lo_guardado_no_lo_anula(s, canal_falso, llm_falso):
    negocio = _preparar_pepe(s)
    guardado = _anotar_nota_pepe(s, canal_falso, llm_falso)
    movimientos.aprobar(s, guardado.id, negocio.id)
    _correr(s, canal_falso, _boton(f"corregir:{guardado.id}"))
    s.refresh(guardado)
    assert guardado.estado == EstadoMovimiento.aprobado
    assert canal_falso.ultimo.texto == textos.YA_GUARDADA
    assert _errores(s)[-1] == {"paso": "correccion", "detalle": "MovimientoYaGuardado"}


def test_abono_guardado_muestra_lo_que_queda(s, canal_falso, llm_falso):
    negocio = _preparar_pepe(s)
    cargo = _anotar_nota_pepe(s, canal_falso, llm_falso)
    movimientos.aprobar(s, cargo.id, negocio.id)

    abono = Extraccion(
        intencion=Intencion.registrar_abono,
        cliente=Cliente(nombre="Don Pepe"),
        monto_mencionado_centavos=2000,
    ).model_dump(mode="json")
    llm_falso.json_respuestas += [_clasificacion(Intencion.registrar_abono), abono]
    _correr(s, canal_falso, _mensaje("Don Pepe me dejó veinte"))
    assert canal_falso.ultimo.texto == textos.BORRADOR_ABONO.format(cliente="Don Pepe", monto="$20")

    nuevo = _movimientos(s)[-1]
    _correr(s, canal_falso, _boton(f"guardar:{nuevo.id}"))
    assert canal_falso.ultimo.texto == textos.ABONO.format(
        cliente="Don Pepe", monto="$20", saldo="$24"
    )


def test_borrador_avisa_si_lo_dicho_no_cuadra(s, canal_falso, llm_falso):
    _preparar_pepe(s)
    nota = _extraccion(
        cliente=Cliente(nombre="Don Pepe"),
        conceptos=[Concepto(descripcion="pan", cantidad=2, precio_unitario_centavos=800)],
        monto_mencionado_centavos=1500,
    )
    llm_falso.json_respuestas += [_clasificacion(Intencion.registrar_cargo), nota]
    _correr(s, canal_falso, _mensaje("dos panes de ocho, son quince"))
    assert canal_falso.ultimo.texto == (
        "Anoto a Don Pepe: 2 pan $16. Total $16. Me dijiste $15; la suma me da $16."
    )
    assert _movimientos(s)[-1].total_centavos == 1600  # manda la suma del código


def test_cargo_sin_conceptos(s, canal_falso, llm_falso):
    _preparar_pepe(s)
    nota = _extraccion(cliente=Cliente(nombre="Don Pepe"), monto_mencionado_centavos=20000)
    llm_falso.json_respuestas += [_clasificacion(Intencion.registrar_cargo), nota]
    _correr(s, canal_falso, _mensaje("Don Pepe me quedó a deber doscientos"))
    assert canal_falso.ultimo.texto == textos.BORRADOR_CARGO_MONTO.format(
        cliente="Don Pepe", total="$200", fecha=""
    )


# --- Botones ----------------------------------------------------------------------------------
def test_guardar_movimiento_inexistente(s, canal_falso, llm_falso):
    _negocio(s)
    _correr(s, canal_falso, _boton("guardar:999"))
    assert canal_falso.ultimo.texto == textos.NOTA_NO_VIGENTE
    assert _errores(s) == [{"paso": "aprobacion", "detalle": "MovimientoNoEncontrado"}]


def test_guardar_dos_veces_no_duplica(s, canal_falso, llm_falso):
    negocio = _preparar_pepe(s)
    movimiento = _anotar_nota_pepe(s, canal_falso, llm_falso)
    _correr(s, canal_falso, _boton(f"guardar:{movimiento.id}"))
    _correr(s, canal_falso, _boton(f"guardar:{movimiento.id}"))
    assert movimientos.saldo_de_cliente(s, negocio.id, movimiento.cliente_id) == 4400
    assert _tipos(s).count("aprobacion") == 1


@pytest.mark.parametrize("boton_id", ["ya_pago:1", "guardar:abc", "", "guardar"])
def test_boton_desconocido_solo_registra_error(s, canal_falso, llm_falso, boton_id):
    _negocio(s)
    _correr(s, canal_falso, _boton(boton_id))
    assert canal_falso.enviados == []
    assert _errores(s) == [{"paso": "boton", "detalle": "BotonDesconocido"}]


# --- Errores de red, cuota y canal ------------------------------------------------------------
def test_cuota_del_llm_agotada(s, canal_falso, monkeypatch):
    _negocio(s)

    async def sin_cuota(*_):
        raise llm.LLMLimiteError("429 con llave secreta", reintentar_en=30)

    monkeypatch.setattr(llm, "extraer_json", sin_cuota)
    _correr(s, canal_falso, _mensaje(NOTA))
    assert canal_falso.ultimo.texto == textos.INTENTA_EN_UN_MOMENTO
    assert _errores(s) == [{"paso": "recepcionista", "detalle": "LLMLimiteError"}]


def test_llm_falla_en_escucha(s, canal_falso, llm_falso, monkeypatch):
    _negocio(s)
    respuestas = [_clasificacion(Intencion.registrar_cargo)]

    async def falla_despues(*_):
        if respuestas:
            return respuestas.pop()
        raise llm.LLMError("sin red")

    monkeypatch.setattr(llm, "extraer_json", falla_despues)
    _correr(s, canal_falso, _mensaje(NOTA))
    assert canal_falso.ultimo.texto == textos.INTENTA_EN_UN_MOMENTO
    assert _errores(s) == [{"paso": "escucha", "detalle": "LLMError"}]


def test_transcripcion_falla(s, canal_falso, monkeypatch):
    _negocio(s)

    async def falla(*_args, **_kw):
        raise stt.TranscripcionError("Groq 500", reintentable=True)

    monkeypatch.setattr(stt, "transcribir", falla)
    _correr(s, canal_falso, _mensaje(tipo=TipoMensaje.audio, audio_id="M1"))
    assert canal_falso.ultimo.texto == textos.NO_TE_ESCUCHE
    assert _errores(s) == [{"paso": "transcripcion", "detalle": "TranscripcionError"}]


def test_falla_la_descarga_del_audio(s, canal_falso, monkeypatch):
    _negocio(s)

    async def sin_audio(*_):
        raise WhatsAppError("HTTP 404 al pedir el audio", status=404)

    monkeypatch.setattr(canal_falso, "descargar_audio", sin_audio)
    _correr(s, canal_falso, _mensaje(tipo=TipoMensaje.audio, audio_id="M1"))
    assert canal_falso.ultimo.texto == textos.INTENTA_EN_UN_MOMENTO
    assert _errores(s) == [{"paso": "audio", "detalle": "WhatsAppError"}]


def test_falla_el_envio_no_reintenta(s, canal_falso, llm_falso, monkeypatch):
    _negocio(s)

    async def sin_red(*_):
        raise TelegramError("No pude conectar")

    monkeypatch.setattr(canal_falso, "enviar_texto", sin_red)
    llm_falso.json_respuestas.append(_clasificacion(Intencion.otro, identidad=True))
    _correr(s, canal_falso, _mensaje("¿quién eres?", canal="telegram"))
    assert _errores(s) == [{"paso": "enviar", "detalle": "TelegramError"}]
    assert "respuesta" not in _tipos(s)


# --- Canal ------------------------------------------------------------------------------------
def test_el_canal_se_elige_por_nombre():
    assert isinstance(orquestador._canal_para("whatsapp"), WhatsApp)
    assert isinstance(orquestador._canal_para("telegram"), Telegram)
    with pytest.raises(ValueError):
        orquestador._canal_para("sms")
