"""Canal de Telegram por long polling (INF-05): respaldo de WhatsApp y canal de desarrollo.

No necesita túnel HTTPS: este proceso le pregunta a Telegram si hay mensajes nuevos.

Uso (desde la raíz del repo, con TELEGRAM_BOT_TOKEN en .env):
    python scripts/telegram_polling.py
Ctrl+C para detenerlo.

Por cada update: lo convierte en MensajeEntrante, registra `mensaje_recibido` (igual que el
webhook de WhatsApp en app/main.py), contesta el callback si fue un botón y se lo pasa al
orquestador. Si el bot tiene un webhook configurado, Telegram rechaza getUpdates (409).
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

# Permite correrlo como `python scripts/telegram_polling.py` sin instalar el paquete.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlmodel import Session  # noqa: E402

from app import eventos, orquestador  # noqa: E402
from app.canales.telegram import Telegram, TelegramError, parsear_update  # noqa: E402
from app.contratos import MensajeEntrante, TipoEvento  # noqa: E402
from app.db import crear_tablas, engine  # noqa: E402

log = logging.getLogger("libreta.telegram")
ESPERA_TRAS_ERROR = 5  # segundos


async def procesar_seguro(mensaje: MensajeEntrante) -> None:
    """Igual que app.main._procesar_seguro: un mensaje con error no tumba el bucle."""
    try:
        await orquestador.procesar(mensaje)
    except NotImplementedError as e:
        log.warning("Paso pendiente de implementar: %s", e)
    except Exception as e:
        log.exception("Error procesando mensaje")
        with Session(engine) as s:
            datos = {"paso": "orquestador", "detalle": type(e).__name__}
            eventos.registrar(s, TipoEvento.error, datos)


async def atender(update: dict, canal: Telegram) -> MensajeEntrante | None:
    """Atiende un update: evento, respuesta al callback y orquestador."""
    mensaje = parsear_update(update)
    consulta = update.get("callback_query")
    if consulta and consulta.get("id"):
        try:
            await canal.responder_callback(consulta["id"])
        except TelegramError as e:
            log.warning("No pude contestar el botón: %s", e)
    if mensaje is None:
        return None

    with Session(engine) as s:
        eventos.registrar(
            s,
            TipoEvento.mensaje_recibido,
            {"canal": mensaje.canal, "tipo": mensaje.tipo, "texto": mensaje.texto},
        )
    print(f"Mensaje de {mensaje.nombre_perfil or mensaje.telefono}: {mensaje.tipo}")
    await procesar_seguro(mensaje)
    return mensaje


async def escuchar(canal: Telegram, timeout: int = 30) -> None:
    """Bucle de getUpdates. `offset` = último update_id + 1 para no repetir mensajes."""
    offset: int | None = None
    while True:
        try:
            updates = await canal.obtener_updates(offset=offset, timeout=timeout)
        except TelegramError as e:
            print(f"Error con Telegram: {e}. Reintento en {ESPERA_TRAS_ERROR} s.")
            await asyncio.sleep(ESPERA_TRAS_ERROR)
            continue
        for update in updates:
            offset = int(update["update_id"]) + 1  # antes de atender: un update malo no se repite
            try:
                await atender(update, canal)
            except Exception:
                log.exception("No pude atender el update %s", update.get("update_id"))


async def principal() -> None:
    crear_tablas()
    canal = Telegram()
    yo = await canal.yo()
    print(f"Escuchando a @{yo.get('username', '?')} en Telegram. Ctrl+C para salir.")
    await escuchar(canal)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    # httpx registra cada petición con su URL, y la URL de Telegram lleva el token.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        asyncio.run(principal())
    except KeyboardInterrupt:
        print("\nListo, dejé de escuchar Telegram.")
    except TelegramError as e:
        print(f"No pude arrancar: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
