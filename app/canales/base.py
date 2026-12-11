"""Interfaz única de canal. El resto del código no sabe si es WhatsApp o Telegram."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from app.contratos import Boton


class Canal(Protocol):
    nombre: str

    async def enviar_texto(self, telefono: str, texto: str) -> None: ...

    async def enviar_botones(self, telefono: str, texto: str, botones: list[Boton]) -> None:
        """Máximo 3 botones (límite de WhatsApp)."""
        ...

    async def descargar_audio(self, audio_id: str, destino: Path) -> Path:
        """Descarga la nota de voz y devuelve la ruta local del archivo."""
        ...
