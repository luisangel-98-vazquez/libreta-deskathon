from fastapi.testclient import TestClient

from app.canales.whatsapp import parsear_webhook
from app.contratos import TipoMensaje
from app.main import app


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


def test_webhook_verificacion_y_eventos():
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
