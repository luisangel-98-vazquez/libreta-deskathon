"""Servidor: webhooks de canales + API del panel.

Arranque: uvicorn app.main:app --reload
"""

from __future__ import annotations

import functools
import json
import logging
from contextlib import asynccontextmanager
from datetime import date, timedelta
from typing import Annotated

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from sqlmodel import Session

from app import eventos, orquestador
from app.agentes import cobrador
from app.canales.whatsapp import firma_valida, parsear_webhook
from app.config import config
from app.contratos import EventoPublico, MensajeEntrante, TipoEvento
from app.db import crear_tablas, engine, sesion
from app.libreta import demo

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


class SimularFecha(BaseModel):
    fecha: date | None = None


@app.post("/api/demo/simular-fecha")
async def simular_fecha(s: SesionDB, cuerpo: SimularFecha | None = None) -> dict:
    """Corre el Cobrador como si hoy fuera `fecha` ("Simular viernes"). LIB-06.

    Sin `fecha`, usa el próximo viernes. Sólo con `DEMO_HABILITADA=1`; si no, 403.
    """
    if not demo.habilitada():
        raise HTTPException(status_code=403, detail="simulación deshabilitada (DEMO_HABILITADA)")
    fecha = cuerpo.fecha if cuerpo and cuerpo.fecha else _proximo_viernes(demo.hoy_local())
    avisos = await cobrador.revisar(s, fecha, telefono=demo.telefono_demo().telefono)
    return {"ok": True, "fecha": fecha.isoformat(), "avisos": avisos}


def _proximo_viernes(hoy: date) -> date:
    """El viernes de esta semana, o el siguiente si hoy ya es viernes o pasó."""
    return hoy + timedelta(days=(4 - hoy.weekday()) % 7 or 7)


@app.post("/api/demo/reiniciar")
def reiniciar_demo(s: SesionDB) -> dict:
    """Borra TODOS los datos (eventos incluidos) y vuelve a sembrar la demo. LIB-02.

    Protección: sólo corre con `DEMO_HABILITADA=1` en el entorno; si no, 403 y no borra nada.
    El negocio usa `DEMO_TELEFONO` (si falta, "demo"). Ver app/libreta/demo.py.
    """
    if not demo.habilitada():
        raise HTTPException(status_code=403, detail="reinicio deshabilitado (DEMO_HABILITADA)")
    tel = demo.telefono_demo()
    if tel.de_relleno:
        log.warning('DEMO_TELEFONO vacío: el negocio de la demo queda con teléfono "demo".')
    negocio = demo.reiniciar(s, tel.telefono)
    return {
        "ok": True,
        "negocio_id": negocio.id,
        "negocio": negocio.nombre,
        "telefono_configurado": not tel.de_relleno,
    }
