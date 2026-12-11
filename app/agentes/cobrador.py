"""Cobrador: recordatorios y resumen semanal (LIB-06, redacción IA-08).

- `revisar(fecha)`: cada mañana con APScheduler, o desde POST /api/demo/simular-fecha.
  Para cada recordatorio pendiente con fecha <= `fecha`, avisa AL DUEÑO (textos.RECORDATORIO)
  y le manda aparte el mensaje listo para reenviar. Nunca le escribe al cliente.
- `resumen_semanal(negocio_id)`: el lunes por la mañana, con consultas.deudores.
Máximo un aviso por día por negocio, más el resumen semanal.
"""

from __future__ import annotations

from datetime import date

from sqlmodel import Session


async def revisar(s: Session, fecha: date) -> int:
    """Devuelve cuántos avisos mandó."""
    raise NotImplementedError("LIB-06")


async def redactar_mensaje_cliente(cliente: str, saldo: str, negocio: str) -> str:
    """Usa prompts/cobrador.md; si falla el LLM, textos.MENSAJE_PARA_CLIENTE."""
    raise NotImplementedError("IA-08")


async def resumen_semanal(s: Session, negocio_id: int) -> str:
    raise NotImplementedError("LIB-06")
