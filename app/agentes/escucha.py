"""Escucha: transcripción → Extraccion (IA-04).

Usa prompts/escucha.md y docs/extraccion.schema.json con `ia.llm.extraer_json`, y valida la
respuesta con `Extraccion.model_validate`. Si el LLM devuelve algo inválido, reintenta una vez
y si vuelve a fallar devuelve intencion=otro con la duda anotada (nunca inventa).

Las fechas relativas ("el viernes", "a fin de mes") las resuelve el modelo, pero con un
calendario calculado aquí en código para que no tenga que contar días.

Pruebas: tests/test_escucha.py (sin red) y tests/test_escucha_casos.py, que corre los casos de
tests/casos/extraccion/ con el modelo real.
"""

from __future__ import annotations

import calendar
import json
from datetime import date, timedelta
from functools import cache
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.agentes import cargar_prompt
from app.contratos import Extraccion, Intencion
from app.ia import llm

_ESQUEMA = Path(__file__).resolve().parents[2] / "docs" / "extraccion.schema.json"
_DIAS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
_MAX_ERROR = 600

DUDA_SIN_EXTRACCION = "No pude leer la nota en el formato de la libreta; no anoté nada."


@cache
def _esquema() -> dict[str, Any]:
    """El JSON Schema de `Extraccion` (docs/extraccion.schema.json), leído una sola vez."""
    return json.loads(_ESQUEMA.read_text(encoding="utf-8"))


def dia_semana(dia: date) -> str:
    """Nombre del día en español, en minúsculas: 'martes'."""
    return _DIAS[dia.weekday()]


def _fin_de_mes(dia: date) -> date:
    return dia.replace(day=calendar.monthrange(dia.year, dia.month)[1])


def _proxima_quincena(hoy: date) -> date:
    """El siguiente día 15 o último día del mes, estrictamente después de hoy."""
    quince = hoy.replace(day=15)
    if hoy < quince:
        return quince
    fin = _fin_de_mes(hoy)
    if hoy < fin:
        return fin
    return (fin + timedelta(days=1)).replace(day=15)


def _proximo_fin_de_mes(hoy: date) -> date:
    fin = _fin_de_mes(hoy)
    return fin if hoy < fin else _fin_de_mes(fin + timedelta(days=1))


def calendario(hoy: date) -> str:
    """Fechas ya calculadas para que el modelo sólo elija (no cuente días)."""
    lineas = [
        f"- hoy: {dia_semana(hoy)} {hoy.isoformat()}",
        f"- mañana: {dia_semana(hoy + timedelta(days=1))} {(hoy + timedelta(days=1)).isoformat()}",
        f"- pasado mañana: {dia_semana(hoy + timedelta(days=2))} "
        f"{(hoy + timedelta(days=2)).isoformat()}",
    ]
    for i in range(1, 8):
        dia = hoy + timedelta(days=i)
        lineas.append(f"- el {dia_semana(dia)} (el próximo): {dia.isoformat()}")
    lineas.append(f"- a fin de mes: {_proximo_fin_de_mes(hoy).isoformat()}")
    lineas.append(f"- en la quincena: {_proxima_quincena(hoy).isoformat()}")
    return "\n".join(lineas)


def _sistema(hoy: date, giro: str, clientes_conocidos: list[str] | None) -> str:
    return cargar_prompt(
        "escucha",
        fecha_referencia=hoy.isoformat(),
        dia_semana=dia_semana(hoy),
        giro=giro,
        clientes_conocidos=", ".join(clientes_conocidos) if clientes_conocidos else "(ninguno)",
        calendario=calendario(hoy),
    )


def _resumen_error(error: ValidationError) -> str:
    partes = []
    for e in error.errors():
        lugar = ".".join(str(p) for p in e["loc"]) or "(raíz)"
        partes.append(f"{lugar}: {e['msg']}")
    return "; ".join(partes)[:_MAX_ERROR]


def _validar(crudo: Any, texto: str) -> Extraccion:
    """Valida contra el contrato y aplica las defensas en código.

    - `texto_original` siempre es el texto recibido, lo diga o no el modelo.
    - `precio_sugerido` siempre es False: Escucha no completa precios (eso es del catálogo,
      app/libreta/completar.py). Un precio dicho es dicho; uno no dicho va en None.
    """
    if not isinstance(crudo, dict):
        raise ValueError(f"se esperaba un objeto JSON, llegó {type(crudo).__name__}")
    extraccion = Extraccion.model_validate({**crudo, "texto_original": texto})
    for concepto in extraccion.conceptos:
        concepto.precio_sugerido = False
    return extraccion


async def extraer(
    texto: str,
    fecha_referencia: date,
    giro: str = "tiendita",
    clientes_conocidos: list[str] | None = None,
) -> Extraccion:
    """Convierte la nota del dueño en una `Extraccion` del contrato.

    `fecha_referencia` es "hoy" para el negocio: de ahí salen las fechas absolutas de pago.
    Si el modelo responde algo que no cumple el contrato, reintenta una vez diciéndole qué
    falló; si vuelve a fallar, devuelve `intencion=otro` con la duda anotada y sin datos.

    Errores: `llm.LLMError` y `llm.LLMLimiteError` (sin red, sin llave, cuota agotada, o el
    modelo no devolvió JSON ni con el reintento interno de `llm.extraer_json`) NO se atrapan
    aquí: suben al orquestador, que decide qué texto de app/textos.py ve el usuario.
    """
    sistema = _sistema(fecha_referencia, giro, clientes_conocidos)
    esquema = _esquema()
    error: str | None = None
    for _ in range(2):
        if error is None:
            sistema_intento = sistema
        else:
            sistema_intento = (
                f"{sistema}\n\n## Tu respuesta anterior no cumplió el esquema\n\n{error}\n"
                "Responde de nuevo con el JSON completo y corregido."
            )
        crudo = await llm.extraer_json(sistema_intento, texto, esquema)
        try:
            return _validar(crudo, texto)
        except ValidationError as e:
            error = _resumen_error(e)
        except ValueError as e:
            error = str(e)[:_MAX_ERROR]
    return Extraccion(intencion=Intencion.otro, texto_original=texto, dudas=[DUDA_SIN_EXTRACCION])
