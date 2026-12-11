"""Registro de eventos para el panel. Cada paso del flujo llama a `registrar`.

El panel sólo lee GET /api/eventos?desde=<id>. No guardes aquí llaves ni el audio.
"""

from __future__ import annotations

from sqlmodel import Session, select

from app.contratos import EventoPublico, TipoEvento
from app.db import Evento


def registrar(s: Session, tipo: TipoEvento, datos: dict, negocio_id: int | None = None) -> Evento:
    evento = Evento(negocio_id=negocio_id, tipo=tipo.value, datos_json=datos)
    s.add(evento)
    s.commit()
    s.refresh(evento)
    return evento


def listar(s: Session, desde: int = 0, limite: int = 200) -> list[EventoPublico]:
    filas = s.exec(select(Evento).where(Evento.id > desde).order_by(Evento.id).limit(limite)).all()
    return [
        EventoPublico(
            id=e.id,
            negocio_id=e.negocio_id,
            tipo=TipoEvento(e.tipo),
            datos=e.datos_json,
            creado_en=e.creado_en,
        )
        for e in filas
    ]
