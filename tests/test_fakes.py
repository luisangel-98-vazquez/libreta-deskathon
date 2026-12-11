"""Los dobles de prueba de tests/fakes.py se comportan como dicen (Fase 0)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.canales.base import Canal
from app.contratos import Boton
from app.ia import llm, stt


def test_canal_falso_guarda_lo_enviado(canal_falso, tmp_path: Path):
    canal: Canal = canal_falso
    asyncio.run(canal.enviar_texto("521", "Hola"))
    botones = [Boton(id="guardar:1", titulo="Guardar"), Boton(id="corregir:1", titulo="Corregir")]
    asyncio.run(canal.enviar_botones("521", "¿Lo guardo?", botones))
    ruta = asyncio.run(canal.descargar_audio("MEDIA1", tmp_path / "a.ogg"))

    assert [e.texto for e in canal_falso.enviados] == ["Hola", "¿Lo guardo?"]
    assert canal_falso.ultimo.botones[0].id == "guardar:1"
    assert ruta.read_bytes() == b"audio-falso"


def test_canal_falso_rechaza_mas_de_tres_botones(canal_falso):
    botones = [Boton(id=f"b:{i}", titulo="x") for i in range(4)]
    with pytest.raises(AssertionError):
        asyncio.run(canal_falso.enviar_botones("521", "x", botones))


def test_llm_falso_reemplaza_al_modulo(llm_falso):
    llm_falso.json_respuestas.append({"intencion": "otro"})
    llm_falso.textos.append("Don Pepe te debe $94.")
    llm_falso.herramientas_a_llamar.append(("total", {"a": 1}))

    assert asyncio.run(llm.extraer_json("s", "u", {})) == {"intencion": "otro"}
    texto = asyncio.run(llm.responder_con_herramientas("s", "u", {"total": lambda a: a + 1}))

    assert texto == "Don Pepe te debe $94."
    assert llm_falso.resultados_herramientas == [("total", 2)]
    assert [ll.funcion for ll in llm_falso.llamadas] == [
        "extraer_json",
        "responder_con_herramientas",
    ]


def test_stt_falso_reemplaza_al_modulo(stt_falso, tmp_path: Path):
    stt_falso.transcripciones.append("Don Pepe se llevó dos Coca")
    assert asyncio.run(stt.transcribir(tmp_path / "a.ogg")) == "Don Pepe se llevó dos Coca"
