"""Clientes del negocio (LIB-01).

Coincidencia aproximada sin adivinar: "don pepe" y "Don Pepe" son el mismo; si "Pepe" se
parece a dos clientes, se devuelve la lista para que el dueño elija.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlmodel import Session

from app.db import Cliente


@dataclass
class Resultado:
    cliente: Cliente | None = None
    ambiguos: list[str] | None = None
    es_nuevo: bool = False


def buscar_o_crear(
    s: Session, negocio_id: int, nombre: str | None, referencia: str | None = None
) -> Resultado:
    raise NotImplementedError("LIB-01")
