@AGENTS.md

## Claude Code

- Hay un subagente por frente en `.claude/agents/` (`canal-infra`, `agentes-ia`,
  `libreta-cobros`, `panel-ux`) y un `revisor` de sólo lectura. Para una tarea del backlog,
  delega en el subagente de su frente; antes de abrir el PR, pide al `revisor` que la revise.
- Usa plan mode para cualquier cambio que toque `app/contratos.py` o `app/db.py`.

## Ahorro de uso (plan Pro: la sesión de 5 h se agota rápido)

- Los subagentes de frente corren en **Sonnet** (`model: sonnet` en su frontmatter). Sólo
  ORQ-01 se lanza con `model: "opus"`. El `revisor` hereda el modelo de la sesión.
- **Como mucho 2 subagentes a la vez.** Orden de la ola 3 en `docs/ola3.md`.
- **Una sola revisión por ola**, al final, con todas las ramas juntas.
- A cada subagente pídele un reporte de **máximo 20 líneas**: archivos, decisiones,
  resultado de pruebas, hash. Sin capturas de pantalla salvo que el usuario las pida.
- Pruebas: `pytest -q -m "not llm"`. Las `llm` gastan la cuota gratuita de Gemini: sólo una
  vez por ola y sólo si el usuario lo pide.
- Avisos de subagente terminado: **una línea** al usuario; el resumen completo, al final de la ola.
- No pegues reportes completos ni salidas largas en la conversación: resume.
