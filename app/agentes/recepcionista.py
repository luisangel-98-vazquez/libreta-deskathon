"""Recepcionista: alta automática con el primer mensaje y ruteo por intención (IA-03).

- `alta_o_buscar`: código puro. El teléfono del canal es la cuenta; no hay formulario.
- `clasificar`: una llamada corta al LLM con prompts/recepcionista.md.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlmodel import Session

from app.contratos import Intencion
from app.db import Negocio


@dataclass
class Clasificacion:
    intencion: Intencion
    pregunta_identidad: bool = False


def alta_o_buscar(s: Session, telefono: str, nombre_perfil: str | None) -> tuple[Negocio, bool]:
    """Devuelve (negocio, es_nuevo). Si es nuevo, el orquestador manda textos.BIENVENIDA."""
    raise NotImplementedError("IA-03")


async def clasificar(texto: str) -> Clasificacion:
    raise NotImplementedError("IA-03")
