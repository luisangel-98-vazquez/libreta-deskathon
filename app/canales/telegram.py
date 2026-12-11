"""Adaptador de Telegram con polling: respaldo y canal de desarrollo (INF-05).

Debe producir los mismos MensajeEntrante que WhatsApp, con canal="telegram" y el chat_id
como `telefono`. Los botones se mandan como inline keyboard con el mismo `id` en callback_data.
"""

from __future__ import annotations

from pathlib import Path

from app.contratos import Boton


class Telegram:
    nombre = "telegram"

    async def enviar_texto(self, telefono: str, texto: str) -> None:
        raise NotImplementedError("INF-05")

    async def enviar_botones(self, telefono: str, texto: str, botones: list[Boton]) -> None:
        raise NotImplementedError("INF-05")

    async def descargar_audio(self, audio_id: str, destino: Path) -> Path:
        raise NotImplementedError("INF-05")
