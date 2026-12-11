"""Herramientas que usa Memoria (LIB-05). Son las ÚNICAS fuentes de números para responder.

Cada función devuelve datos planos (dict/list) con montos en centavos y ya formateados
con `contador.formato_pesos`, para que el LLM sólo los copie.
"""

from __future__ import annotations

from sqlmodel import Session


def saldo_cliente(s: Session, negocio_id: int, nombre: str) -> dict:
    """{'cliente': str, 'saldo_centavos': int, 'saldo': '$94', 'movimientos': [...últimos 5]}

    Si hay varios clientes parecidos, devuelve {'ambiguo': [nombres]} en lugar de adivinar.
    """
    raise NotImplementedError("LIB-05")


def deudores(s: Session, negocio_id: int, min_dias: int | None = None) -> list[dict]:
    """Clientes con saldo > 0, del mayor al menor. `min_dias`: sólo deudas con esa antigüedad."""
    raise NotImplementedError("LIB-05")


def movimientos_cliente(s: Session, negocio_id: int, nombre: str, limite: int = 10) -> list[dict]:
    raise NotImplementedError("LIB-05")


def total_por_cobrar(s: Session, negocio_id: int) -> dict:
    """{'total_centavos': int, 'total': '$1,240', 'clientes': int}"""
    raise NotImplementedError("LIB-05")
