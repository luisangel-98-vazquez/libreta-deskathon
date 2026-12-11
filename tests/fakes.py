"""Dobles de prueba compartidos: canal, LLM y transcripción falsos (Fase 0).

Sirven para probar el orquestador (ORQ-01) y a los agentes sin Meta, sin llaves y sin red.
Se usan con los fixtures de tests/conftest.py: `canal_falso`, `llm_falso`, `stt_falso`.

Convención para que el parche funcione: el código llama al LLM y a la transcripción a través
del módulo, no importando la función suelta.

    from app.ia import llm          # bien:  await llm.extraer_json(...)
    from app.ia.llm import extraer_json   # mal: el fixture no lo puede reemplazar
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.contratos import Boton


@dataclass
class Enviado:
    telefono: str
    texto: str
    botones: list[Boton] = field(default_factory=list)


class CanalFalso:
    """Cumple app.canales.base.Canal y guarda todo lo que se 'envía'."""

    nombre = "falso"

    def __init__(self) -> None:
        self.enviados: list[Enviado] = []
        self.audios_descargados: list[str] = []

    async def enviar_texto(self, telefono: str, texto: str) -> None:
        self.enviados.append(Enviado(telefono, texto))

    async def enviar_botones(self, telefono: str, texto: str, botones: list[Boton]) -> None:
        assert len(botones) <= 3, "WhatsApp acepta máximo 3 botones"
        self.enviados.append(Enviado(telefono, texto, list(botones)))

    async def descargar_audio(self, audio_id: str, destino: Path) -> Path:
        self.audios_descargados.append(audio_id)
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(b"audio-falso")
        return destino

    @property
    def ultimo(self) -> Enviado:
        assert self.enviados, "El canal no ha enviado nada"
        return self.enviados[-1]


@dataclass
class LlamadaLLM:
    funcion: str
    sistema: str
    usuario: str


class LLMFalso:
    """Respuestas programadas en cola, en el orden en que se piden.

    No valida contra `esquema`: eso lo hace quien llama (Escucha con Pydantic).

    - `json_respuestas`: lo que devolverá cada `extraer_json` (dicts).
    - `textos`: lo que devolverá cada `responder_con_herramientas`.
    - `herramientas_a_llamar`: [(nombre, kwargs)] que se ejecutan antes de devolver el texto,
      para probar que Memoria conecta bien sus herramientas.
    """

    def __init__(self) -> None:
        self.json_respuestas: list[dict[str, Any]] = []
        self.textos: list[str] = []
        self.herramientas_a_llamar: list[tuple[str, dict[str, Any]]] = []
        self.resultados_herramientas: list[tuple[str, Any]] = []
        self.llamadas: list[LlamadaLLM] = []

    async def extraer_json(
        self, sistema: str, usuario: str, esquema: dict[str, Any]
    ) -> dict[str, Any]:
        self.llamadas.append(LlamadaLLM("extraer_json", sistema, usuario))
        assert self.json_respuestas, "LLMFalso: no hay respuesta JSON programada"
        return self.json_respuestas.pop(0)

    async def responder_con_herramientas(
        self,
        sistema: str,
        usuario: str,
        herramientas: dict[str, Callable[..., Any]],
        max_vueltas: int = 4,
    ) -> str:
        self.llamadas.append(LlamadaLLM("responder_con_herramientas", sistema, usuario))
        for nombre, kwargs in self.herramientas_a_llamar:
            resultado = herramientas[nombre](**kwargs)
            if inspect.isawaitable(resultado):
                resultado = await resultado
            self.resultados_herramientas.append((nombre, resultado))
        self.herramientas_a_llamar = []
        assert self.textos, "LLMFalso: no hay texto programado"
        return self.textos.pop(0)


class STTFalso:
    """Devuelve transcripciones programadas en cola."""

    def __init__(self) -> None:
        self.transcripciones: list[str] = []
        self.rutas: list[Path] = []

    async def transcribir(self, ruta_audio: Path, vocabulario: list[str] | None = None) -> str:
        self.rutas.append(ruta_audio)
        assert self.transcripciones, "STTFalso: no hay transcripción programada"
        return self.transcripciones.pop(0)
