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
    telegram_bot_token: str = field(default_factory=lambda: _get("TELEGRAM_BOT_TOKEN"))
    groq_api_key: str = field(default_factory=lambda: _get("GROQ_API_KEY"))
    llm_api_key: str = field(default_factory=lambda: _get("LLM_API_KEY"))
    llm_model: str = field(default_factory=lambda: _get("LLM_MODEL"))
    database_url: str = field(default_factory=lambda: _get("DATABASE_URL", "sqlite:///libreta.db"))
    panel_origin: str = field(default_factory=lambda: _get("PANEL_ORIGIN"))
    zona_horaria: str = field(default_factory=lambda: _get("ZONA_HORARIA", "America/Cancun"))


config = Config()
