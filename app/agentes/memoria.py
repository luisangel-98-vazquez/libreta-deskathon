"""Memoria: contesta preguntas con las herramientas de app/libreta/consultas.py (IA-06).

El LLM sólo redacta; todo número sale de una herramienta. Prompt: prompts/memoria.md.

Cada herramienta se envuelve para guardar lo que devolvió. Antes de entregar la respuesta se
revisa en código que cada cifra en pesos (`$94`, `$1,240.50`) aparezca en alguna de esas salidas;
si el modelo inventó o calculó una, se le pide redactar de nuevo una vez y, si insiste, se lanza
`LLMError` (el orquestador ya lo maneja). `LLMError` y `LLMLimiteError` del cliente se propagan.
"""

from __future__ import annotations

import functools
import json
import re
from collections.abc import Callable
from datetime import date
from typing import Any

from sqlmodel import Session

from app.agentes import cargar_prompt
from app.ia import llm
from app.libreta import consultas

_HERRAMIENTAS = (
    consultas.saldo_cliente,
    consultas.deudores,
    consultas.movimientos_cliente,
    consultas.total_por_cobrar,
)
_PESOS = re.compile(r"\$\s?\d[\d,]*(?:\.\d+)?")
_PESOS_EN_LETRA = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*pesos\b", re.IGNORECASE)
_AVISO_CIFRAS = (
    "\n\nAviso: tu respuesta anterior traía cifras que las herramientas no devolvieron "
    "({cifras}). Vuelve a contestar copiando los montos tal cual salen de las herramientas."
)


def _cifras(texto: str) -> set[str]:
    """Montos en pesos de un texto, normalizados ('$ 1,240' y '1,240 pesos' -> '$1,240')."""
    con_signo = {re.sub(r"\s", "", m) for m in _PESOS.findall(texto)}
    return con_signo | {f"${m}" for m in _PESOS_EN_LETRA.findall(texto)}


def _cifras_ajenas(respuesta: str, salidas: list[tuple[str, Any]]) -> set[str]:
    """Cifras de la respuesta que no aparecen en la salida de ninguna herramienta."""
    permitidas: set[str] = set()
    for _, salida in salidas:
        permitidas |= _cifras(json.dumps(salida, ensure_ascii=False, default=str))
    return _cifras(respuesta) - permitidas


def _registrando(
    nombre: str, funcion: Callable[..., Any], salidas: list[tuple[str, Any]], *args: Any, **kw: Any
) -> Callable[..., Any]:
    """`funcion` ya amarrada a (args, kw), que además guarda lo que devuelve en `salidas`.

    Conserva firma, tipos y docstring de la herramienta: eso es lo que ve el modelo.
    """

    @functools.wraps(funcion)
    def envoltura(*a: Any, **k: Any) -> Any:
        resultado = funcion(*a, **k)
        salidas.append((nombre, resultado))
        return resultado

    return functools.partial(envoltura, *args, **kw)


async def responder(
    s: Session,
    negocio_id: int,
    pregunta: str,
    fecha_referencia: date,
    usadas: list[str] | None = None,
) -> str:
    """Respuesta a la pregunta del dueño, con cifras verificadas contra las herramientas.

    Si se pasa `usadas`, se llena con los nombres de las herramientas que se llamaron (en orden).
    """
    sistema = cargar_prompt("memoria", fecha_referencia=fecha_referencia.isoformat())
    salidas: list[tuple[str, Any]] = []
    herramientas: dict[str, Callable[..., Any]] = {}
    for f in _HERRAMIENTAS:
        kw = {"hoy": fecha_referencia} if f is consultas.deudores else {}
        herramientas[f.__name__] = _registrando(f.__name__, f, salidas, s, negocio_id, **kw)

    usuario = pregunta
    ajenas: set[str] = set()
    for _ in range(2):
        respuesta = await llm.responder_con_herramientas(sistema, usuario, herramientas)
        ajenas = _cifras_ajenas(respuesta, salidas)
        if not ajenas:
            if usadas is not None:
                usadas.extend(n for n, _ in salidas)
            return respuesta
        usuario = pregunta + _AVISO_CIFRAS.format(cifras=", ".join(sorted(ajenas)))
    raise llm.LLMError(f"Memoria dio cifras que no vienen de las herramientas: {sorted(ajenas)}.")
