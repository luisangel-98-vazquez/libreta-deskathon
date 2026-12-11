"""Genera docs/extraccion.schema.json desde app/contratos.py.

Ese JSON Schema es el que se le pasa al LLM para la salida estructurada de Escucha.
Correr después de cualquier cambio aprobado al contrato:  python scripts/exportar_schema.py
"""

import json
from pathlib import Path

from app.contratos import Extraccion

destino = Path(__file__).resolve().parent.parent / "docs" / "extraccion.schema.json"
destino.write_text(
    json.dumps(Extraccion.model_json_schema(), ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
)
print(f"Escrito {destino}")
