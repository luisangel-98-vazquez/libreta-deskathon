# Libreta por voz

Asistente en WhatsApp que lleva las cuentas de quien fía o cobra después: el dueño habla, la
libreta anota, y después le contesta cuánto le deben y quién. Competencia de Deska, dic 2026.

## Comandos

```bash
pip install -e ".[dev]"            # instalar
uvicorn app.main:app --reload      # servidor en :8000
pytest                             # pruebas (las marcadas `llm` se saltan sin LLM_API_KEY)
ruff check . && ruff format .      # lint y formato
python scripts/exportar_schema.py  # regenerar docs/extraccion.schema.json
```

## Mapa del código y dueño de cada parte

| Ruta | Frente (subagente) |
| --- | --- |
| `app/canales/`, `app/main.py`, `app/config.py`, `app/orquestador.py`, `.github/` | canal-infra |
| `app/agentes/` (menos `cobrador.py`), `app/agentes/prompts/`, `app/ia/`, `tests/casos/` | agentes-ia |
| `app/contador.py`, `app/libreta/`, `app/agentes/cobrador.py`, `app/eventos.py` | libreta-cobros |
| `panel/`, `app/textos.py` | panel-ux |
| `app/contratos.py`, `app/db.py`, `docs/contratos.md`, `docs/extraccion.schema.json` | CONTRATO: todo el equipo |

Las tareas están en `docs/backlog.md` con un ID (`IA-04`, `LIB-03`…). Lo pendiente en el código
lanza `NotImplementedError("<ID>")`: `grep -rn 'NotImplementedError("IA-04")' app` te lleva al lugar.

## Reglas que no se rompen

1. **Contratos congelados.** No cambies `app/contratos.py`, las tablas de `app/db.py` ni
   `docs/contratos.md` dentro de una tarea. Si los necesitas, detente y escribe en el PR:
   `BLOQUEADO: necesito <campo> en <contrato> porque <razón>`.
2. **Dinero en centavos enteros (`int`).** Nunca `float`. Toda suma, resta o saldo pasa por
   `app/contador.py`. Un LLM jamás calcula montos.
3. **La IA nunca inventa dinero.** Lo que no se dijo se completa con el catálogo del propio
   negocio y se marca `precio_sugerido=True`, o se deja `None`.
4. **Nada se aprueba sin el dueño.** Todo movimiento nace como `borrador`; sólo el botón
   Guardar lo pasa a `aprobado`.
5. **Los avisos van al dueño, nunca al cliente.** El Cobrador le deja al dueño el mensaje listo
   para reenviar.
6. **El usuario no ve "IA", "agente" ni "bot".** Todo texto para el usuario vive en
   `app/textos.py`; la libreta habla en primera persona.
7. **Cada paso del flujo registra su evento** con `app.eventos.registrar` (el panel los muestra).
8. **Sin secretos en el repo.** Llaves sólo en `.env` (ignorado). El panel nunca recibe llaves.
9. **Trabaja sólo en las rutas de tu frente.** Si una tarea pide tocar otra ruta, dilo en el PR.

## Convenciones

- Python 3.12, type hints en todo, `async` para red (canales, LLM, STT).
- Nombres del dominio en español (`saldo`, `movimiento`, `negocio`); nombres técnicos en inglés
  cuando son estándar (`payload`, `webhook`).
- Funciones pequeñas y puras donde se pueda; la base de datos entra como `Session` en parámetros.
- Pruebas junto a cada tarea en `tests/test_<módulo>.py`. Para Escucha y Memoria, los casos
  van en `tests/casos/` como JSON (ver los existentes).

## Flujo de trabajo

1. Toma una tarea de `docs/backlog.md` cuyas dependencias ya estén hechas.
2. Rama `feat/<ID>-<slug>` en su propio worktree:
   `git worktree add ../libreta-<ID> -b feat/<ID>-<slug>`.
3. Implementa, con pruebas. Antes de terminar: `pytest` en verde y `ruff check .` sin errores.
4. Commit con el ID: `IA-04: Escucha extrae a contrato`.
5. PR pequeño con: qué hace, cómo se probó, qué casos cubre, y `Cierra <ID>`.
6. Otra persona revisa (o el subagente `revisor`) antes de unir a `master`.
