"""Escucha: transcripción → Extraccion (IA-04).

Usa prompts/escucha.md y docs/extraccion.schema.json con `ia.llm.extraer_json`, y valida la
respuesta con `Extraccion.model_validate`. Si el LLM devuelve algo inválido, reintenta una vez
y si vuelve a fallar devuelve intencion=otro con la duda anotada (nunca inventa).

Pruebas: tests/test_escucha_casos.py corre los casos de tests/casos/extraccion/.
"""

from __future__ import annotations

from datetime import date

from app.contratos import Extraccion


async def extraer(
    texto: str,
    fecha_referencia: date,
    giro: str = "tiendita",
    clientes_conocidos: list[str] | None = None,
) -> Extraccion:
    raise NotImplementedError("IA-04")
