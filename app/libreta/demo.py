"""Datos de la demo y reinicio (LIB-02).

Siembra "Tienda de Doña Lupe": catálogo de tiendita, tres clientes y fiados APROBADOS del
sábado anterior a hoy: Don Pepe por $50 y Doña Rosa por $260. Así, en la demo, "Don Pepe se
llevó dos Coca de 600 y un pan de ocho" deja su saldo en $94 (la Coca sale del catálogo con
`precio_sugerido`) y el abono de $100 de Rosa la deja en $160, como en `panel/demo-eventos.json`.

- `sembrar` sólo inserta; `reiniciar` borra TODAS las tablas de la libreta (eventos incluidos)
  y vuelve a sembrar. Sembrar no registra eventos: el panel se arma sólo con eventos reales.
- El teléfono del negocio es la cuenta: el presentador habla desde su WhatsApp o Telegram, así
  que `DEMO_TELEFONO` debe ser su número (formato del canal) o su chat_id de Telegram.
- Protección: `POST /api/demo/reiniciar` sólo funciona con `DEMO_HABILITADA=1` (ver
  `habilitada`). Sin esa variable responde 403 y no borra nada.

El script de consola es `scripts/sembrar_demo.py`; la lógica vive aquí para que `app/main.py`
la importe sin depender de `scripts/` (que no es parte del paquete instalado).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import delete
from sqlmodel import Session, SQLModel

from app import contador
from app.config import config
from app.contratos import Cliente as ClienteDicho
from app.contratos import Concepto, EstadoMovimiento, Extraccion, Intencion, TipoMovimiento
from app.db import Cliente, Movimiento, Negocio, Precio

NOMBRE_NEGOCIO = "Tienda de Doña Lupe"
GIRO = "tiendita"
TELEFONO_DE_RELLENO = "demo"

# Catálogo: (descripción como la normaliza Escucha, precio en centavos). En la tabla `precios`
# el concepto va en minúsculas.
CATALOGO: tuple[tuple[str, int], ...] = (
    ("Coca-Cola 600 ml", 18_00),
    ("pan", 8_00),
    ("Sabritas", 20_00),
    ("Leche 1 L", 30_00),
    ("Huevo 1 kg", 48_00),
    ("Tortillas 1 kg", 24_00),
    ("Jugo Boing 500 ml", 17_00),
    ("Agua 1.5 L", 16_00),
)

# (nombre, referencia). Don Pepe es el de la demo; los otros dan contexto a las consultas.
CLIENTES: tuple[tuple[str, str | None], ...] = (
    ("Don Pepe", None),
    ("Doña Rosa", None),
    ("Juanita", "la de la casa azul"),
)

# Fiados aprobados del sábado: cliente -> (conceptos (descripción, cantidad), texto dicho).
# Totales (los suma contador.py): Don Pepe $30 + $20 = $50.
# Doña Rosa $96 + $72 + $60 + $32 = $260.
FIADO_DON_PEPE: tuple[tuple[str, int], ...] = (("Leche 1 L", 1), ("Sabritas", 1))
TEXTO_FIADO_DON_PEPE = "Don Pepe se llevó una leche de treinta y unas Sabritas de veinte"
FIADO_DONA_ROSA: tuple[tuple[str, int], ...] = (
    ("Huevo 1 kg", 2),
    ("Tortillas 1 kg", 3),
    ("Leche 1 L", 2),
    ("Agua 1.5 L", 2),
)
TEXTO_FIADO_DONA_ROSA = (
    "Doña Rosa se llevó dos kilos de huevo, tres de tortillas, dos leches y dos aguas grandes"
)
FIADOS: dict[str, tuple[tuple[tuple[str, int], ...], str]] = {
    "Don Pepe": (FIADO_DON_PEPE, TEXTO_FIADO_DON_PEPE),
    "Doña Rosa": (FIADO_DONA_ROSA, TEXTO_FIADO_DONA_ROSA),
}
HORA_FIADO = time(18, 30)  # hora local del sábado


@dataclass(frozen=True)
class TelefonoDemo:
    telefono: str
    de_relleno: bool  # True si DEMO_TELEFONO no está configurado


def telefono_demo() -> TelefonoDemo:
    """Lee `DEMO_TELEFONO`; si falta, usa "demo" y lo marca como relleno."""
    telefono = os.getenv("DEMO_TELEFONO", "").strip()
    if telefono:
        return TelefonoDemo(telefono, de_relleno=False)
    return TelefonoDemo(TELEFONO_DE_RELLENO, de_relleno=True)


def habilitada() -> bool:
    """El reinicio por API sólo corre con `DEMO_HABILITADA=1` (borra toda la base)."""
    return os.getenv("DEMO_HABILITADA", "").strip() == "1"


def hoy_local() -> date:
    return datetime.now(ZoneInfo(config.zona_horaria)).date()


def sabado_anterior(hoy: date) -> date:
    """El sábado más reciente estrictamente antes de `hoy` (si hoy es sábado, el de hace 7 días)."""
    dias = (hoy.weekday() - 5) % 7 or 7  # weekday(): lunes=0 … sábado=5
    return hoy - timedelta(days=dias)


def _precios() -> dict[str, int]:
    return dict(CATALOGO)


def extraccion_fiado(cliente: str) -> Extraccion:
    """La `Extraccion` (ya completa) que respalda el fiado sembrado de `cliente` (ver FIADOS)."""
    precios = _precios()
    conceptos, texto = FIADOS[cliente]
    return Extraccion(
        intencion=Intencion.registrar_cargo,
        cliente=ClienteDicho(nombre=cliente),
        conceptos=[
            Concepto(descripcion=d, cantidad=n, precio_unitario_centavos=precios[d])
            for d, n in conceptos
        ],
        texto_original=texto,
    )


def extraccion_fiado_don_pepe() -> Extraccion:
    """La `Extraccion` (ya completa) que respalda el fiado sembrado de Don Pepe."""
    return extraccion_fiado("Don Pepe")


def sembrar(s: Session, telefono: str, hoy: date | None = None) -> Negocio:
    """Inserta el negocio de la demo con su catálogo, clientes y los fiados del sábado.

    No borra nada: si ya existe un negocio con ese teléfono, la base lo rechaza (es único).
    Para empezar de cero usa `reiniciar`.
    """
    hoy = hoy or hoy_local()
    negocio = Negocio(telefono=telefono, nombre=NOMBRE_NEGOCIO, giro=GIRO)
    s.add(negocio)
    s.flush()

    for descripcion, centavos in CATALOGO:
        s.add(Precio(negocio_id=negocio.id, concepto=descripcion.lower(), precio_centavos=centavos))

    clientes = {
        nombre: Cliente(negocio_id=negocio.id, nombre=nombre, referencia=ref)
        for nombre, ref in CLIENTES
    }
    s.add_all(clientes.values())
    s.flush()

    local = datetime.combine(sabado_anterior(hoy), HORA_FIADO, ZoneInfo(config.zona_horaria))
    for nombre in FIADOS:
        extraccion = extraccion_fiado(nombre)
        s.add(
            Movimiento(
                negocio_id=negocio.id,
                cliente_id=clientes[nombre].id,
                tipo=TipoMovimiento.cargo,
                total_centavos=contador.total_conceptos(extraccion.conceptos),
                detalle_json=extraccion.model_dump(mode="json"),
                estado=EstadoMovimiento.aprobado,
                creado_en=local.astimezone(UTC),
            )
        )
    s.commit()
    s.refresh(negocio)
    return negocio


def borrar_todo(s: Session) -> None:
    """Vacía todas las tablas de la libreta, eventos incluidos (hijas antes que padres).

    En SQLite los ids vuelven a empezar en 1 (las tablas no usan AUTOINCREMENT).
    """
    for tabla in reversed(SQLModel.metadata.sorted_tables):
        s.exec(delete(tabla))
    s.commit()


def reiniciar(s: Session, telefono: str, hoy: date | None = None) -> Negocio:
    """Borra todo y vuelve a sembrar. Correrlo dos veces deja la base igual."""
    borrar_todo(s)
    return sembrar(s, telefono, hoy)
