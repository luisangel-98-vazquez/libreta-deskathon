"""Tablas de la libreta (SQLite en la demo, PostgreSQL después).

Contrato: ver docs/contratos.md. Cambiar una tabla = PR propio aprobado por el equipo.
El saldo de un cliente NUNCA se guarda: se calcula con app/contador.py.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime

from sqlalchemy import JSON, Column
from sqlmodel import Field, Session, SQLModel, create_engine

from app.config import config
from app.contratos import EstadoMovimiento, TipoMovimiento


def ahora() -> datetime:
    """Siempre en UTC; el panel convierte a la zona horaria local."""
    return datetime.now(UTC)


class Negocio(SQLModel, table=True):
    __tablename__ = "negocios"
    id: int | None = Field(default=None, primary_key=True)
    telefono: str = Field(index=True, unique=True)
    nombre: str | None = None
    giro: str | None = None  # "tiendita", "plomería", ...
    creado_en: datetime = Field(default_factory=ahora)


class Cliente(SQLModel, table=True):
    __tablename__ = "clientes"
    id: int | None = Field(default=None, primary_key=True)
    negocio_id: int = Field(foreign_key="negocios.id", index=True)
    nombre: str  # como lo dice el dueño: "Don Pepe"
    referencia: str | None = None


class Precio(SQLModel, table=True):
    """Catálogo propio del negocio: último precio usado por concepto."""

    __tablename__ = "precios"
    id: int | None = Field(default=None, primary_key=True)
    negocio_id: int = Field(foreign_key="negocios.id", index=True)
    concepto: str = Field(index=True)  # normalizado en minúsculas
    precio_centavos: int
    actualizado_en: datetime = Field(default_factory=ahora)


class Audio(SQLModel, table=True):
    __tablename__ = "audios"
    id: int | None = Field(default=None, primary_key=True)
    ruta: str
    duracion_s: float | None = None
    transcripcion: str | None = None


class Movimiento(SQLModel, table=True):
    __tablename__ = "movimientos"
    id: int | None = Field(default=None, primary_key=True)
    negocio_id: int = Field(foreign_key="negocios.id", index=True)
    cliente_id: int = Field(foreign_key="clientes.id", index=True)
    tipo: TipoMovimiento
    total_centavos: int
    detalle_json: dict = Field(default_factory=dict, sa_column=Column(JSON))
    estado: EstadoMovimiento = EstadoMovimiento.borrador
    fecha_pago: date | None = None
    audio_id: int | None = Field(default=None, foreign_key="audios.id")
    creado_en: datetime = Field(default_factory=ahora)


class Recordatorio(SQLModel, table=True):
    __tablename__ = "recordatorios"
    id: int | None = Field(default=None, primary_key=True)
    negocio_id: int = Field(foreign_key="negocios.id", index=True)
    cliente_id: int = Field(foreign_key="clientes.id")
    fecha: date
    estado: str = "pendiente"  # pendiente | enviado | cancelado


class Evento(SQLModel, table=True):
    __tablename__ = "eventos"
    id: int | None = Field(default=None, primary_key=True)
    negocio_id: int | None = Field(default=None, index=True)
    tipo: str
    datos_json: dict = Field(default_factory=dict, sa_column=Column(JSON))
    creado_en: datetime = Field(default_factory=ahora)


_connect_args = {"check_same_thread": False} if config.database_url.startswith("sqlite") else {}
engine = create_engine(config.database_url, connect_args=_connect_args)


def crear_tablas(motor=None) -> None:
    SQLModel.metadata.create_all(motor or engine)


def sesion() -> Iterator[Session]:
    with Session(engine) as s:
        yield s
