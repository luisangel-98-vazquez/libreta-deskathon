"""Cliente de LLM independiente del proveedor (IA-01).

Dos capacidades, y nada más:
1. `extraer_json`: salida estructurada que cumple un JSON Schema (Escucha, Recepcionista).
2. `responder_con_herramientas`: el modelo llama funciones de app/libreta/consultas.py y
   redacta con lo que devuelven (Memoria).

Habla con cualquier endpoint `/chat/completions` compatible con OpenAI (Gemini, Groq, Ollama,
OpenRouter...) con `httpx`, sin SDK de proveedor. El proveedor sale de `LLM_BASE_URL`,
`LLM_API_KEY` y `LLM_MODEL` (ver `app/config.py`). Cambiar de proveedor no toca a los agentes:
sólo `.env` o, si hiciera falta, este archivo.

Esto es sólo transporte: no valida contra el esquema (eso lo hace quien llama con Pydantic) y
nunca calcula montos.

Para pruebas: `_cliente()` crea el `httpx.AsyncClient`; las pruebas lo reemplazan con
`monkeypatch` por uno con `httpx.MockTransport`. La configuración se lee de la variable de
módulo `config`, que también se puede reemplazar.
"""

from __future__ import annotations

import inspect
import json
import re
import types
import typing
from collections.abc import Callable
from functools import partial
from typing import Any

import httpx

from app.config import config

_TIMEOUT_SEGUNDOS = 60.0
_MAX_DETALLE = 200


# --- Errores ------------------------------------------------------------------------------------
class LLMError(RuntimeError):
    """Falla al hablar con el modelo. El mensaje nunca incluye la llave ni la respuesta entera."""


class LLMLimiteError(LLMError):
    """El proveedor respondió 429: se acabó la cuota del plan gratuito o hay que esperar."""

    def __init__(self, mensaje: str, reintentar_en: float | None = None) -> None:
        super().__init__(mensaje)
        self.reintentar_en = reintentar_en


class _RespuestaRechazada(LLMError):
    """4xx distinto de 401/403/429: el proveedor no aceptó la petición (p. ej. `json_schema`)."""


# --- Transporte ---------------------------------------------------------------------------------
def _cliente() -> httpx.AsyncClient:
    """Cliente HTTP. Las pruebas lo reemplazan por uno con `httpx.MockTransport`."""
    return httpx.AsyncClient(timeout=_TIMEOUT_SEGUNDOS)


def _url() -> str:
    if not config.llm_base_url:
        raise LLMError("Falta LLM_BASE_URL en .env (p. ej. la URL compatible con OpenAI).")
    return config.llm_base_url.rstrip("/") + "/chat/completions"


def _cabeceras() -> dict[str, str]:
    if not config.llm_api_key:
        raise LLMError("Falta LLM_API_KEY en .env: no puedo llamar al modelo sin llave.")
    return {"Authorization": f"Bearer {config.llm_api_key}", "Content-Type": "application/json"}


def _modelo() -> str:
    if not config.llm_model:
        raise LLMError("Falta LLM_MODEL en .env (el nombre del modelo del proveedor).")
    return config.llm_model


def _detalle_error(respuesta: httpx.Response) -> str:
    """Mensaje corto del proveedor, recortado y sin la llave, para depurar."""
    try:
        cuerpo = respuesta.json()
    except ValueError:
        return ""
    if isinstance(cuerpo, list) and cuerpo:  # Gemini a veces envuelve el error en una lista
        cuerpo = cuerpo[0]
    error = cuerpo.get("error") if isinstance(cuerpo, dict) else None
    mensaje = error.get("message") if isinstance(error, dict) else error
    if not isinstance(mensaje, str):
        return ""
    if config.llm_api_key:
        mensaje = mensaje.replace(config.llm_api_key, "***")
    return mensaje[:_MAX_DETALLE]


def _segundos(valor: str | None) -> float | None:
    try:
        return float(valor) if valor else None
    except ValueError:
        return None


async def _completar(cliente: httpx.AsyncClient, cuerpo: dict[str, Any]) -> dict[str, Any]:
    """POST a /chat/completions y devuelve `choices[0].message`."""
    url, cabeceras = _url(), _cabeceras()
    try:
        respuesta = await cliente.post(url, headers=cabeceras, json=cuerpo)
    except httpx.TimeoutException as e:
        raise LLMError("El modelo tardó demasiado en responder.") from e
    except httpx.HTTPError as e:
        raise LLMError(f"No pude conectar con el modelo ({type(e).__name__}).") from e

    codigo = respuesta.status_code
    if codigo >= 400:
        detalle = _detalle_error(respuesta)
        sufijo = f": {detalle}" if detalle else ""
        if codigo == 429:
            espera = _segundos(respuesta.headers.get("retry-after"))
            raise LLMLimiteError(
                f"Se alcanzó el límite de uso del modelo (429); intenta más tarde{sufijo}",
                reintentar_en=espera,
            )
        if codigo in (401, 403):
            raise LLMError(f"El proveedor rechazó la llave LLM_API_KEY ({codigo}){sufijo}")
        if codigo < 500:
            raise _RespuestaRechazada(f"El proveedor rechazó la petición ({codigo}){sufijo}")
        raise LLMError(f"El proveedor del modelo falló ({codigo}){sufijo}")

    try:
        datos = respuesta.json()
        mensaje = datos["choices"][0]["message"]
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise LLMError("La respuesta del modelo no tiene el formato esperado.") from e
    if not isinstance(mensaje, dict):
        raise LLMError("La respuesta del modelo no tiene el formato esperado.")
    return mensaje


# --- Salida estructurada ------------------------------------------------------------------------
_CERCA = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


def _parsear_objeto(texto: Any) -> dict[str, Any] | None:
    """El JSON del contenido, tolerando cercas de markdown. `None` si no es un objeto JSON."""
    if not isinstance(texto, str):
        return None
    texto = texto.strip()
    cerca = _CERCA.match(texto)
    if cerca:
        texto = cerca.group(1)
    try:
        valor = json.loads(texto)
    except ValueError:
        return None
    return valor if isinstance(valor, dict) else None


def _nombre_esquema(esquema: dict[str, Any]) -> str:
    nombre = re.sub(r"[^a-zA-Z0-9_-]", "_", str(esquema.get("title") or "respuesta"))
    return nombre[:64] or "respuesta"


async def extraer_json(sistema: str, usuario: str, esquema: dict[str, Any]) -> dict[str, Any]:
    """Devuelve el dict que produjo el modelo para `esquema`. Temperatura 0.

    Primero pide `response_format` `json_schema` estricto. Si el proveedor lo rechaza (4xx) o la
    respuesta no es un objeto JSON, reintenta una vez en modo `json_object` con el esquema en el
    mensaje de sistema. No valida contra el esquema: eso lo hace quien llama (`model_validate`).
    """
    modelo = _modelo()
    async with _cliente() as cliente:
        try:
            mensaje = await _completar(
                cliente,
                {
                    "model": modelo,
                    "temperature": 0,
                    "messages": [
                        {"role": "system", "content": sistema},
                        {"role": "user", "content": usuario},
                    ],
                    "response_format": {
                        "type": "json_schema",
                        "json_schema": {
                            "name": _nombre_esquema(esquema),
                            "schema": esquema,
                            "strict": True,
                        },
                    },
                },
            )
            objeto = _parsear_objeto(mensaje.get("content"))
            if objeto is not None:
                return objeto
        except _RespuestaRechazada:
            pass

        sistema_con_esquema = (
            f"{sistema}\n\nResponde únicamente con un objeto JSON que cumpla este JSON Schema, "
            f"sin texto adicional:\n{json.dumps(esquema, ensure_ascii=False)}"
        )
        try:
            mensaje = await _completar(
                cliente,
                {
                    "model": modelo,
                    "temperature": 0,
                    "messages": [
                        {"role": "system", "content": sistema_con_esquema},
                        {"role": "user", "content": usuario},
                    ],
                    "response_format": {"type": "json_object"},
                },
            )
        except _RespuestaRechazada as e:
            raise LLMError(str(e)) from e
    objeto = _parsear_objeto(mensaje.get("content"))
    if objeto is None:
        raise LLMError("El modelo no devolvió un objeto JSON válido, ni al segundo intento.")
    return objeto


# --- Herramientas -------------------------------------------------------------------------------
_TIPOS_JSON: dict[type, str] = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    list: "array",
    dict: "object",
}


def _tipo_json(nombre_herramienta: str, parametro: str, anotacion: Any) -> dict[str, Any]:
    """JSON Schema de un tipo básico. `X | None` se describe como `X` (el parámetro es opcional)."""
    if isinstance(anotacion, types.UnionType) or typing.get_origin(anotacion) is typing.Union:
        no_nulos = [a for a in typing.get_args(anotacion) if a is not type(None)]
        if len(no_nulos) == 1:
            return _tipo_json(nombre_herramienta, parametro, no_nulos[0])
    base = typing.get_origin(anotacion) or anotacion
    if base in _TIPOS_JSON:
        return {"type": _TIPOS_JSON[base]}
    raise TypeError(
        f"La herramienta '{nombre_herramienta}' tiene el parámetro '{parametro}' con un tipo que "
        f"no se puede exponer al modelo ({anotacion!r}). Amárralo con functools.partial."
    )


def _funcion_base(funcion: Callable[..., Any]) -> Callable[..., Any]:
    while isinstance(funcion, partial):
        funcion = funcion.func
    return funcion


def _parametros_expuestos(funcion: Callable[..., Any]) -> list[inspect.Parameter]:
    """Parámetros que el modelo debe llenar: los que `partial` no amarró ya."""
    amarrados: set[str] = set()
    actual: Any = funcion
    while isinstance(actual, partial):
        amarrados.update(actual.keywords)
        actual = actual.func
    return [
        p
        for p in inspect.signature(funcion).parameters.values()
        if p.name not in amarrados and p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)
    ]


def definicion_herramienta(nombre: str, funcion: Callable[..., Any]) -> dict[str, Any]:
    """Definición `tools` (formato OpenAI) generada a partir de la firma de `funcion`.

    La descripción es el docstring. Los parámetros sin valor por defecto son obligatorios.
    """
    base = _funcion_base(funcion)
    try:
        anotaciones = typing.get_type_hints(base)
    except Exception:  # anotaciones que no se resuelven: se avisa abajo
        anotaciones = {}
    propiedades: dict[str, Any] = {}
    obligatorios: list[str] = []
    for p in _parametros_expuestos(funcion):
        if p.name not in anotaciones:
            raise TypeError(
                f"La herramienta '{nombre}' necesita tipo en el parámetro '{p.name}' "
                "para describirlo al modelo."
            )
        propiedades[p.name] = _tipo_json(nombre, p.name, anotaciones[p.name])
        if p.default is p.empty:
            obligatorios.append(p.name)
    funcion_json: dict[str, Any] = {
        "name": nombre,
        "parameters": {"type": "object", "properties": propiedades, "required": obligatorios},
    }
    descripcion = inspect.getdoc(base)
    if descripcion:
        funcion_json["description"] = descripcion
    return {"type": "function", "function": funcion_json}


async def _ejecutar(
    herramientas: dict[str, Callable[..., Any]], nombre: str, argumentos_json: Any
) -> Any:
    """Corre una herramienta. Errores del modelo (nombre o argumentos) vuelven como `error`."""
    funcion = herramientas.get(nombre)
    if funcion is None:
        return {"error": f"No existe la herramienta '{nombre}'."}
    try:
        argumentos = json.loads(argumentos_json) if argumentos_json else {}
    except (TypeError, ValueError):
        return {"error": "Los argumentos no son JSON válido."}
    if not isinstance(argumentos, dict):
        return {"error": "Los argumentos deben ser un objeto JSON."}
    # Sólo los parámetros expuestos: el modelo no puede pisar lo amarrado (sesión, negocio_id).
    permitidos = {p.name for p in _parametros_expuestos(funcion)}
    sobrantes = sorted(set(argumentos) - permitidos)
    if sobrantes:
        return {"error": f"Parámetros no permitidos: {', '.join(sobrantes)}."}
    try:
        inspect.signature(funcion).bind(**argumentos)
    except TypeError as e:
        return {"error": f"Argumentos inválidos: {e}"}
    try:
        resultado = funcion(**argumentos)
        if inspect.isawaitable(resultado):
            resultado = await resultado
    except ValueError as e:  # p. ej. nombre vacío: el modelo puede reintentar o preguntar
        return {"error": f"La herramienta no pudo con esos argumentos: {type(e).__name__}."}
    return resultado


def _sin_nulos(mensaje: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in mensaje.items() if v is not None}


async def responder_con_herramientas(
    sistema: str,
    usuario: str,
    herramientas: dict[str, Callable[..., Any]],
    max_vueltas: int = 4,
) -> str:
    """Bucle de uso de herramientas; devuelve el texto final para el usuario.

    `herramientas` mapea nombre → función YA AMARRADA a la sesión y al negocio, p. ej.
    `partial(consultas.saldo_cliente, s, negocio_id=7)` o
    `partial(consultas.saldo_cliente, s=s, negocio_id=7)`. Al modelo sólo se le exponen los
    parámetros restantes, que deben tener tipos básicos (str, int, float, bool, list, dict o
    `X | None`). Las funciones pueden ser síncronas o async; su resultado va al modelo como JSON.

    Cada vuelta es una llamada al modelo. Si tras `max_vueltas` sigue pidiendo herramientas, lanza
    `LLMError`.
    """
    definiciones = [definicion_herramienta(n, f) for n, f in herramientas.items()]
    mensajes: list[dict[str, Any]] = [
        {"role": "system", "content": sistema},
        {"role": "user", "content": usuario},
    ]
    modelo = _modelo()
    async with _cliente() as cliente:
        for _ in range(max_vueltas):
            cuerpo: dict[str, Any] = {"model": modelo, "temperature": 0, "messages": mensajes}
            if definiciones:
                cuerpo["tools"] = definiciones
            mensaje = await _completar(cliente, cuerpo)
            llamadas = mensaje.get("tool_calls") or []
            if not llamadas:
                texto = mensaje.get("content")
                if not isinstance(texto, str) or not texto.strip():
                    raise LLMError("El modelo no devolvió texto en su respuesta final.")
                return texto.strip()

            # Se devuelve el mensaje tal cual (Gemini necesita sus firmas de pensamiento).
            mensajes.append(_sin_nulos({**mensaje, "role": "assistant"}))
            for i, llamada in enumerate(llamadas):
                funcion = llamada.get("function") or {}
                resultado = await _ejecutar(
                    herramientas, str(funcion.get("name", "")), funcion.get("arguments")
                )
                mensajes.append(
                    {
                        "role": "tool",
                        "tool_call_id": llamada.get("id") or f"llamada_{i}",
                        "content": json.dumps(resultado, ensure_ascii=False, default=str),
                    }
                )
    raise LLMError(
        f"El modelo siguió pidiendo herramientas tras {max_vueltas} vueltas sin dar respuesta."
    )
