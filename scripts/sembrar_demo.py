"""Siembra la base con los datos de la demo (LIB-02): "Tienda de Doña Lupe".

Uso (desde la raíz del repo):
    python scripts/sembrar_demo.py               # base vacía: crea tablas y siembra
    python scripts/sembrar_demo.py --reiniciar   # borra TODO (eventos incluidos) y siembra

El teléfono del negocio sale de DEMO_TELEFONO en .env: el número de WhatsApp (o chat_id de
Telegram) desde el que habla el presentador, porque el teléfono ES la cuenta. Si falta, se usa
"demo" y se avisa.

La lógica vive en `app/libreta/demo.py` (la usa también POST /api/demo/reiniciar); aquí se
reexporta `sembrar` para importarla desde el script.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Permite correrlo como `python scripts/sembrar_demo.py` sin instalar el paquete.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlmodel import Session, select  # noqa: E402

from app import contador  # noqa: E402
from app.config import config  # noqa: E402
from app.db import Negocio, crear_tablas, engine  # noqa: E402
from app.libreta.demo import (  # noqa: E402
    CATALOGO,
    CLIENTES,
    FIADOS,
    extraccion_fiado,
    reiniciar,
    sembrar,
    telefono_demo,
)

__all__ = ["main", "reiniciar", "sembrar"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Siembra los datos de la demo.")
    parser.add_argument(
        "--reiniciar",
        action="store_true",
        help="borra todas las tablas de la libreta (eventos incluidos) antes de sembrar",
    )
    args = parser.parse_args(argv)

    tel = telefono_demo()
    if tel.de_relleno:
        print(
            f'AVISO: DEMO_TELEFONO no está configurado; uso "{tel.telefono}". '
            "Ponlo en .env con el número o chat_id del presentador."
        )

    crear_tablas()
    with Session(engine) as s:
        if args.reiniciar:
            negocio = reiniciar(s, tel.telefono)
        elif s.exec(select(Negocio)).first() is not None:
            print("La base ya tiene datos. Usa --reiniciar para borrarla y sembrar de nuevo.")
            return 1
        else:
            negocio = sembrar(s, tel.telefono)

    print(f"Base: {config.database_url}")
    print(f"Negocio {negocio.id}: {negocio.nombre} (teléfono {negocio.telefono})")
    print("Catálogo: " + ", ".join(f"{d} {contador.formato_pesos(c)}" for d, c in CATALOGO))
    print("Clientes: " + ", ".join(nombre for nombre, _ in CLIENTES))
    for nombre in FIADOS:
        fiado = contador.total_conceptos(extraccion_fiado(nombre).conceptos)
        print(f"{nombre}: fiado aprobado del sábado por {contador.formato_pesos(fiado)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
