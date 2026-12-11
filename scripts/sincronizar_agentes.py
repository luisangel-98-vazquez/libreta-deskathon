"""Copia los subagentes de .claude/agents/ a .opencode/agents/ con el formato de opencode.

Fuente única: .claude/agents/*.md. Edita ahí y corre:  python scripts/sincronizar_agentes.py
"""

from pathlib import Path

raiz = Path(__file__).resolve().parent.parent
origen = raiz / ".claude" / "agents"
destino = raiz / ".opencode" / "agents"
destino.mkdir(parents=True, exist_ok=True)

for archivo in sorted(origen.glob("*.md")):
    texto = archivo.read_text(encoding="utf-8")
    _, frente, cuerpo = texto.split("---", 2)
    campos = dict(linea.split(":", 1) for linea in frente.strip().splitlines() if ":" in linea)
    descripcion = campos["description"].strip()
    salida = f"---\ndescription: {descripcion}\nmode: subagent\n---\n{cuerpo}"
    (destino / archivo.name).write_text(salida, encoding="utf-8")
    print(f"{archivo.name} -> .opencode/agents/{archivo.name}")
