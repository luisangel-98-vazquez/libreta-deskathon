@AGENTS.md

## Claude Code

- Hay un subagente por frente en `.claude/agents/` (`canal-infra`, `agentes-ia`,
  `libreta-cobros`, `panel-ux`) y un `revisor` de sólo lectura. Para una tarea del backlog,
  delega en el subagente de su frente; antes de abrir el PR, pide al `revisor` que la revise.
- Usa plan mode para cualquier cambio que toque `app/contratos.py` o `app/db.py`.
