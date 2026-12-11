"""INF-05: adaptador de Telegram. Todo con httpx.MockTransport, sin red."""

import asyncio
import dataclasses
import json
from datetime import UTC, datetime

import httpx
import pytest

from app import config as configuracion
from app.canales.telegram import Telegram, TelegramError, parsear_update
from app.contratos import Boton, TipoMensaje

TOKEN = "123456:TOKEN-SECRETO-DE-PRUEBA"


@pytest.fixture(autouse=True)
def token(monkeypatch):
    cfg = dataclasses.replace(configuracion.config, telegram_bot_token=TOKEN)
    monkeypatch.setattr(configuracion, "config", cfg)


class Registro:
    """Guarda las peticiones y contesta con lo que diga `responder`."""

    def __init__(self, responder):
        self.peticiones: list[httpx.Request] = []
        self._responder = responder

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.peticiones.append(request)
        return self._responder(request)

    def cuerpo(self, i: int = -1) -> dict:
        return json.loads(self.peticiones[i].content)


def _ok(result=True) -> httpx.Response:
    return httpx.Response(200, json={"ok": True, "result": result})


def _canal(responder) -> tuple[Telegram, Registro]:
    registro = Registro(responder)
    return Telegram(transport=httpx.MockTransport(registro)), registro


# --- Parseo -----------------------------------------------------------------------------------
def _mensaje(**extra) -> dict:
    return {
        "update_id": 10,
        "message": {
            "message_id": 1,
            "date": 1765450000,
            "chat": {"id": 987654, "type": "private", "first_name": "Lupe"},
            "from": {"id": 987654, "first_name": "Lupe", "last_name": "Pech"},
            **extra,
        },
    }


def test_parsea_texto():
    m = parsear_update(_mensaje(text="Hola"))
    assert m is not None
    assert m.canal == "telegram" and m.telefono == "987654"
    assert m.tipo == TipoMensaje.texto and m.texto == "Hola"
    assert m.nombre_perfil == "Lupe Pech"
    assert m.recibido_en == datetime.fromtimestamp(1765450000, tz=UTC)


def test_parsea_voice_y_audio():
    voz = parsear_update(_mensaje(voice={"file_id": "VOZ1", "duration": 4}))
    assert voz is not None and voz.tipo == TipoMensaje.audio and voz.audio_id == "VOZ1"
    audio = parsear_update(_mensaje(audio={"file_id": "AUD1", "duration": 9}))
    assert audio is not None and audio.tipo == TipoMensaje.audio and audio.audio_id == "AUD1"


def test_parsea_callback_query():
    update = {
        "update_id": 11,
        "callback_query": {
            "id": "CB1",
            "from": {"id": 987654, "first_name": "Lupe"},
            "data": "guardar:123",
            "message": {
                "message_id": 5,
                "date": 1765450000,
                "chat": {"id": 987654, "type": "private"},
                "reply_markup": {
                    "inline_keyboard": [
                        [{"text": "Guardar", "callback_data": "guardar:123"}],
                        [{"text": "Corregir", "callback_data": "corregir:123"}],
                    ]
                },
            },
        },
    }
    m = parsear_update(update)
    assert m is not None
    assert m.tipo == TipoMensaje.boton and m.boton_id == "guardar:123"
    assert m.telefono == "987654" and m.texto == "Guardar" and m.nombre_perfil == "Lupe"


@pytest.mark.parametrize(
    "update",
    [
        _mensaje(sticker={"file_id": "S1"}),
        _mensaje(photo=[{"file_id": "P1"}]),
        {"update_id": 12, "edited_message": {"chat": {"id": 1}, "date": 1, "text": "x"}},
        {"update_id": 13, "callback_query": {"id": "CB2", "data": "guardar:1"}},
        {"update_id": 14},
    ],
)
def test_ignora_lo_que_no_es_para_la_libreta(update):
    assert parsear_update(update) is None


# --- Envío ------------------------------------------------------------------------------------
def test_enviar_texto():
    canal, registro = _canal(lambda r: _ok({"message_id": 1}))
    asyncio.run(canal.enviar_texto("987654", "Anotado"))
    [peticion] = registro.peticiones
    assert peticion.method == "POST"
    assert peticion.url.path == f"/bot{TOKEN}/sendMessage"
    assert registro.cuerpo() == {"chat_id": "987654", "text": "Anotado"}


def test_enviar_botones_con_inline_keyboard():
    canal, registro = _canal(lambda r: _ok({"message_id": 2}))
    botones = [
        Boton(id="guardar:123", titulo="Guardar"),
        Boton(id="corregir:123", titulo="Corregir"),
    ]
    asyncio.run(canal.enviar_botones("987654", "¿Lo guardo?", botones))
    assert registro.cuerpo() == {
        "chat_id": "987654",
        "text": "¿Lo guardo?",
        "reply_markup": {
            "inline_keyboard": [
                [{"text": "Guardar", "callback_data": "guardar:123"}],
                [{"text": "Corregir", "callback_data": "corregir:123"}],
            ]
        },
    }


def test_mas_de_tres_botones_es_error():
    canal, registro = _canal(lambda r: _ok())
    botones = [Boton(id=f"b:{i}", titulo=f"B{i}") for i in range(4)]
    with pytest.raises(ValueError, match="de 1 a 3 botones"):
        asyncio.run(canal.enviar_botones("987654", "x", botones))
    assert registro.peticiones == []


def test_callback_data_de_mas_de_64_bytes_es_error():
    canal, _ = _canal(lambda r: _ok())
    with pytest.raises(ValueError, match="64 bytes"):
        asyncio.run(canal.enviar_botones("1", "x", [Boton(id="g:" + "9" * 70, titulo="Guardar")]))


def test_responder_callback():
    canal, registro = _canal(lambda r: _ok())
    asyncio.run(canal.responder_callback("CB1"))
    assert registro.peticiones[0].url.path.endswith("/answerCallbackQuery")
    assert registro.cuerpo() == {"callback_query_id": "CB1"}


def test_obtener_updates_usa_offset_y_timeout():
    canal, registro = _canal(lambda r: _ok([{"update_id": 7}]))
    updates = asyncio.run(canal.obtener_updates(offset=7, timeout=25))
    assert updates == [{"update_id": 7}]
    cuerpo = registro.cuerpo()
    assert cuerpo["offset"] == 7 and cuerpo["timeout"] == 25


# --- Audio ------------------------------------------------------------------------------------
def test_descarga_audio_en_dos_pasos(tmp_path):
    def responder(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/getFile"):
            assert json.loads(request.content) == {"file_id": "VOZ1"}
            return _ok({"file_id": "VOZ1", "file_path": "voice/file_7.oga"})
        assert request.method == "GET"
        assert request.url.path == f"/file/bot{TOKEN}/voice/file_7.oga"
        return httpx.Response(200, content=b"OggS-bytes")

    canal, registro = _canal(responder)
    destino = tmp_path / "audios" / "nuevo" / "nota.oga"
    ruta = asyncio.run(canal.descargar_audio("VOZ1", destino))
    assert ruta == destino and destino.read_bytes() == b"OggS-bytes"
    assert len(registro.peticiones) == 2


def test_descarga_falla_sin_exponer_token(tmp_path):
    def responder(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/getFile"):
            return _ok({"file_path": "voice/x.oga"})
        return httpx.Response(404)

    canal, _ = _canal(responder)
    with pytest.raises(TelegramError) as error:
        asyncio.run(canal.descargar_audio("VOZ1", tmp_path / "x.oga"))
    assert "404" in str(error.value) and TOKEN not in str(error.value)


# --- Errores ----------------------------------------------------------------------------------
def test_ok_false_lanza_error_claro_sin_token():
    respuesta = {"ok": False, "error_code": 400, "description": "Bad Request: chat not found"}
    canal, _ = _canal(lambda r: httpx.Response(400, json=respuesta))
    with pytest.raises(TelegramError) as error:
        asyncio.run(canal.enviar_texto("1", "hola"))
    mensaje = str(error.value)
    assert "sendMessage" in mensaje and "chat not found" in mensaje
    assert TOKEN not in mensaje and "123456" not in mensaje


def test_error_de_red_no_expone_token():
    def responder(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"no pude conectar a {request.url}", request=request)

    canal, _ = _canal(responder)
    with pytest.raises(TelegramError) as error:
        asyncio.run(canal.enviar_texto("1", "hola"))
    assert TOKEN not in str(error.value)
    assert error.value.__cause__ is None and error.value.__suppress_context__


def test_sin_token_error_claro(monkeypatch):
    cfg = dataclasses.replace(configuracion.config, telegram_bot_token="")
    monkeypatch.setattr(configuracion, "config", cfg)
    canal, registro = _canal(lambda r: _ok())
    with pytest.raises(TelegramError, match="TELEGRAM_BOT_TOKEN"):
        asyncio.run(canal.enviar_texto("1", "hola"))
    assert registro.peticiones == []


# --- Script de polling ------------------------------------------------------------------------
def test_polling_atiende_boton(monkeypatch):
    from sqlmodel import Session

    from app import eventos, orquestador
    from app.db import crear_tablas, engine
    from scripts import telegram_polling

    crear_tablas()
    recibidos = []

    async def procesar_falso(mensaje):
        recibidos.append(mensaje)
        raise NotImplementedError("ORQ-01")

    monkeypatch.setattr(orquestador, "procesar", procesar_falso)
    canal, registro = _canal(lambda r: _ok())
    update = {
        "update_id": 20,
        "callback_query": {
            "id": "CB9",
            "from": {"id": 5, "first_name": "Lupe"},
            "data": "guardar:9",
            "message": {"message_id": 3, "date": 1, "chat": {"id": 5}},
        },
    }
    mensaje = asyncio.run(telegram_polling.atender(update, canal))

    assert mensaje is not None and recibidos == [mensaje]
    assert registro.peticiones[0].url.path.endswith("/answerCallbackQuery")
    with Session(engine) as s:
        ultimo = eventos.listar(s)[-1]
    assert ultimo.tipo == "mensaje_recibido"
    assert ultimo.datos == {"canal": "telegram", "tipo": "boton", "texto": None}
