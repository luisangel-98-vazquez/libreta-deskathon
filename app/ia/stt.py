"""Transcripción de voz (IA-02).

Principal: Whisper Large v3 Turbo en Groq (API compatible con OpenAI, language="es").
Respaldo: faster-whisper local, activado con STT_LOCAL=1.
Pasa un `prompt` con vocabulario del negocio (nombres de clientes y productos frecuentes)
para que Whisper acierte en "Coca de 600", "Don Pepe", etc.
"""

from __future__ import annotations

from pathlib import Path


async def transcribir(ruta_audio: Path, vocabulario: list[str] | None = None) -> str:
    raise NotImplementedError("IA-02")
