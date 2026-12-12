"""Cobrador: recordatorios y resumen semanal (LIB-06, redacción IA-08).

- `revisar(s, fecha)`: cada mañana con APScheduler, o desde POST /api/demo/simular-fecha.
  Para el recordatorio pendiente con fecha <= `fecha`, avisa AL DUEÑO (textos.RECORDATORIO)
  y le manda aparte el mensaje listo para reenviar. Nunca le escribe al cliente.
- `resumen_semanal(s, negocio_id)`: el lunes por la mañana, con consultas.deudores.
Máximo un aviso por día por negocio, más el resumen semanal.

El canal por el que se le avisa al dueño sale de la variable `CANAL_AVISOS` (`whatsapp` por
defecto, `telegram` para la demo) o del parámetro `canal` (pruebas).
"""

from __future__ import annotations

import logging
import os
import re
from datetime import date

from sqlmodel import Session, select

from app import contador, eventos, textos
from app.agentes import cargar_prompt
from app.canales.base import Canal
from app.contratos import TipoEvento
from app.db import Cliente, Evento, Negocio, Recordatorio
from app.ia import llm  # por módulo: los fixtures de tests/fakes.py lo reemplazan
from app.libreta import consultas

log = logging.getLogger("libreta")

_ESQUEMA_MENSAJE = {
    "type": "object",
    "properties": {"mensaje": {"type": "string"}},
    "required": ["mensaje"],
    "additionalProperties": False,
}
_MAX_CARACTERES = 280
_PROHIBIDAS = ("adeudo", "moroso", "requerimiento", "deuda", "cobranza", "legal", "interes")
_MONTO = re.compile(r"\$\s?[\d,]+(?:\.\d+)?")
_TOP = 3


# --- Mensaje para el cliente (IA-08) ------------------------------------------------------------
def _plantilla(cliente: str, saldo: str, negocio: str) -> str:
    return textos.MENSAJE_PARA_CLIENTE.format(cliente=cliente, saldo=saldo, negocio=negocio)


def _valido(mensaje: object, saldo: str) -> str | None:
    """El texto limpio si cumple las reglas; si no, None (se usa la plantilla)."""
    if not isinstance(mensaje, str):
        return None
    texto = mensaje.strip()
    if not texto or len(texto) > _MAX_CARACTERES:
        return None
    if len([linea for linea in texto.splitlines() if linea.strip()]) > 2:
        return None
    if any(p in texto.lower() for p in _PROHIBIDAS):
        return None
    montos = _MONTO.findall(texto)
    if saldo not in texto or any(m.replace(" ", "") != saldo for m in montos):
        return None  # el LLM no puede cambiar ni inventar montos
    return texto


async def redactar_mensaje_cliente(cliente: str, saldo: str, negocio: str) -> str:
    """Usa prompts/cobrador.md; si falla el LLM, textos.MENSAJE_PARA_CLIENTE.

    `saldo` llega ya formateado por el código (`contador.formato_pesos`): el modelo sólo lo copia.
    """
    sistema = cargar_prompt(
        "cobrador", cliente=cliente, saldo=saldo, negocio=negocio, trato="usted"
    )
    try:
        crudo = await llm.extraer_json(
            sistema, f"Cliente: {cliente}. Saldo: {saldo}.", _ESQUEMA_MENSAJE
        )
    except llm.LLMError as e:  # incluye LLMLimiteError
        log.warning("Cobrador: sin LLM (%s); uso la plantilla", type(e).__name__)
        return _plantilla(cliente, saldo, negocio)
    mensaje = _valido(crudo.get("mensaje") if isinstance(crudo, dict) else None, saldo)
    return mensaje or _plantilla(cliente, saldo, negocio)


# --- Resumen semanal ----------------------------------------------------------------------------
async def resumen_semanal(s: Session, negocio_id: int) -> str:
    """Texto del resumen de los lunes; cadena vacía si nadie debe (no hay nada que avisar)."""
    deudores = consultas.deudores(s, negocio_id)
    if not deudores:
        return ""
    total = consultas.total_por_cobrar(s, negocio_id)
    top = ", ".join(f"{d['cliente']} ({d['saldo']})" for d in deudores[:_TOP])
    return textos.RESUMEN_SEMANAL.format(total=total["total"], n=len(deudores), top=top)


# --- Revisión diaria ----------------------------------------------------------------------------
def _canal_por_defecto() -> Canal:
    from app import orquestador  # import tardío: orquestador carga canales y agentes

    return orquestador._canal_para(os.getenv("CANAL_AVISOS", "whatsapp").strip().lower())


def _ya_hecho(s: Session, negocio_id: int, tipo: TipoEvento, marca: str, fecha: date) -> bool:
    """¿Ya hay un evento de ese tipo y marca para ese negocio en esa fecha (simulada)?"""
    filas = s.exec(
        select(Evento).where(Evento.negocio_id == negocio_id, Evento.tipo == tipo.value)
    ).all()
    return any(
        e.datos_json.get("fecha") == fecha.isoformat() and e.datos_json.get("aviso", marca) == marca
        for e in filas
    )


def _saldo(s: Session, negocio_id: int, cliente_id: int) -> int:
    from app.libreta import movimientos

    return movimientos.saldo_de_cliente(s, negocio_id, cliente_id)


async def _avisar_recordatorio(s: Session, negocio: Negocio, canal: Canal, fecha: date) -> int:
    if _ya_hecho(s, negocio.id, TipoEvento.recordatorio_enviado, "recordatorio", fecha):
        return 0
    pendientes = s.exec(
        select(Recordatorio).where(
            Recordatorio.negocio_id == negocio.id,
            Recordatorio.estado == "pendiente",
            Recordatorio.fecha <= fecha,
        )
    ).all()
    candidatos: list[tuple[int, Recordatorio]] = []
    for r in pendientes:
        saldo = _saldo(s, negocio.id, r.cliente_id)
        if saldo <= 0:
            r.estado = "cancelado"  # ya pagó: no hay nada que recordar
            s.add(r)
        else:
            candidatos.append((saldo, r))
    s.commit()
    if not candidatos:
        return 0

    # Uno solo al día: el que más debe (y el más antiguo si empatan); los demás esperan.
    saldo, r = max(candidatos, key=lambda c: (c[0], -c[1].fecha.toordinal(), -(c[1].id or 0)))
    cliente = s.get(Cliente, r.cliente_id)
    saldo_txt = contador.formato_pesos(saldo)
    mensaje = await redactar_mensaje_cliente(
        cliente.nombre, saldo_txt, negocio.nombre or "mi negocio"
    )

    # Siempre al dueño (negocio.telefono), nunca al teléfono del cliente.
    await canal.enviar_texto(
        negocio.telefono, textos.RECORDATORIO.format(cliente=cliente.nombre, saldo=saldo_txt)
    )
    await canal.enviar_texto(negocio.telefono, mensaje)

    r.estado = "enviado"
    s.add(r)
    s.commit()
    eventos.registrar(
        s,
        TipoEvento.recordatorio_enviado,
        {
            "cliente": cliente.nombre,
            "saldo": saldo_txt,
            "mensaje_para_cliente": mensaje,
            "fecha": fecha.isoformat(),
            "aviso": "recordatorio",
        },
        negocio_id=negocio.id,
    )
    return 1


async def _avisar_resumen(s: Session, negocio: Negocio, canal: Canal, fecha: date) -> int:
    if fecha.weekday() != 0 or _ya_hecho(s, negocio.id, TipoEvento.respuesta, "resumen", fecha):
        return 0
    texto = await resumen_semanal(s, negocio.id)
    if not texto:
        return 0
    await canal.enviar_texto(negocio.telefono, texto)
    eventos.registrar(
        s,
        TipoEvento.respuesta,
        {"texto": texto, "fecha": fecha.isoformat(), "aviso": "resumen"},
        negocio_id=negocio.id,
    )
    return 1


async def revisar(s: Session, fecha: date, canal: Canal | None = None) -> int:
    """Devuelve cuántos avisos mandó (recordatorios y resúmenes de los lunes).

    Un fallo del canal con un negocio se registra como evento `error` y no frena a los demás.
    """
    canal = canal or _canal_por_defecto()
    enviados = 0
    for negocio in s.exec(select(Negocio)).all():
        for paso in (_avisar_recordatorio, _avisar_resumen):
            try:
                enviados += await paso(s, negocio, canal, fecha)
            except Exception as e:
                log.warning("Cobrador: falló %s: %s", paso.__name__, type(e).__name__)
                s.rollback()
                eventos.registrar(
                    s,
                    TipoEvento.error,
                    {"paso": "cobrador", "detalle": type(e).__name__},
                    negocio_id=negocio.id,
                )
    return enviados
