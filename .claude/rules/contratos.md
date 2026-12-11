---
paths:
  - "app/contratos.py"
  - "app/db.py"
  - "docs/contratos.md"
  - "docs/extraccion.schema.json"
---

# Estás tocando un contrato

Estos archivos son la frontera entre los cuatro frentes. No los cambies dentro de una tarea
normal. Si de verdad hace falta:

1. Detente y explica al humano qué campo, por qué y qué otros módulos se afectan.
2. El cambio va en un PR propio, con `CONTRATO:` al inicio del título, aprobado por el equipo.
3. Después de cambiar `app/contratos.py`, corre `python scripts/exportar_schema.py`.
