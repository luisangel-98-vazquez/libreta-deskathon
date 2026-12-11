"""Adaptador de Telegram con polling: respaldo y canal de desarrollo (INF-05).

Produce los mismos MensajeEntrante que WhatsApp, con canal="telegram" y el chat_id como
`telefono`. Los botones se mandan como inline keyboard con el mismo `id` en callback_data.

Bot API: https://core.telegram.org/bots/api  (POST https://api.telegram.org/bot<token>/<método>).
El token va dentro de la URL: nunca se pone en mensajes de error ni en logs. httpx registra cada
petición con su URL en nivel INFO; quien use este canal debe dejar el logger "httpx" en WARNING
(scripts/telegram_polling.py ya lo hace).
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from app import config as _configuracion
from app.contratos import Boton, MensajeEntrante, TipoMensaje

API_BASE = "https://api.telegram.org"
MAX_BOTONES = 3  # el mismo límite que WhatsApp, para que el resto del código no cambie
MAX_CALLBACK_DATA = 64  # bytes; límite de Telegram para callback_data
TIMEOUT_SEGUNDOS = 15.0


class TelegramError(RuntimeError):
    """Falla al hablar con Telegram. El mensaje nunca incluye el token."""


# --- Entrada --------------------------------------------------------------------------------
def _nombre(usuario: dict | None) -> str | None:
    if not usuario:
        return None
    partes = [usuario.get("first_name"), usuario.get("last_name")]
    nombre = " ".join(p.strip() for p in partes if p and p.strip())
    return nombre or None


def _fecha(segundos: Any) -> datetime:
    return datetime.fromtimestamp(int(segundos or 0), tz=UTC)


def _titulo_del_boton(mensaje: dict, data: str) -> str | None:
    """Telegram no manda el texto del botón tocado; lo busco en el teclado del mensaje."""
    teclado = mensaje.get("reply_markup", {}).get("inline_keyboard", [])
    for fila in teclado:
        for boton in fila:
            if boton.get("callback_data") == data:
                return boton.get("text")
    return None


def parsear_update(update: dict) -> MensajeEntrante | None:
    """Convierte un Update de Telegram en el contrato. Devuelve None si no es para la libreta."""
    if "callback_query" in update:
        consulta = update["callback_query"]
        mensaje = consulta.get("message") or {}
        chat_id = mensaje.get("chat", {}).get("id")
        data = consulta.get("data")
        if chat_id is None or not data:
            return None
        return MensajeEntrante(
            canal="telegram",
            telefono=str(chat_id),
            tipo=TipoMensaje.boton,
            boton_id=data,
            texto=_titulo_del_boton(mensaje, data),
            nombre_perfil=_nombre(consulta.get("from")),
            # El callback no trae fecha propia: la del mensaje es de cuando se mandaron botones.
            recibido_en=datetime.now(UTC),
        )

    mensaje = update.get("message")
    if not mensaje or mensaje.get("chat", {}).get("id") is None:
        return None
    base = {
        "canal": "telegram",
        "telefono": str(mensaje["chat"]["id"]),
        "nombre_perfil": _nombre(mensaje.get("from") or mensaje.get("chat")),
        "recibido_en": _fecha(mensaje.get("date")),
    }
    if isinstance(mensaje.get("text"), str):
        return MensajeEntrante(**base, tipo=TipoMensaje.texto, texto=mensaje["text"])
    medio = mensaje.get("voice") or mensaje.get("audio")
    if medio and medio.get("file_id"):
        return MensajeEntrante(**base, tipo=TipoMensaje.audio, audio_id=medio["file_id"])
    return None


# --- Salida ---------------------------------------------------------------------------------
class Telegram:
    """Cumple app.canales.base.Canal. `transport` se inyecta en pruebas (httpx.MockTransport)."""

    nombre = "telegram"

    def __init__(
        self,
        token: str | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        api_base: str = API_BASE,
    ) -> None:
        self._token = token
        self._transport = transport
        self._api_base = api_base.rstrip("/")

    # Interfaz Canal ---------------------------------------------------------------------------
    async def enviar_texto(self, telefono: str, texto: str) -> None:
        await self.llamar("sendMessage", {"chat_id": telefono, "text": texto})

    async def enviar_botones(self, telefono: str, texto: str, botones: list[Boton]) -> None:
        if not botones or len(botones) > MAX_BOTONES:
            raise ValueError(
                f"Se pueden mandar de 1 a {MAX_BOTONES} botones; llegaron {len(botones)}."
            )
        for boton in botones:
            if len(boton.id.encode("utf-8")) > MAX_CALLBACK_DATA:
                raise ValueError(
                    f"El id del botón '{boton.titulo}' pasa de {MAX_CALLBACK_DATA} bytes, "
                    "el máximo de Telegram para callback_data."
                )
        teclado = [[{"text": b.titulo, "callback_data": b.id}] for b in botones]
        await self.llamar(
            "sendMessage",
            {"chat_id": telefono, "text": texto, "reply_markup": {"inline_keyboard": teclado}},
        )

    async def descargar_audio(self, audio_id: str, destino: Path) -> Path:
        archivo = await self.llamar("getFile", {"file_id": audio_id})
        ruta_remota = archivo.get("file_path") if isinstance(archivo, dict) else None
        if not ruta_remota:
            raise TelegramError("Telegram no devolvió la ruta del audio (getFile sin file_path).")
        url = f"{self._api_base}/file/bot{self._token_o_error()}/{ruta_remota}"
        async with self._cliente() as cliente:
            try:
                respuesta = await cliente.get(url)
            except httpx.HTTPError as e:
                raise TelegramError(f"No pude descargar el audio: {type(e).__name__}.") from None
        if respuesta.status_code != 200:
            raise TelegramError(f"No pude descargar el audio: HTTP {respuesta.status_code}.")
        destino = Path(destino)
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(respuesta.content)
        return destino

    # Extras para el polling -------------------------------------------------------------------
    async def responder_callback(self, callback_query_id: str, texto: str | None = None) -> None:
        """Contesta un callback_query para que Telegram quite el "cargando" del botón."""
        datos: dict[str, Any] = {"callback_query_id": callback_query_id}
        if texto:
            datos["text"] = texto
        await self.llamar("answerCallbackQuery", datos)

    async def obtener_updates(self, offset: int | None = None, timeout: int = 30) -> list[dict]:
        """getUpdates con long polling: espera hasta `timeout` segundos a que llegue algo."""
        datos: dict[str, Any] = {
            "timeout": timeout,
            "allowed_updates": ["message", "callback_query"],
        }
        if offset is not None:
            datos["offset"] = offset
        resultado = await self.llamar("getUpdates", datos, espera=timeout + 10)
        return resultado if isinstance(resultado, list) else []

    async def yo(self) -> dict:
        """getMe: sirve para confirmar que el token funciona."""
        return await self.llamar("getMe", {})

    # Transporte -------------------------------------------------------------------------------
    async def llamar(self, metodo: str, datos: dict, espera: float = TIMEOUT_SEGUNDOS) -> Any:
        """POST a un método del Bot API. Devuelve `result` o lanza TelegramError (sin token)."""
        url = f"{self._api_base}/bot{self._token_o_error()}/{metodo}"
        async with self._cliente(espera) as cliente:
            try:
                respuesta = await cliente.post(url, json=datos)
            except httpx.HTTPError as e:
                # str(e) puede traer la URL (y con ella el token): sólo uso el tipo de error.
                raise TelegramError(
                    f"No pude hablar con Telegram ({metodo}): {type(e).__name__}."
                ) from None
        try:
            cuerpo = respuesta.json()
        except ValueError:
            cuerpo = None
        if not isinstance(cuerpo, dict) or not cuerpo.get("ok"):
            descripcion = cuerpo.get("description") if isinstance(cuerpo, dict) else None
            detalle = self._sin_token(descripcion or "respuesta inesperada")
            raise TelegramError(
                f"Telegram rechazó {metodo} (HTTP {respuesta.status_code}): {detalle}"
            )
        return cuerpo.get("result")

    def _cliente(self, espera: float = TIMEOUT_SEGUNDOS) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=self._transport, timeout=espera)

    def _token_o_error(self) -> str:
        token = self._token or _configuracion.config.telegram_bot_token
        if not token:
            raise TelegramError(
                "Falta TELEGRAM_BOT_TOKEN. Pídeselo a @BotFather y ponlo en tu archivo .env."
            )
        return token

    def _sin_token(self, texto: str) -> str:
        token = self._token or _configuracion.config.telegram_bot_token
        return texto.replace(token, "***") if token else texto
