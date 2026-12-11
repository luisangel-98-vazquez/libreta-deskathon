import os
import tempfile
from pathlib import Path

# Base de datos temporal para todas las pruebas: se fija antes de importar app.*
_tmp = Path(tempfile.mkdtemp()) / "pruebas.db"
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}"
os.environ.setdefault("WHATSAPP_VERIFY_TOKEN", "token-de-prueba")
