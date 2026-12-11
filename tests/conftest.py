import os
import tempfile
from pathlib import Path

import pytest

# Base de datos temporal para todas las pruebas: se fija antes de importar app.*
_tmp = Path(tempfile.mkdtemp()) / "pruebas.db"
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}"
os.environ.setdefault("WHATSAPP_VERIFY_TOKEN", "token-de-prueba")


# --- Dobles de prueba (tests/fakes.py) --------------------------------------------------------
@pytest.fixture
def canal_falso():
    from tests.fakes import CanalFalso

    return CanalFalso()


@pytest.fixture
def llm_falso(monkeypatch):
    """Reemplaza app.ia.llm.extraer_json y responder_con_herramientas por un LLMFalso."""
    from app.ia import llm
    from tests.fakes import LLMFalso

    falso = LLMFalso()
    monkeypatch.setattr(llm, "extraer_json", falso.extraer_json)
    monkeypatch.setattr(llm, "responder_con_herramientas", falso.responder_con_herramientas)
    return falso


@pytest.fixture
def stt_falso(monkeypatch):
    """Reemplaza app.ia.stt.transcribir por un STTFalso."""
    from app.ia import stt
    from tests.fakes import STTFalso

    falso = STTFalso()
    monkeypatch.setattr(stt, "transcribir", falso.transcribir)
    return falso
