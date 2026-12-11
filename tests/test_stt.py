"""Pruebas de app/ia/stt.py (IA-02) sin red: Groq simulado con httpx.MockTransport."""

from __future__ import annotations

import asyncio
import dataclasses
import sys
import types
from collections.abc import Callable
from email.parser import BytesParser
from email.policy import HTTP
from pathlib import Path

import httpx
import pytest

from app.ia import stt

LLAVE = "gsk_llave_de_prueba"


@pytest.fixture
def audio(tmp_path: Path) -> Path:
    ruta = tmp_path / "nota.ogg"
    ruta.write_bytes(b"OggS-audio-falso")
    return ruta


@pytest.fixture
def con_llave(monkeypatch):
    monkeypatch.setattr(
        stt, "config", dataclasses.replace(stt.config, groq_api_key=LLAVE, stt_local=False)
    )


def _usar_transporte(
    monkeypatch, manejador: Callable[[httpx.Request], httpx.Response]
) -> list[httpx.Request]:
    peticiones: list[httpx.Request] = []

    def registrar(peticion: httpx.Request) -> httpx.Response:
        peticion.read()
        peticiones.append(peticion)
        return manejador(peticion)

    monkeypatch.setattr(
        stt, "_cliente", lambda: httpx.AsyncClient(transport=httpx.MockTransport(registrar))
    )
    return peticiones


def _campos(peticion: httpx.Request) -> dict[str, str | bytes]:
    """Parte el multipart en {nombre: valor}; el archivo queda en bytes."""
    encabezado = f"Content-Type: {peticion.headers['content-type']}\r\n\r\n".encode()
    mensaje = BytesParser(policy=HTTP).parsebytes(encabezado + peticion.content)
    campos: dict[str, str | bytes] = {}
    for parte in mensaje.iter_parts():
        nombre = parte.get_param("name", header="content-disposition")
        carga = parte.get_payload(decode=True)
        campos[nombre] = carga if parte.get_filename() else carga.decode()
    return campos


def test_groq_manda_modelo_idioma_y_vocabulario(monkeypatch, con_llave, audio: Path):
    peticiones = _usar_transporte(
        monkeypatch, lambda _: httpx.Response(200, json={"text": "  Don Pepe, dos Coca de 600 "})
    )

    texto = asyncio.run(stt.transcribir(audio, ["Don Pepe", "Coca de 600", "Doña Lupe"]))

    assert texto == "Don Pepe, dos Coca de 600"
    [peticion] = peticiones
    assert peticion.method == "POST"
    assert str(peticion.url) == "https://api.groq.com/openai/v1/audio/transcriptions"
    assert peticion.headers["authorization"] == f"Bearer {LLAVE}"
    campos = _campos(peticion)
    assert campos["model"] == "whisper-large-v3-turbo"
    assert campos["language"] == "es"
    assert campos["response_format"] == "json"
    assert campos["prompt"] == "Don Pepe, Coca de 600, Doña Lupe"
    assert campos["file"] == b"OggS-audio-falso"


def test_sin_vocabulario_no_manda_prompt(monkeypatch, con_llave, audio: Path):
    peticiones = _usar_transporte(monkeypatch, lambda _: httpx.Response(200, json={"text": "hola"}))

    assert asyncio.run(stt.transcribir(audio)) == "hola"
    assert "prompt" not in _campos(peticiones[0])


def test_prompt_quita_repetidos_y_se_recorta():
    assert stt.armar_prompt(None) == ""
    assert stt.armar_prompt(["Don Pepe", " don  pepe ", "", "Coca"]) == "Don Pepe, Coca"

    largo = stt.armar_prompt([f"Cliente número {i}" for i in range(200)])
    assert 0 < len(largo) <= stt.MAX_CARACTERES_PROMPT
    assert largo.split(", ")[-1].startswith("Cliente número ")  # corta en términos completos


@pytest.mark.parametrize("codigo", [429, 500, 503])
def test_limite_y_error_del_servidor_son_reintentables(
    monkeypatch, con_llave, audio: Path, codigo: int
):
    _usar_transporte(
        monkeypatch,
        lambda _: httpx.Response(codigo, json={"error": {"message": "Rate limit reached"}}),
    )

    with pytest.raises(stt.TranscripcionError) as error:
        asyncio.run(stt.transcribir(audio, ["Don Pepe"]))

    assert error.value.reintentable
    assert str(codigo) in str(error.value)
    assert LLAVE not in str(error.value)


@pytest.mark.parametrize("codigo", [400, 401])
def test_error_4xx_no_es_reintentable(monkeypatch, con_llave, audio: Path, codigo: int):
    _usar_transporte(monkeypatch, lambda _: httpx.Response(codigo, text="mal"))

    with pytest.raises(stt.TranscripcionError) as error:
        asyncio.run(stt.transcribir(audio))

    assert not error.value.reintentable
    assert LLAVE not in str(error.value)


def test_error_de_red(monkeypatch, con_llave, audio: Path):
    def sin_red(peticion: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sin red", request=peticion)

    _usar_transporte(monkeypatch, sin_red)

    with pytest.raises(stt.TranscripcionError, match="Sin conexión") as error:
        asyncio.run(stt.transcribir(audio))
    assert error.value.reintentable


@pytest.mark.parametrize("respuesta", [{"text": ""}, {"text": "   \n "}])
def test_transcripcion_vacia_es_error(monkeypatch, con_llave, audio: Path, respuesta):
    _usar_transporte(monkeypatch, lambda _: httpx.Response(200, json=respuesta))

    with pytest.raises(stt.TranscripcionError, match="vacía"):
        asyncio.run(stt.transcribir(audio))


def test_respuesta_sin_texto_es_error(monkeypatch, con_llave, audio: Path):
    _usar_transporte(monkeypatch, lambda _: httpx.Response(200, json={"otra": 1}))

    with pytest.raises(stt.TranscripcionError, match="'text'"):
        asyncio.run(stt.transcribir(audio))


def test_sin_llave_es_error_claro(monkeypatch, audio: Path):
    monkeypatch.setattr(
        stt, "config", dataclasses.replace(stt.config, groq_api_key="", stt_local=False)
    )
    peticiones = _usar_transporte(monkeypatch, lambda _: httpx.Response(200, json={"text": "x"}))

    with pytest.raises(stt.TranscripcionError, match="GROQ_API_KEY"):
        asyncio.run(stt.transcribir(audio))
    assert peticiones == []


def test_audio_inexistente_es_error(monkeypatch, con_llave, tmp_path: Path):
    _usar_transporte(monkeypatch, lambda _: httpx.Response(200, json={"text": "x"}))

    with pytest.raises(stt.TranscripcionError, match="No pude leer"):
        asyncio.run(stt.transcribir(tmp_path / "no-existe.ogg"))


# --- Respaldo local --------------------------------------------------------------------------


@pytest.fixture
def local(monkeypatch):
    monkeypatch.setattr(stt, "config", dataclasses.replace(stt.config, stt_local=True))
    stt._modelo_local.cache_clear()
    yield
    stt._modelo_local.cache_clear()


def test_local_sin_faster_whisper_pide_instalarlo(monkeypatch, local, audio: Path):
    monkeypatch.setitem(sys.modules, "faster_whisper", None)  # import falla con ImportError

    with pytest.raises(stt.TranscripcionError, match=r'pip install -e "\.\[local\]"'):
        asyncio.run(stt.transcribir(audio))


def test_local_usa_faster_whisper_en_espanol_con_vocabulario(monkeypatch, local, audio: Path):
    llamadas: list[dict] = []

    class ModeloFalso:
        def __init__(self, nombre: str, **_: object) -> None:
            self.nombre = nombre

        def transcribe(self, ruta: str, **kwargs: object):
            llamadas.append({"modelo": self.nombre, "ruta": ruta, **kwargs})
            segmentos = (types.SimpleNamespace(text=t) for t in [" Don Pepe", " dos Coca "])
            return segmentos, None

    modulo = types.ModuleType("faster_whisper")
    modulo.WhisperModel = ModeloFalso
    monkeypatch.setitem(sys.modules, "faster_whisper", modulo)

    texto = asyncio.run(stt.transcribir(audio, ["Don Pepe", "Coca de 600"]))

    assert texto == "Don Pepe dos Coca"
    [llamada] = llamadas
    assert llamada["modelo"] == stt.MODELO_LOCAL
    assert llamada["ruta"] == str(audio)
    assert llamada["language"] == "es"
    assert llamada["initial_prompt"] == "Don Pepe, Coca de 600"
