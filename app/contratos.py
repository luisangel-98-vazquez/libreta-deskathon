"""Contratos congelados del proyecto.

Este archivo es la frontera entre frentes. NINGÚN agente de código lo cambia sin que el
equipo lo apruebe en un PR propio (ver AGENTS.md). Si una tarea necesita un campo nuevo,
se detiene y lo pide.

Reglas:
- El dinero siempre va en centavos enteros (int). Nunca float.
- Escucha sólo llena precios que el usuario dijo; los demás van en None.
- El paso de completar (app/libreta/completar.py) llena faltantes con el catálogo del negocio
  y marca precio_sugerido=True.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Salida de Escucha
# ---------------------------------------------------------------------------
class Intencion(StrEnum):
    registrar_cargo = "registrar_cargo"  # fiado, trabajo hecho, algo que le deben
    registrar_abono = "registrar_abono"  # pago parcial o total de un cliente
    consultar = "consultar"  # pregunta sobre saldos o movimientos
    corregir = "corregir"  # corrige el último borrador o movimiento
    otro = "otro"  # saludo, ruido, algo fuera del producto


class Cliente(BaseModel):
    nombre: str | None = Field(
        default=None, description="Como lo dice el usuario: 'Don Pepe', 'Rosa'."
    )
    referencia: str | None = Field(
        default=None, description="Pista si no hay nombre: 'la de la casa azul'."
    )


class Concepto(BaseModel):
    descripcion: str = Field(description="Producto o trabajo, normalizado: 'Coca-Cola 600 ml'.")
    cantidad: int = Field(default=1, ge=1)
    precio_unitario_centavos: int | None = Field(
        default=None, ge=0, description="Sólo si se dijo. Si no se dijo, None."
    )
    precio_sugerido: bool = Field(
        default=False, description="True si el precio salió del catálogo, no de la voz."
    )


class Extraccion(BaseModel):
    intencion: Intencion
    cliente: Cliente = Field(default_factory=Cliente)
    conceptos: list[Concepto] = Field(default_factory=list)
    monto_mencionado_centavos: int | None = Field(
        default=None, ge=0, description="Total o abono dicho en voz, si se dijo."
    )
    fecha_pago: date | None = Field(
        default=None, description="Fecha absoluta calculada desde la fecha de referencia."
    )
    texto_original: str = ""
    dudas: list[str] = Field(
        default_factory=list, description="Partes que no se entendieron; nunca se inventan."
    )


# ---------------------------------------------------------------------------
# Movimientos
# ---------------------------------------------------------------------------
class TipoMovimiento(StrEnum):
    cargo = "cargo"
    abono = "abono"


class EstadoMovimiento(StrEnum):
    borrador = "borrador"
    aprobado = "aprobado"
    anulado = "anulado"


# ---------------------------------------------------------------------------
# Eventos del panel
# ---------------------------------------------------------------------------
class TipoEvento(StrEnum):
    mensaje_recibido = "mensaje_recibido"
    transcripcion = "transcripcion"
    intencion = "intencion"
    extraccion = "extraccion"
    completado_con_historial = "completado_con_historial"
    calculo = "calculo"
    borrador = "borrador"
    aprobacion = "aprobacion"
    consulta = "consulta"
    respuesta = "respuesta"
    recordatorio_programado = "recordatorio_programado"
    recordatorio_enviado = "recordatorio_enviado"
    error = "error"


class EventoPublico(BaseModel):
    """Lo que devuelve GET /api/eventos. El panel sólo lee esto."""

    id: int
    negocio_id: int | None
    tipo: TipoEvento
    datos: dict
    creado_en: datetime


# ---------------------------------------------------------------------------
# Mensajes de canal (WhatsApp, Telegram): lo único que el resto del código ve
# ---------------------------------------------------------------------------
class TipoMensaje(StrEnum):
    texto = "texto"
    audio = "audio"
    boton = "boton"


class MensajeEntrante(BaseModel):
    canal: str  # "whatsapp" | "telegram"
    telefono: str  # identificador del usuario en el canal; es su cuenta
    tipo: TipoMensaje
    texto: str | None = None
    audio_id: str | None = None  # id del medio en el canal, para descargarlo
    boton_id: str | None = None  # p. ej. "guardar:123", "corregir:123"
    nombre_perfil: str | None = None
    recibido_en: datetime


class Boton(BaseModel):
    id: str = Field(max_length=256)
    titulo: str = Field(max_length=20, description="WhatsApp corta títulos de botón a 20.")
