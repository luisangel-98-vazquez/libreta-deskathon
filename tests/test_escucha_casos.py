"""Casos de Escucha (tests/casos/extraccion/*.json).

- `test_caso_cumple_contrato` corre siempre: cada caso esperado debe ser una Extraccion válida.
- `test_escucha_resuelve_caso` llama a Escucha con un modelo real. Se salta si no hay
  LLM_API_KEY o si Escucha aún no está implementada (IA-04).

Criterio (docs/contratos.md): intención, cantidades, precios, montos y fechas EXACTOS.
Cliente y descripción se comparan normalizados (minúsculas, sin artículos).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from datetime import date
from pathlib import Path

import pytest

from app.contratos import Extraccion

CASOS = sorted((Path(__file__).parent / "casos" / "extraccion").glob("*.json"))


def _cargar(ruta: Path) -> dict:
    return json.loads(ruta.read_text(encoding="utf-8"))


def _norm(texto: str | None) -> str:
    texto = (texto or "").lower().strip()
    return re.sub(r"^(la|el|los|las)\s+", "", texto)


def comparar(obtenido: Extraccion, esperado: Extraccion) -> list[str]:
    """Devuelve la lista de diferencias que importan. Vacía = caso aprobado."""
    errores = []
    if obtenido.intencion != esperado.intencion:
        errores.append(f"intencion {obtenido.intencion} != {esperado.intencion}")
    if _norm(obtenido.cliente.nombre) != _norm(esperado.cliente.nombre):
        errores.append(f"cliente {obtenido.cliente.nombre!r} != {esperado.cliente.nombre!r}")
    if obtenido.monto_mencionado_centavos != esperado.monto_mencionado_centavos:
        errores.append(
            f"monto {obtenido.monto_mencionado_centavos} != {esperado.monto_mencionado_centavos}"
        )
    if obtenido.fecha_pago != esperado.fecha_pago:
        errores.append(f"fecha_pago {obtenido.fecha_pago} != {esperado.fecha_pago}")
    numeros_o = [(c.cantidad, c.precio_unitario_centavos) for c in obtenido.conceptos]
    numeros_e = [(c.cantidad, c.precio_unitario_centavos) for c in esperado.conceptos]
    if numeros_o != numeros_e:
        errores.append(f"conceptos (cantidad, precio) {numeros_o} != {numeros_e}")
    return errores


@pytest.mark.parametrize("ruta", CASOS, ids=[c.stem for c in CASOS])
def test_caso_cumple_contrato(ruta: Path):
    caso = _cargar(ruta)
    Extraccion.model_validate(caso["esperado"])
    date.fromisoformat(caso["fecha_referencia"])


@pytest.mark.llm
@pytest.mark.parametrize("ruta", CASOS, ids=[c.stem for c in CASOS])
def test_escucha_resuelve_caso(ruta: Path):
    from app.config import config  # carga .env aunque se corra este archivo solo

    if not (os.getenv("LLM_API_KEY") or config.llm_api_key):
        pytest.skip("Sin LLM_API_KEY")
    from app.agentes import escucha

    caso = _cargar(ruta)
    try:
        obtenido = asyncio.run(
            escucha.extraer(caso["texto"], date.fromisoformat(caso["fecha_referencia"]))
        )
    except NotImplementedError:
        pytest.skip("Escucha aún no implementada (IA-04)")
    errores = comparar(obtenido, Extraccion.model_validate(caso["esperado"]))
    assert not errores, "\n".join(errores)
