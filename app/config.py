"""Configuración leída de variables de entorno (.env en desarrollo).

Las llaves viven sólo en el servidor. Nunca se mandan al panel ni se suben al repo.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


def _get(nombre: str, defecto: str = "") -> str:
    return os.getenv(nombre, defecto).strip()


@dataclass(frozen=True)
class Config:
    whatsapp_token: str = field(default_factory=lambda: _get("WHATSAPP_TOKEN"))
    whatsapp_phone_number_id: str = field(default_factory=lambda: _get("WHATSAPP_PHONE_NUMBER_ID"))
    whatsapp_verify_token: str = field(default_factory=lambda: _get("WHATSAPP_VERIFY_TOKEN"))
    whatsapp_api_version: str = field(default_factory=lambda: _get("WHATSAPP_API_VERSION"))
    # App Secret (panel de Meta > Configuración de la app > Básica): firma los POST del webhook.
    whatsapp_app_secret: str = field(default_factory=lambda: _get("WHATSAPP_APP_SECRET"))
    telegram_bot_token: str = field(default_factory=lambda: _get("TELEGRAM_BOT_TOKEN"))
    groq_api_key: str = field(default_factory=lambda: _get("GROQ_API_KEY"))
    stt_local: bool = field(default_factory=lambda: _get("STT_LOCAL", "0") == "1")
    # LLM con API compatible con OpenAI (/chat/completions): Groq, Gemini, Ollama, OpenRouter...
    # Cambiar de proveedor = cambiar estas tres variables (ver IA-01 en docs/backlog.md).
    llm_base_url: str = field(default_factory=lambda: _get("LLM_BASE_URL"))
    llm_api_key: str = field(default_factory=lambda: _get("LLM_API_KEY"))
    llm_model: str = field(default_factory=lambda: _get("LLM_MODEL"))
    database_url: str = field(default_factory=lambda: _get("DATABASE_URL", "sqlite:///libreta.db"))
    panel_origin: str = field(default_factory=lambda: _get("PANEL_ORIGIN"))
    # Canal por el que el Cobrador avisa al dueño: "whatsapp" (por defecto) o "telegram" (demo).
    canal_avisos: str = field(default_factory=lambda: _get("CANAL_AVISOS", "whatsapp").lower())
    zona_horaria: str = field(default_factory=lambda: _get("ZONA_HORARIA", "America/Cancun"))


config = Config()
