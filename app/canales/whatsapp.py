"""Adaptador de WhatsApp Cloud API (número de prueba de Meta).

- `parsear_webhook`: JSON de Meta -> `MensajeEntrante`.
- `firma_valida`: verifica `X-Hub-Signature-256` (HMAC-SHA256 del cuerpo crudo con el App Secret).
- `WhatsApp`: envía texto y botones y descarga notas de voz (INF-04).

La versión de la Graph API no tiene valor por defecto: se confirma en el panel de Meta y se pone
en WHATSAPP_API_VERSION (p. ej. `vNN.N`).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from app.config import config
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


# --- Firma del webhook ----------------------------------------------------------------------
_PREFIJO_FIRMA = "sha256="


def firma_valida(cuerpo: bytes, cabecera: str | None, secreto: str) -> bool:
    """¿`cabecera` (`X-Hub-Signature-256`) es la firma de `cuerpo` con el App Secret?

    Meta manda `sha256=<hex>`, el HMAC-SHA256 del cuerpo crudo. Sin secreto o sin cabecera: False.
    """
    if not secreto or not cabecera or not cabecera.startswith(_PREFIJO_FIRMA):
        return False
    recibida = cabecera[len(_PREFIJO_FIRMA) :].strip().lower().encode()
    esperada = hmac.new(secreto.encode(), cuerpo, hashlib.sha256).hexdigest().encode()
    return hmac.compare_digest(esperada, recibida)


# --- Envío y descarga -----------------------------------------------------------------------
GRAPH_URL = "https://graph.facebook.com"
MAX_BOTONES = 3  # límite de WhatsApp para botones de respuesta
MAX_CUERPO_BOTONES = 1024  # caracteres del cuerpo de un mensaje con botones
_VERSION_VALIDA = re.compile(r"^v\d+(\.\d+)?$")
_EXTENSIONES = {
    "audio/ogg": ".ogg",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
    "audio/aac": ".aac",
    "audio/amr": ".amr",
}

log = logging.getLogger("libreta.whatsapp")


class WhatsAppError(Exception):
    """Falla al hablar con WhatsApp. Nunca incluye el token."""

    def __init__(
        self, mensaje: str, *, status: int | None = None, codigo_meta: int | None = None
    ) -> None:
        super().__init__(mensaje)
        self.status = status
        self.codigo_meta = codigo_meta


class WhatsAppConfigError(WhatsAppError):
    """Falta configuración en .env (token, phone number id o versión de la API)."""


def _ajustes() -> tuple[str, str, str]:
    """(versión, token, phone_number_id) desde `config`, o error claro si falta algo."""
    faltan = [
        variable
        for variable, valor in (
            ("WHATSAPP_API_VERSION", config.whatsapp_api_version),
            ("WHATSAPP_TOKEN", config.whatsapp_token),
            ("WHATSAPP_PHONE_NUMBER_ID", config.whatsapp_phone_number_id),
        )
        if not valor
    ]
    if faltan:
        raise WhatsAppConfigError(
            f"Falta configurar {', '.join(faltan)} en .env (panel de Meta > WhatsApp > "
            "Configuración de la API)."
        )
    version = config.whatsapp_api_version.strip("/")
    if not _VERSION_VALIDA.match(version):
        raise WhatsAppConfigError(
            f"WHATSAPP_API_VERSION={version!r} no parece una versión de la Graph API; "
            "debe verse como vNN.N (cópiala del panel de Meta)."
        )
    return version, config.whatsapp_token, config.whatsapp_phone_number_id


def _error_de_respuesta(respuesta: httpx.Response, accion: str) -> WhatsAppError:
    """Arma la excepción con el código HTTP y el error que manda Meta (`error.message`, `code`)."""
    detalle = ""
    codigo: int | None = None
    try:
        error = respuesta.json().get("error", {})
    except ValueError:
        error = {}
    if isinstance(error, dict):
        codigo = error.get("code") if isinstance(error.get("code"), int) else None
        partes = [str(error.get("message", "")).strip()]
        datos = error.get("error_data")
        if isinstance(datos, dict) and datos.get("details"):
            partes.append(str(datos["details"]).strip())
        detalle = " ".join(p for p in partes if p)
    texto = f"WhatsApp respondió {respuesta.status_code} al {accion}"
    if codigo is not None:
        texto += f" (código {codigo})"
    if detalle:
        texto += f": {detalle}"
    return WhatsAppError(texto, status=respuesta.status_code, codigo_meta=codigo)


def _extension(mime: str) -> str:
    return _EXTENSIONES.get(mime.split(";")[0].strip().lower(), "")


class WhatsApp:
    """Canal de WhatsApp Cloud API. Cumple `app.canales.base.Canal`.

    `transporte` sólo se usa en pruebas (`httpx.MockTransport`); en producción va a la red.
    La configuración se lee en cada llamada, así que un error de .env aparece al enviar.
    """

    nombre = "whatsapp"

    def __init__(
        self, transporte: httpx.AsyncBaseTransport | None = None, timeout: float = 20.0
    ) -> None:
        self._transporte = transporte
        self._timeout = timeout

    def _cliente(self, token: str) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=self._transporte,
            timeout=self._timeout,
            headers={"Authorization": f"Bearer {token}"},
            follow_redirects=True,
        )

    async def _pedir(
        self, cliente: httpx.AsyncClient, metodo: str, url: str, accion: str, **kwargs: Any
    ) -> httpx.Response:
        try:
            respuesta = await cliente.request(metodo, url, **kwargs)
        except httpx.HTTPError as e:
            raise WhatsAppError(
                f"No pude conectar con WhatsApp al {accion}: {type(e).__name__}"
            ) from e
        if respuesta.is_error:
            raise _error_de_respuesta(respuesta, accion)
        return respuesta

    async def _enviar(self, cuerpo: dict[str, Any], accion: str) -> None:
        version, token, phone_id = _ajustes()
        url = f"{GRAPH_URL}/{version}/{phone_id}/messages"
        async with self._cliente(token) as cliente:
            respuesta = await self._pedir(cliente, "POST", url, accion, json=cuerpo)
        log.debug("WhatsApp aceptó el mensaje (%s)", respuesta.status_code)

    async def enviar_texto(self, telefono: str, texto: str) -> None:
        await self._enviar(
            {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": telefono,
                "type": "text",
                "text": {"preview_url": False, "body": texto},
            },
            "enviar texto",
        )

    async def enviar_botones(self, telefono: str, texto: str, botones: list[Boton]) -> None:
        if not 1 <= len(botones) <= MAX_BOTONES:
            raise ValueError(
                f"WhatsApp acepta de 1 a {MAX_BOTONES} botones; llegaron {len(botones)}."
            )
        if len({b.id for b in botones}) != len(botones):
            raise ValueError("Los botones de un mensaje deben tener id distintos.")
        if len(texto) > MAX_CUERPO_BOTONES:
            raise ValueError(
                f"El texto de un mensaje con botones admite {MAX_CUERPO_BOTONES} caracteres; "
                f"llegaron {len(texto)}."
            )
        await self._enviar(
            {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": telefono,
                "type": "interactive",
                "interactive": {
                    "type": "button",
                    "body": {"text": texto},
                    "action": {
                        "buttons": [
                            {"type": "reply", "reply": {"id": b.id, "title": b.titulo}}
                            for b in botones
                        ]
                    },
                },
            },
            "enviar botones",
        )

    async def descargar_audio(self, audio_id: str, destino: Path) -> Path:
        """Pide la URL del medio y la descarga con el mismo token (la URL caduca en 5 minutos).

        Si `destino` no trae extensión, se le pone la del tipo de audio (`.ogg` en notas de voz).
        """
        version, token, _ = _ajustes()
        async with self._cliente(token) as cliente:
            meta = await self._pedir(
                cliente, "GET", f"{GRAPH_URL}/{version}/{audio_id}", "pedir el audio"
            )
            datos = meta.json()
            url = datos.get("url")
            if not url:
                raise WhatsAppError("WhatsApp no devolvió la URL del audio.")
            archivo = await self._pedir(cliente, "GET", url, "descargar el audio")
        if not destino.suffix:
            destino = destino.with_suffix(_extension(datos.get("mime_type", "")))
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(archivo.content)
        return destino
