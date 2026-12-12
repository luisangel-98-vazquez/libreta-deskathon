import asyncio
import hashlib
import hmac
import json
import logging
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main
from app.canales import whatsapp
from app.canales.whatsapp import (
    WhatsApp,
    WhatsAppConfigError,
    WhatsAppError,
    firma_valida,
    parsear_webhook,
)
from app.contratos import Boton, TipoMensaje
from app.main import app


@pytest.fixture(autouse=True)
def orquestador_falso(monkeypatch) -> list:
    """El webhook se prueba solo: el orquestador (ORQ-01) tiene sus pruebas y llamaría al LLM."""
    recibidos: list = []

    async def procesar(mensaje):
        recibidos.append(mensaje)

    monkeypatch.setattr(main.orquestador, "procesar", procesar)
    return recibidos


def _payload(mensaje: dict) -> dict:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "contacts": [{"wa_id": "5219980000000", "profile": {"name": "Lupe"}}],
                            "messages": [
                                {"from": "5219980000000", "timestamp": "1765450000", **mensaje}
                            ],
                        },
                    }
                ]
            }
        ],
    }


def test_parsea_texto():
    [m] = parsear_webhook(_payload({"type": "text", "text": {"body": "Hola"}}))
    assert m.tipo == TipoMensaje.texto and m.texto == "Hola" and m.nombre_perfil == "Lupe"


def test_parsea_audio():
    [m] = parsear_webhook(_payload({"type": "audio", "audio": {"id": "MEDIA123"}}))
    assert m.tipo == TipoMensaje.audio and m.audio_id == "MEDIA123"


def test_parsea_boton():
    interactivo = {"type": "button_reply", "button_reply": {"id": "guardar:7", "title": "Guardar"}}
    [m] = parsear_webhook(_payload({"type": "interactive", "interactive": interactivo}))
    assert m.tipo == TipoMensaje.boton and m.boton_id == "guardar:7"


def test_ignora_avisos_de_estado():
    payload = {"entry": [{"changes": [{"value": {"statuses": [{"status": "read"}]}}]}]}
    assert parsear_webhook(payload) == []


def test_webhook_verificacion_y_eventos(orquestador_falso):
    with TestClient(app) as cliente:
        r = cliente.get(
            "/webhook/whatsapp",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "token-de-prueba",
                "hub.challenge": "42",
            },
        )
        assert r.status_code == 200 and r.text == "42"

        malo = cliente.get(
            "/webhook/whatsapp",
            params={"hub.mode": "subscribe", "hub.verify_token": "x", "hub.challenge": "42"},
        )
        assert malo.status_code == 403

        hola = _payload({"type": "text", "text": {"body": "Hola"}})
        r = cliente.post("/webhook/whatsapp", json=hola)
        assert r.status_code == 200

        eventos = cliente.get("/api/eventos").json()
        assert eventos[-1]["tipo"] == "mensaje_recibido"
        assert cliente.get("/api/eventos", params={"desde": eventos[-1]["id"]}).json() == []
        assert [m.texto for m in orquestador_falso] == ["Hola"]  # pasó al orquestador


# --- Envío y descarga (INF-04) ----------------------------------------------------------------
TOKEN = "token-secreto-de-prueba"
VERSION = "v99.0"
PHONE_ID = "1234567890"
TELEFONO = "5219980000000"


@pytest.fixture
def config_wa(monkeypatch):
    """Configuración de WhatsApp completa, sólo para el módulo del canal."""
    cfg = replace(
        whatsapp.config,
        whatsapp_token=TOKEN,
        whatsapp_phone_number_id=PHONE_ID,
        whatsapp_api_version=VERSION,
    )
    monkeypatch.setattr(whatsapp, "config", cfg)
    return cfg


class Meta:
    """Graph API simulada: guarda cada petición y contesta con `respuestas[(método, url)]`."""

    def __init__(self, respuestas: dict[tuple[str, str], httpx.Response] | None = None) -> None:
        self.peticiones: list[httpx.Request] = []
        self.respuestas = respuestas or {}

    def __call__(self, peticion: httpx.Request) -> httpx.Response:
        self.peticiones.append(peticion)
        clave = (peticion.method, str(peticion.url))
        if clave in self.respuestas:
            return self.respuestas[clave]
        return httpx.Response(200, json={"messages": [{"id": "wamid.X"}]})

    def canal(self) -> WhatsApp:
        return WhatsApp(transporte=httpx.MockTransport(self))


URL_MENSAJES = f"https://graph.facebook.com/{VERSION}/{PHONE_ID}/messages"


def test_enviar_texto_url_cabeceras_y_cuerpo(config_wa):
    meta = Meta()
    asyncio.run(meta.canal().enviar_texto(TELEFONO, "Anoté 2 cocas"))

    [p] = meta.peticiones
    assert p.method == "POST" and str(p.url) == URL_MENSAJES
    assert p.headers["Authorization"] == f"Bearer {TOKEN}"
    assert p.headers["Content-Type"] == "application/json"
    assert json.loads(p.content) == {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": TELEFONO,
        "type": "text",
        "text": {"preview_url": False, "body": "Anoté 2 cocas"},
    }


def test_enviar_botones_cuerpo_exacto(config_wa):
    meta = Meta()
    botones = [Boton(id="guardar:7", titulo="Guardar"), Boton(id="corregir:7", titulo="Corregir")]
    asyncio.run(meta.canal().enviar_botones(TELEFONO, "¿Lo guardo?", botones))

    [p] = meta.peticiones
    assert str(p.url) == URL_MENSAJES
    assert p.headers["Authorization"] == f"Bearer {TOKEN}"
    assert json.loads(p.content) == {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": TELEFONO,
        "type": "interactive",
        "interactive": {
            "type": "button",
            "body": {"text": "¿Lo guardo?"},
            "action": {
                "buttons": [
                    {"type": "reply", "reply": {"id": "guardar:7", "title": "Guardar"}},
                    {"type": "reply", "reply": {"id": "corregir:7", "title": "Corregir"}},
                ]
            },
        },
    }


@pytest.mark.parametrize("cuantos", [0, 4])
def test_botones_fuera_de_rango_no_llaman_a_la_red(config_wa, cuantos):
    meta = Meta()
    botones = [Boton(id=f"b{i}", titulo=f"Botón {i}") for i in range(cuantos)]
    with pytest.raises(ValueError, match="de 1 a 3 botones"):
        asyncio.run(meta.canal().enviar_botones(TELEFONO, "Elige", botones))
    assert meta.peticiones == []


def test_botones_con_id_repetido(config_wa):
    meta = Meta()
    botones = [Boton(id="x", titulo="Uno"), Boton(id="x", titulo="Dos")]
    with pytest.raises(ValueError, match="id distintos"):
        asyncio.run(meta.canal().enviar_botones(TELEFONO, "Elige", botones))
    assert meta.peticiones == []


def test_descarga_audio_en_dos_pasos(config_wa, tmp_path):
    url_medio = "https://lookaside.fbsbx.com/whatsapp_business/attachments/?mid=MEDIA123&ext=1"
    meta = Meta(
        {
            ("GET", f"https://graph.facebook.com/{VERSION}/MEDIA123"): httpx.Response(
                200,
                json={
                    "messaging_product": "whatsapp",
                    "url": url_medio,
                    "mime_type": "audio/ogg; codecs=opus",
                    "sha256": "abc",
                    "file_size": "11",
                    "id": "MEDIA123",
                },
            ),
            ("GET", url_medio): httpx.Response(200, content=b"OggS-bytes!"),
        }
    )
    destino = tmp_path / "audios" / "nuevo" / "MEDIA123.ogg"
    ruta = asyncio.run(meta.canal().descargar_audio("MEDIA123", destino))

    assert ruta == destino and ruta.read_bytes() == b"OggS-bytes!"
    pedir, bajar = meta.peticiones
    assert pedir.method == "GET" and str(pedir.url).endswith(f"/{VERSION}/MEDIA123")
    assert str(bajar.url) == url_medio
    assert all(p.headers["Authorization"] == f"Bearer {TOKEN}" for p in meta.peticiones)


def test_descarga_sin_extension_usa_la_del_mime(config_wa, tmp_path):
    url_medio = "https://lookaside.fbsbx.com/x"
    meta = Meta(
        {
            ("GET", f"https://graph.facebook.com/{VERSION}/M1"): httpx.Response(
                200, json={"url": url_medio, "mime_type": "audio/ogg; codecs=opus"}
            ),
            ("GET", url_medio): httpx.Response(200, content=b"x"),
        }
    )
    ruta = asyncio.run(meta.canal().descargar_audio("M1", tmp_path / "M1"))
    assert ruta == tmp_path / "M1.ogg" and ruta.exists()


def test_descarga_sin_url_es_error(config_wa, tmp_path):
    meta = Meta({("GET", f"https://graph.facebook.com/{VERSION}/M1"): httpx.Response(200, json={})})
    with pytest.raises(WhatsAppError, match="URL del audio"):
        asyncio.run(meta.canal().descargar_audio("M1", tmp_path / "M1.ogg"))
    assert len(meta.peticiones) == 1


def test_error_http_trae_codigo_y_mensaje_de_meta_sin_token(config_wa):
    error = {
        "error": {
            "message": "(#131030) Recipient phone number not in allowed list",
            "type": "OAuthException",
            "code": 131030,
            "error_data": {"messaging_product": "whatsapp", "details": "Agrega el número."},
            "fbtrace_id": "Abc",
        }
    }
    meta = Meta({("POST", URL_MENSAJES): httpx.Response(400, json=error)})
    with pytest.raises(WhatsAppError) as info:
        asyncio.run(meta.canal().enviar_texto(TELEFONO, "Hola"))

    e = info.value
    assert e.status == 400 and e.codigo_meta == 131030
    assert "400" in str(e) and "131030" in str(e) and "not in allowed list" in str(e)
    assert "Agrega el número." in str(e)
    assert TOKEN not in str(e) and TOKEN not in repr(e.args)


def test_error_http_sin_json(config_wa, tmp_path):
    url_medio = "https://lookaside.fbsbx.com/caducada"
    meta = Meta(
        {
            ("GET", f"https://graph.facebook.com/{VERSION}/M1"): httpx.Response(
                200, json={"url": url_medio, "mime_type": "audio/ogg"}
            ),
            ("GET", url_medio): httpx.Response(404, text="Not Found"),
        }
    )
    with pytest.raises(WhatsAppError, match="404 al descargar el audio") as info:
        asyncio.run(meta.canal().descargar_audio("M1", tmp_path / "M1.ogg"))
    assert info.value.codigo_meta is None
    assert not (tmp_path / "M1.ogg").exists()


def test_falla_de_red_es_whatsapp_error(config_wa):
    def sin_red(peticion: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sin red", request=peticion)

    canal = WhatsApp(transporte=httpx.MockTransport(sin_red))
    with pytest.raises(WhatsAppError, match="No pude conectar"):
        asyncio.run(canal.enviar_texto(TELEFONO, "Hola"))


@pytest.mark.parametrize(
    ("campo", "variable"),
    [
        ("whatsapp_api_version", "WHATSAPP_API_VERSION"),
        ("whatsapp_token", "WHATSAPP_TOKEN"),
        ("whatsapp_phone_number_id", "WHATSAPP_PHONE_NUMBER_ID"),
    ],
)
def test_configuracion_incompleta_no_llama_a_la_red(monkeypatch, config_wa, campo, variable):
    monkeypatch.setattr(whatsapp, "config", replace(config_wa, **{campo: ""}))
    meta = Meta()
    with pytest.raises(WhatsAppConfigError, match=f"Falta configurar {variable}"):
        asyncio.run(meta.canal().enviar_texto(TELEFONO, "Hola"))
    with pytest.raises(WhatsAppConfigError):
        asyncio.run(meta.canal().descargar_audio("M1", Path("no-se-usa")))
    assert meta.peticiones == []


def test_version_mal_escrita(monkeypatch, config_wa):
    monkeypatch.setattr(whatsapp, "config", replace(config_wa, whatsapp_api_version="99.0"))
    meta = Meta()
    with pytest.raises(WhatsAppConfigError, match="vNN.N"):
        asyncio.run(meta.canal().enviar_texto(TELEFONO, "Hola"))
    assert meta.peticiones == []


def test_cumple_el_protocolo_canal():
    from app.canales.base import Canal

    canal: Canal = WhatsApp()
    assert canal.nombre == "whatsapp"


# --- Firma del webhook ------------------------------------------------------------------------
SECRETO = "app-secret-de-prueba"


def _firma(cuerpo: bytes, secreto: str = SECRETO) -> str:
    return "sha256=" + hmac.new(secreto.encode(), cuerpo, hashlib.sha256).hexdigest()


def test_firma_valida_pura():
    cuerpo = b'{"object":"whatsapp_business_account"}'
    assert firma_valida(cuerpo, _firma(cuerpo), SECRETO)
    assert not firma_valida(cuerpo + b" ", _firma(cuerpo), SECRETO)
    assert not firma_valida(cuerpo, _firma(cuerpo, "otro-secreto"), SECRETO)
    assert not firma_valida(cuerpo, _firma(cuerpo).removeprefix("sha256="), SECRETO)
    assert not firma_valida(cuerpo, None, SECRETO)
    assert not firma_valida(cuerpo, "", SECRETO)
    assert not firma_valida(cuerpo, _firma(cuerpo), "")
    assert not firma_valida(cuerpo, "sha256=ñ", SECRETO)


def test_webhook_con_secreto_exige_firma(monkeypatch):
    monkeypatch.setattr(main, "config", replace(main.config, whatsapp_app_secret=SECRETO))
    cuerpo = json.dumps(_payload({"type": "text", "text": {"body": "Firmado"}})).encode()
    tipo = {"Content-Type": "application/json"}
    with TestClient(app) as cliente:
        sin = cliente.post("/webhook/whatsapp", content=cuerpo, headers=tipo)
        assert sin.status_code == 403

        mala = {**tipo, "X-Hub-Signature-256": _firma(cuerpo, "otro")}
        assert cliente.post("/webhook/whatsapp", content=cuerpo, headers=mala).status_code == 403

        buena = {**tipo, "X-Hub-Signature-256": _firma(cuerpo)}
        r = cliente.post("/webhook/whatsapp", content=cuerpo, headers=buena)
        assert r.status_code == 200
        assert cliente.get("/api/eventos").json()[-1]["datos"]["texto"] == "Firmado"


def test_webhook_sin_secreto_deja_pasar_y_avisa(monkeypatch, caplog):
    monkeypatch.setattr(main, "config", replace(main.config, whatsapp_app_secret=""))
    main._avisar_sin_firma.cache_clear()
    hola = _payload({"type": "text", "text": {"body": "Sin firma"}})
    with caplog.at_level(logging.WARNING, logger="libreta"), TestClient(app) as cliente:
        assert cliente.post("/webhook/whatsapp", json=hola).status_code == 200
        assert cliente.post("/webhook/whatsapp", json=hola).status_code == 200
    avisos = [r for r in caplog.records if "WHATSAPP_APP_SECRET" in r.getMessage()]
    assert len(avisos) == 1


def test_webhook_json_invalido(monkeypatch):
    monkeypatch.setattr(main, "config", replace(main.config, whatsapp_app_secret=""))
    with TestClient(app) as cliente:
        r = cliente.post("/webhook/whatsapp", content=b"no es json")
        assert r.status_code == 400
