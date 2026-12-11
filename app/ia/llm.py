"""Cliente de LLM independiente del proveedor (IA-01).

Dos capacidades, y nada más:
1. `extraer_json`: salida estructurada que cumple un JSON Schema (Escucha, Recepcionista).
2. `responder_con_herramientas`: el modelo llama funciones de app/libreta/consultas.py y
   redacta con lo que devuelven (Memoria).

El proveedor y el modelo salen de LLM_MODEL / LLM_API_KEY. Cambiar de proveedor no debe
tocar a los agentes: sólo este archivo.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


async def extraer_json(sistema: str, usuario: str, esquema: dict[str, Any]) -> dict[str, Any]:
    """Devuelve un dict que valida contra `esquema`. Temperatura 0."""
    raise NotImplementedError("IA-01")


async def responder_con_herramientas(
    sistema: str,
    usuario: str,
    herramientas: dict[str, Callable[..., Any]],
    max_vueltas: int = 4,
) -> str:
    """Bucle de uso de herramientas; devuelve el texto final para el usuario."""
    raise NotImplementedError("IA-01")
