"""Agentes del producto: Recepcionista, Escucha, Memoria y Cobrador.

El Contador no está aquí: es código puro en app/contador.py.
Los prompts viven en app/agentes/prompts/*.md y se cargan con `cargar_prompt`.
"""

from pathlib import Path

_PROMPTS = Path(__file__).parent / "prompts"


def cargar_prompt(nombre: str, **valores: str) -> str:
    """Lee prompts/<nombre>.md y rellena los {campos} que se pasen."""
    texto = (_PROMPTS / f"{nombre}.md").read_text(encoding="utf-8")
    for clave, valor in valores.items():
        texto = texto.replace("{" + clave + "}", valor)
    return texto
