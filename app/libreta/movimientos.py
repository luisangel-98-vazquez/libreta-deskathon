"""Ciclo de vida de un movimiento (LIB-03, LIB-07).

borrador --Guardar--> aprobado --Corregir--> (se anula y se crea un borrador nuevo)
Nada se guarda como aprobado sin el toque de Guardar del dueño.
"""

from __future__ import annotations

from sqlmodel import Session

from app.contratos import Extraccion
from app.db import Movimiento


def crear_borrador(s: Session, negocio_id: int, extraccion: Extraccion) -> Movimiento:
    """Busca o crea el cliente, calcula el total con contador.py y guarda en estado borrador."""
    raise NotImplementedError("LIB-03")


def aprobar(s: Session, movimiento_id: int, negocio_id: int) -> Movimiento:
    """Pasa a aprobado; si tiene fecha_pago, programa recordatorio (LIB-06)."""
    raise NotImplementedError("LIB-03")


def corregir(s: Session, movimiento_id: int, negocio_id: int, extraccion: Extraccion) -> Movimiento:
    """Anula el movimiento y crea un borrador nuevo con la corrección."""
    raise NotImplementedError("LIB-07")
