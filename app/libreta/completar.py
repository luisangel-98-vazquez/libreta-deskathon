"""Completar con el historial del negocio (LIB-04).

Regla: la IA nunca inventa dinero y el agente no hace cuestionarios. Lo que falte sale del
catálogo propio del negocio (tabla `precios`) y se marca `precio_sugerido=True`.
Si un concepto nunca se ha anotado, queda en None y el flujo hace LA ÚNICA pregunta permitida:
"Es la primera vez que anotas X. ¿A cuánto la das?"
"""

from __future__ import annotations

from sqlmodel import Session

from app.contratos import Extraccion


def completar_precios(extraccion: Extraccion, negocio_id: int, s: Session) -> Extraccion:
    """Devuelve una copia con precios faltantes llenados desde el catálogo."""
    raise NotImplementedError("LIB-04")


def recordar_precios(extraccion: Extraccion, negocio_id: int, s: Session) -> None:
    """Tras aprobar, guarda los precios dichos en voz como los nuevos del catálogo."""
    raise NotImplementedError("LIB-04")
