"""Adaptador de WhatsApp Cloud API (número de prueba de Meta).

Hecho en el esqueleto: `parsear_webhook` (probado en tests/test_whatsapp.py).
Pendiente (INF-04 en docs/backlog.md): enviar texto, enviar botones y descargar audio.
Confirmen la versión de la Graph API en el panel de Meta y pónganla en WHATSAPP_API_VERSION.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from app.contratos import Boton, MensajeEntrante, TipoMensaje


def parsear_webhook(payload: dict) -> list[MensajeEntrante]:
    """Convierte el JSON que manda Meta en mensajes del contrato. Ignora estados y otros avisos."""
    mensajes: list[MensajeEntrante] = []
    for entrada in payload.get("entry", []):
        for cambio in entrada.get("changes", []):
            valor = cambio.get("value", {})
            nombres = {
                c.get("wa_id"): c.get("profile", {}).get("name") for c in valor.get("contacts", [])
            }
            for m in valor.get("messages", []):
                telefono = m.get("from", "")
                base = {
                    "canal": "whatsapp",
                    "telefono": telefono,
                    "nombre_perfil": nombres.get(telefono),
                    "recibido_en": datetime.fromtimestamp(int(m.get("timestamp", "0")), tz=UTC),
                }
                tipo = m.get("type")
                if tipo == "text":
                    mensajes.append(
                        MensajeEntrante(**base, tipo=TipoMensaje.texto, texto=m["text"]["body"])
                    )
                elif tipo == "audio":
                    mensajes.append(
                        MensajeEntrante(**base, tipo=TipoMensaje.audio, audio_id=m["audio"]["id"])
                    )
                elif tipo == "interactive" and "button_reply" in m.get("interactive", {}):
                    respuesta = m["interactive"]["button_reply"]
                    mensajes.append(
                        MensajeEntrante(
                            **base,
                            tipo=TipoMensaje.boton,
                            boton_id=respuesta["id"],
                            texto=respuesta.get("title"),
                        )
                    )
    return mensajes


class WhatsApp:
    nombre = "whatsapp"

    async def enviar_texto(self, telefono: str, texto: str) -> None:
        raise NotImplementedError("INF-04")

    async def enviar_botones(self, telefono: str, texto: str, botones: list[Boton]) -> None:
        raise NotImplementedError("INF-04")

    async def descargar_audio(self, audio_id: str, destino: Path) -> Path:
        raise NotImplementedError("INF-04")
