"""Servidor: webhooks de canales + API del panel.

Arranque: uvicorn app.main:app --reload
"""

from __future__ import annotations

import functools
import json
import logging
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from sqlmodel import Session

from app import eventos, orquestador
from app.canales.whatsapp import firma_valida, parsear_webhook
from app.config import config
from app.contratos import EventoPublico, MensajeEntrante, TipoEvento
from app.db import crear_tablas, engine, sesion

log = logging.getLogger("libreta")
SesionDB = Annotated[Session, Depends(sesion)]


@asynccontextmanager
async def ciclo_de_vida(_: FastAPI):
    crear_tablas()
    yield


app = FastAPI(title="Libreta por voz", lifespan=ciclo_de_vida)

if config.panel_origin:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[config.panel_origin],
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )


@app.get("/salud")
def salud() -> dict:
    return {"ok": True}


# --- WhatsApp -------------------------------------------------------------------------------
@app.get("/webhook/whatsapp", response_class=PlainTextResponse)
def verificar_webhook(
    modo: str = Query(alias="hub.mode"),
    token: str = Query(alias="hub.verify_token"),
    reto: str = Query(alias="hub.challenge"),
) -> str:
    """Meta llama esto una vez al configurar el webhook."""
    esperado = config.whatsapp_verify_token
    if modo == "subscribe" and esperado and token == esperado:
        return reto
    raise HTTPException(status_code=403, detail="token inválido")


async def _procesar_seguro(mensaje: MensajeEntrante) -> None:
    try:
        await orquestador.procesar(mensaje)
    except NotImplementedError as e:
        log.warning("Paso pendiente de implementar: %s", e)
    except Exception as e:
        log.exception("Error procesando mensaje")
        with Session(engine) as s:
            datos = {"paso": "orquestador", "detalle": type(e).__name__}
            eventos.registrar(s, TipoEvento.error, datos)


@functools.cache
def _avisar_sin_firma() -> None:
    """Una sola vez por proceso: sin App Secret no se verifica quién manda al webhook."""
    log.warning("WHATSAPP_APP_SECRET vacío: el webhook acepta POST sin verificar la firma de Meta.")


@app.post("/webhook/whatsapp")
async def recibir_whatsapp(request: Request, tareas: BackgroundTasks, s: SesionDB) -> dict:
    """Verifica la firma de Meta, responde 200 de inmediato y sigue en segundo plano."""
    cuerpo = await request.body()
    if config.whatsapp_app_secret:
        firma = request.headers.get("X-Hub-Signature-256")
        if not firma_valida(cuerpo, firma, config.whatsapp_app_secret):
            raise HTTPException(status_code=403, detail="firma inválida")
    else:
        _avisar_sin_firma()
    try:
        payload = json.loads(cuerpo)
    except ValueError as e:
        raise HTTPException(status_code=400, detail="JSON inválido") from e
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="JSON inválido")
    for mensaje in parsear_webhook(payload):
        eventos.registrar(
            s,
            TipoEvento.mensaje_recibido,
            {"canal": mensaje.canal, "tipo": mensaje.tipo, "texto": mensaje.texto},
        )
        tareas.add_task(_procesar_seguro, mensaje)
    return {"ok": True}


# --- Panel ----------------------------------------------------------------------------------
@app.get("/api/eventos", response_model=list[EventoPublico])
def api_eventos(s: SesionDB, desde: int = 0) -> list[EventoPublico]:
    return eventos.listar(s, desde=desde)


@app.post("/api/demo/simular-fecha")
def simular_fecha() -> dict:
    """Mueve el reloj del Cobrador para la demo ("Simular viernes"). LIB-06."""
    raise HTTPException(status_code=501, detail="LIB-06 pendiente")


@app.post("/api/demo/reiniciar")
def reiniciar_demo() -> dict:
    """Borra los datos y vuelve a sembrar la demo (scripts/sembrar_demo.py). LIB-02."""
    raise HTTPException(status_code=501, detail="LIB-02 pendiente")
