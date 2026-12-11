# Libreta por voz

El dueño de una tiendita le habla a su libreta por WhatsApp; la libreta anota, le contesta
cuánto le deben y le recuerda cobrar. Sin instalar nada.

## Arrancar

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env          # llenar llaves
uvicorn app.main:app --reload
pytest
```

## Cómo está dividido

- **Reglas para humanos y agentes de código:** `AGENTS.md` (opencode y Claude Code lo leen).
- **Contratos entre frentes:** `docs/contratos.md` y `app/contratos.py`.
- **Tareas, por persona y por agente:** `docs/backlog.md`.
- **Subagentes por frente:** `.claude/agents/` (fuente) y `.opencode/agents/` (generados con
  `python scripts/sincronizar_agentes.py`).

| Frente | Subagente | Qué construye |
| --- | --- | --- |
| Canal e infraestructura | `canal-infra` | Webhook, WhatsApp, Telegram, túnel, orquestador |
| Agentes de IA | `agentes-ia` | LLM, transcripción, Recepcionista, Escucha, Memoria |
| Libreta y cobros | `libreta-cobros` | Base de datos, Contador, catálogo, consultas, Cobrador |
| Panel, UX y demo | `panel-ux` | Panel de Deska, modo demo, textos para el usuario |
| — | `revisor` | Revisa cada PR contra las reglas antes de unir |

## Usar un subagente

Claude Code, desde la raíz del repo y en el worktree de la tarea:

```text
Usa el subagente agentes-ia para hacer IA-04 de docs/backlog.md. Al terminar, pide al revisor
que revise la rama.
```

opencode: el mismo pedido, mencionando `@agentes-ia` y `@revisor`.
