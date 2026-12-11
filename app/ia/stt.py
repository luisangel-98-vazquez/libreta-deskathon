"""Transcripción de voz (IA-02).

Principal: Whisper Large v3 Turbo en Groq (API compatible con OpenAI, language="es").
Respaldo: faster-whisper local, activado con STT_LOCAL=1.
Pasa un `prompt` con vocabulario del negocio (nombres de clientes y productos frecuentes)
para que Whisper acierte en "Coca de 600", "Don Pepe", etc.

Nunca devuelve texto vacío: si algo falla (red, 4xx/5xx, límite de uso, audio sin voz)
lanza `TranscripcionError`. Los mensajes de error son para registros, no para el usuario,
y jamás incluyen la llave.
"""

from __future__ import annotations

import asyncio
import functools
import mimetypes
from pathlib import Path
from typing import Any

import httpx

from app.config import config

URL_GROQ = "https://api.groq.com/openai/v1/audio/transcriptions"
MODELO_GROQ = "whisper-large-v3-turbo"
IDIOMA = "es"
# Whisper sólo toma en cuenta ~224 tokens de prompt; 400 caracteres queda holgado en español.
MAX_CARACTERES_PROMPT = 400
TIEMPO_ESPERA_S = 60.0
# Modelo de faster-whisper para el respaldo local: "small" corre bien en CPU con int8.
MODELO_LOCAL = "small"


class TranscripcionError(RuntimeError):
    """No se pudo transcribir el audio.

    `reintentable` es True cuando vale la pena volver a intentar más tarde
    (red caída, límite de uso 429, error 5xx del proveedor).
    """

    def __init__(self, mensaje: str, *, reintentable: bool = False) -> None:
        super().__init__(mensaje)
        self.reintentable = reintentable


async def transcribir(ruta_audio: Path, vocabulario: list[str] | None = None) -> str:
    """Transcribe una nota de voz en español y devuelve el texto limpio (nunca vacío)."""
    prompt = armar_prompt(vocabulario)
    if config.stt_local:
        texto = await _transcribir_local(ruta_audio, prompt)
    else:
        texto = await _transcribir_groq(ruta_audio, prompt)
    texto = texto.strip()
    if not texto:
        raise TranscripcionError("La transcripción salió vacía (¿audio sin voz o muy corto?).")
    return texto


def armar_prompt(vocabulario: list[str] | None) -> str:
    """Une el vocabulario sin repetidos ni vacíos, cortando en términos completos."""
    vistos: set[str] = set()
    partes: list[str] = []
    largo = 0
    for termino in vocabulario or []:
        termino = " ".join(termino.split())
        clave = termino.casefold()
        if not termino or clave in vistos:
            continue
        extra = len(termino) + (2 if partes else 0)  # ", " entre términos
        if largo + extra > MAX_CARACTERES_PROMPT:
            break
        vistos.add(clave)
        partes.append(termino)
        largo += extra
    return ", ".join(partes)


# --- Groq ------------------------------------------------------------------------------------


def _cliente() -> httpx.AsyncClient:
    """Cliente HTTP; las pruebas lo reemplazan con uno sobre `httpx.MockTransport`."""
    return httpx.AsyncClient(timeout=TIEMPO_ESPERA_S)


async def _leer_audio(ruta_audio: Path) -> bytes:
    try:
        return await asyncio.to_thread(ruta_audio.read_bytes)
    except OSError as exc:
        raise TranscripcionError(f"No pude leer el audio {ruta_audio.name}: {exc}") from exc


async def _transcribir_groq(ruta_audio: Path, prompt: str) -> str:
    if not config.groq_api_key:
        raise TranscripcionError(
            "Falta GROQ_API_KEY para transcribir. Agrégala al .env o usa STT_LOCAL=1."
        )
    audio = await _leer_audio(ruta_audio)
    tipo = mimetypes.guess_type(ruta_audio.name)[0] or "application/octet-stream"
    datos: dict[str, str] = {
        "model": MODELO_GROQ,
        "language": IDIOMA,
        "response_format": "json",
        "temperature": "0",
    }
    if prompt:
        datos["prompt"] = prompt

    try:
        async with _cliente() as cliente:
            respuesta = await cliente.post(
                URL_GROQ,
                headers={"Authorization": f"Bearer {config.groq_api_key}"},
                data=datos,
                files={"file": (ruta_audio.name, audio, tipo)},
            )
    except httpx.TimeoutException as exc:
        raise TranscripcionError("Groq tardó demasiado en transcribir.", reintentable=True) from exc
    except httpx.RequestError as exc:
        raise TranscripcionError(
            f"Sin conexión con Groq para transcribir ({type(exc).__name__}).", reintentable=True
        ) from exc

    _revisar_estado(respuesta)
    try:
        cuerpo: Any = respuesta.json()
    except ValueError as exc:
        raise TranscripcionError("Groq devolvió una respuesta que no es JSON.") from exc
    texto = cuerpo.get("text") if isinstance(cuerpo, dict) else None
    if not isinstance(texto, str):
        raise TranscripcionError("Groq devolvió una respuesta sin el campo 'text'.")
    return texto


def _revisar_estado(respuesta: httpx.Response) -> None:
    codigo = respuesta.status_code
    if codigo < 400:
        return
    detalle = _detalle_error(respuesta)
    if codigo == 429:
        raise TranscripcionError(
            f"Groq: se alcanzó el límite de uso (429). {detalle}", reintentable=True
        )
    if codigo in (401, 403):
        raise TranscripcionError(f"Groq rechazó la llave GROQ_API_KEY ({codigo}). {detalle}")
    if codigo >= 500:
        raise TranscripcionError(
            f"Groq tuvo un error interno ({codigo}). {detalle}", reintentable=True
        )
    raise TranscripcionError(f"Groq rechazó la transcripción ({codigo}). {detalle}")


def _detalle_error(respuesta: httpx.Response) -> str:
    """Mensaje corto del proveedor, si lo hay (formato OpenAI: {"error": {"message": ...}})."""
    try:
        cuerpo = respuesta.json()
        mensaje = cuerpo["error"]["message"]
    except (ValueError, KeyError, TypeError):
        mensaje = respuesta.text
    return " ".join(str(mensaje).split())[:200]


# --- Respaldo local --------------------------------------------------------------------------


@functools.lru_cache(maxsize=1)
def _modelo_local(nombre: str) -> Any:
    """Carga el modelo una sola vez (tarda varios segundos)."""
    from faster_whisper import WhisperModel

    return WhisperModel(nombre, device="cpu", compute_type="int8")


def _transcribir_local_bloqueante(ruta_audio: Path, prompt: str) -> str:
    modelo = _modelo_local(MODELO_LOCAL)
    segmentos, _info = modelo.transcribe(
        str(ruta_audio),
        language=IDIOMA,
        initial_prompt=prompt or None,
        vad_filter=True,
    )
    # `segmentos` es un generador: la transcripción ocurre al recorrerlo.
    return " ".join(segmento.text.strip() for segmento in segmentos)


async def _transcribir_local(ruta_audio: Path, prompt: str) -> str:
    try:
        import faster_whisper  # noqa: F401
    except ImportError as exc:
        raise TranscripcionError(
            'STT_LOCAL=1 pero faster-whisper no está instalado: pip install -e ".[local]"'
        ) from exc
    if not ruta_audio.is_file():
        raise TranscripcionError(f"No encontré el audio {ruta_audio.name}.")
    try:
        return await asyncio.to_thread(_transcribir_local_bloqueante, ruta_audio, prompt)
    except Exception as exc:  # faster-whisper/ctranslate2 lanzan errores variados
        raise TranscripcionError(
            f"Falló la transcripción local ({type(exc).__name__}: {exc})."
        ) from exc
