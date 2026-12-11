"""Memoria: contesta preguntas con las herramientas de app/libreta/consultas.py (IA-06).

El LLM sólo redacta; todo número sale de una herramienta. Prompt: prompts/memoria.md.
"""

from __future__ import annotations

from datetime import date

from sqlmodel import Session


async def responder(s: Session, negocio_id: int, pregunta: str, fecha_referencia: date) -> str:
    raise NotImplementedError("IA-06")
