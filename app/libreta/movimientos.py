"""Ciclo de vida de un movimiento (LIB-03, LIB-07).

borrador --Guardar--> aprobado --Corregir--> (se anula y se crea un borrador nuevo)
Nada se guarda como aprobado sin el toque de Guardar del dueño.

Uso desde el orquestador (cargo o abono):

1. `completar.completar_precios` → evento `completado_con_historial` (`completar.datos_completado`).
2. `datos_calculo(extraccion)` → evento `calculo`. Puede lanzar `contador.PrecioFaltante`
   (hacer la única pregunta) o `MontoFaltante`.
3. `crear_borrador` → registra él mismo el evento `borrador`.
4. Botón Guardar: `aprobar` → registra `aprobacion` y, si hay fecha de pago,
   `recordatorio_programado`.

Errores (todos antes de escribir nada en la base):
- `ClienteAmbiguo(nombres)`: varios clientes parecidos; el dueño elige y se vuelve a llamar con
  el nombre elegido.
- `ClienteFaltante`: la nota no dice de quién es.
- `contador.PrecioFaltante`: un concepto sin precio ni historial.
- `MontoFaltante`: abono sin monto, o cargo sin conceptos ni monto.
- `IntencionNoRegistrable`: la intención no es cargo ni abono.
- `MovimientoNoEncontrado`: no existe o es de otro negocio.
- `MovimientoNoAprobable`: está anulado.
"""

from __future__ import annotations

from sqlmodel import Session, select

from app import contador, eventos
from app.contratos import EstadoMovimiento, Extraccion, Intencion, TipoEvento, TipoMovimiento
from app.db import Cliente, Movimiento, Recordatorio
from app.libreta import completar
from app.libreta.clientes import buscar_o_crear

_TIPO_POR_INTENCION = {
    Intencion.registrar_cargo: TipoMovimiento.cargo,
    Intencion.registrar_abono: TipoMovimiento.abono,
}


# ---------------------------------------------------------------------------
# Errores
# ---------------------------------------------------------------------------
class ClienteAmbiguo(Exception):
    """Varios clientes se parecen a lo dicho. No se crea nada; el dueño elige de `nombres`."""

    def __init__(self, nombres: list[str]):
        self.nombres = list(nombres)
        super().__init__(f"Cliente ambiguo: {', '.join(self.nombres)}")


class ClienteFaltante(ValueError):
    """La nota no dice el nombre ni una referencia del cliente."""


class MontoFaltante(ValueError):
    """Un abono sin monto, o un cargo sin conceptos ni monto dicho."""


class IntencionNoRegistrable(ValueError):
    """Sólo `registrar_cargo` y `registrar_abono` crean movimientos."""


class MovimientoNoEncontrado(LookupError):
    """El movimiento no existe o pertenece a otro negocio (no se distingue a propósito)."""


class MovimientoNoAprobable(ValueError):
    """El movimiento está anulado; no se puede aprobar."""


# ---------------------------------------------------------------------------
# Funciones puras
# ---------------------------------------------------------------------------
def tipo_de(extraccion: Extraccion) -> TipoMovimiento:
    """cargo o abono según la intención; cualquier otra lanza `IntencionNoRegistrable`."""
    try:
        return _TIPO_POR_INTENCION[extraccion.intencion]
    except KeyError:
        raise IntencionNoRegistrable(
            f"La intención {extraccion.intencion.value!r} no registra movimientos"
        ) from None


def calcular_total(extraccion: Extraccion) -> int:
    """Total en centavos del movimiento que saldría de esta extracción (ya completada).

    - Cargo con conceptos: `contador.total_conceptos` (manda la suma del código, no lo dicho).
      Lanza `contador.PrecioFaltante` si a un concepto le falta precio.
    - Cargo sin conceptos ("me quedó a deber 200"): el monto dicho.
    - Abono: el monto dicho.
    Sin monto donde hace falta, o monto en cero, lanza `MontoFaltante`.
    """
    tipo = tipo_de(extraccion)
    if tipo == TipoMovimiento.cargo and extraccion.conceptos:
        return contador.total_conceptos(extraccion.conceptos)
    monto = extraccion.monto_mencionado_centavos
    if not monto:
        que = "el abono" if tipo == TipoMovimiento.abono else "el cargo"
        raise MontoFaltante(f"Falta el monto de {que}")
    return monto


def datos_calculo(extraccion: Extraccion) -> dict:
    """`datos` del evento `calculo`: {total_centavos, total, diferencia_centavos}.

    `diferencia_centavos` = dicho − calculado (None si no se dijo un total).
    Lanza lo mismo que `calcular_total`.
    """
    total = calcular_total(extraccion)
    return {
        "total_centavos": total,
        "total": contador.formato_pesos(total),
        "diferencia_centavos": contador.diferencia(extraccion.monto_mencionado_centavos, total),
    }


# ---------------------------------------------------------------------------
# Consultas
# ---------------------------------------------------------------------------
def saldo_de_cliente(s: Session, negocio_id: int, cliente_id: int) -> int:
    """Saldo del cliente en centavos con `contador.saldo` (borradores y anulados no cuentan)."""
    filas = s.exec(
        select(Movimiento).where(
            Movimiento.negocio_id == negocio_id, Movimiento.cliente_id == cliente_id
        )
    ).all()
    return contador.saldo(
        contador.MovimientoSimple(tipo=m.tipo, total_centavos=m.total_centavos, estado=m.estado)
        for m in filas
    )


# ---------------------------------------------------------------------------
# Ciclo de vida
# ---------------------------------------------------------------------------
def crear_borrador(s: Session, negocio_id: int, extraccion: Extraccion) -> Movimiento:
    """Busca o crea el cliente, calcula el total con contador.py y guarda en estado borrador.

    `extraccion` debe venir ya completada (`completar.completar_precios`); se guarda tal cual en
    `detalle_json`. Registra el evento `borrador`. Ver los errores en el docstring del módulo:
    todos se lanzan antes de crear cliente o movimiento.
    """
    tipo = tipo_de(extraccion)
    total = calcular_total(extraccion)

    try:
        resultado = buscar_o_crear(
            s, negocio_id, extraccion.cliente.nombre, extraccion.cliente.referencia
        )
    except ValueError as e:
        raise ClienteFaltante("La nota no dice de qué cliente es") from e
    if resultado.ambiguos:
        raise ClienteAmbiguo(resultado.ambiguos)
    cliente = resultado.cliente

    movimiento = Movimiento(
        negocio_id=negocio_id,
        cliente_id=cliente.id,
        tipo=tipo,
        total_centavos=total,
        detalle_json=extraccion.model_dump(mode="json"),
        estado=EstadoMovimiento.borrador,
        fecha_pago=extraccion.fecha_pago,
    )
    s.add(movimiento)
    s.commit()
    s.refresh(movimiento)

    eventos.registrar(
        s,
        TipoEvento.borrador,
        {
            "movimiento_id": movimiento.id,
            "cliente": cliente.nombre,
            "tipo": tipo.value,
            "total": contador.formato_pesos(total),
            "fecha_pago": movimiento.fecha_pago.isoformat() if movimiento.fecha_pago else None,
        },
        negocio_id=negocio_id,
    )
    s.refresh(movimiento)
    return movimiento


def _programar_recordatorio(s: Session, movimiento: Movimiento) -> None:
    """Un recordatorio pendiente por cliente y fecha; si ya existe, no se duplica."""
    existente = s.exec(
        select(Recordatorio).where(
            Recordatorio.negocio_id == movimiento.negocio_id,
            Recordatorio.cliente_id == movimiento.cliente_id,
            Recordatorio.fecha == movimiento.fecha_pago,
            Recordatorio.estado == "pendiente",
        )
    ).first()
    if existente is None:
        s.add(
            Recordatorio(
                negocio_id=movimiento.negocio_id,
                cliente_id=movimiento.cliente_id,
                fecha=movimiento.fecha_pago,
                estado="pendiente",
            )
        )


def aprobar(s: Session, movimiento_id: int, negocio_id: int) -> Movimiento:
    """Pasa a aprobado; si tiene fecha_pago, programa recordatorio (LIB-06).

    - Ya aprobado: lo devuelve sin repetir efectos ni eventos (Guardar dos veces es inofensivo).
    - Anulado: `MovimientoNoAprobable`. Inexistente o de otro negocio: `MovimientoNoEncontrado`.
    - En un cargo, los precios dichos pasan al catálogo (`completar.recordar_precios`).
    Registra `aprobacion` (con el saldo nuevo del cliente) y, si hay fecha de pago,
    `recordatorio_programado`.
    """
    movimiento = s.get(Movimiento, movimiento_id)
    if movimiento is None or movimiento.negocio_id != negocio_id:
        raise MovimientoNoEncontrado(f"No hay movimiento {movimiento_id} en este negocio")
    if movimiento.estado == EstadoMovimiento.aprobado:
        return movimiento
    if movimiento.estado != EstadoMovimiento.borrador:
        raise MovimientoNoAprobable(f"El movimiento {movimiento_id} está {movimiento.estado}")

    # Se valida antes de cambiar nada: un detalle roto no deja el movimiento a medias.
    extraccion = (
        Extraccion.model_validate(movimiento.detalle_json)
        if movimiento.tipo == TipoMovimiento.cargo and movimiento.detalle_json
        else None
    )
    movimiento.estado = EstadoMovimiento.aprobado
    s.add(movimiento)
    if movimiento.fecha_pago is not None:
        _programar_recordatorio(s, movimiento)
    if extraccion is not None:
        completar.recordar_precios(extraccion, negocio_id, s)
    s.commit()
    s.refresh(movimiento)

    cliente = s.get(Cliente, movimiento.cliente_id)
    saldo = saldo_de_cliente(s, negocio_id, movimiento.cliente_id)
    eventos.registrar(
        s,
        TipoEvento.aprobacion,
        {
            "movimiento_id": movimiento.id,
            "cliente": cliente.nombre,
            "saldo_centavos": saldo,
            "saldo": contador.formato_pesos(saldo),
        },
        negocio_id=negocio_id,
    )
    if movimiento.fecha_pago is not None:
        eventos.registrar(
            s,
            TipoEvento.recordatorio_programado,
            {"cliente": cliente.nombre, "fecha": movimiento.fecha_pago.isoformat()},
            negocio_id=negocio_id,
        )
    s.refresh(movimiento)
    return movimiento


def corregir(s: Session, movimiento_id: int, negocio_id: int, extraccion: Extraccion) -> Movimiento:
    """Anula el movimiento y crea un borrador nuevo con la corrección."""
    raise NotImplementedError("LIB-07")
