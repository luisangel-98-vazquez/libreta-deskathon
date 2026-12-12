"""Herramientas que usa Memoria (LIB-05). Son las ÚNICAS fuentes de números para responder.

Cada función devuelve datos planos (dict/list) con montos en centavos y ya formateados
con `contador.formato_pesos`, para que el LLM sólo los copie. Sólo leen: nunca crean clientes
ni movimientos. Sólo cuentan movimientos aprobados (borradores y anulados no existen aún para
las cuentas). Las fechas van como texto ISO (`"2026-12-14"`).
"""

from __future__ import annotations

from datetime import date

from sqlmodel import Session, select

from app import contador
from app.contratos import EstadoMovimiento, TipoMovimiento
from app.db import Cliente, Movimiento
from app.libreta import clientes as clientes_lib
from app.libreta import movimientos


def _simple(m: Movimiento) -> contador.MovimientoSimple:
    return contador.MovimientoSimple(tipo=m.tipo, total_centavos=m.total_centavos, estado=m.estado)


def _aprobados(s: Session, negocio_id: int, cliente_id: int) -> list[Movimiento]:
    """Movimientos aprobados del cliente, del más viejo al más nuevo."""
    return list(
        s.exec(
            select(Movimiento)
            .where(
                Movimiento.negocio_id == negocio_id,
                Movimiento.cliente_id == cliente_id,
                Movimiento.estado == EstadoMovimiento.aprobado,
            )
            .order_by(Movimiento.creado_en, Movimiento.id)
        ).all()
    )


def _resumen(m: Movimiento) -> dict:
    return {
        "fecha": m.creado_en.date().isoformat(),
        "tipo": m.tipo.value,
        "total_centavos": m.total_centavos,
        "total": contador.formato_pesos(m.total_centavos),
    }


def _detalle(m: Movimiento) -> str:
    """Texto corto de lo que se llevó: '2 pan, 1 leche'; vacío si no hay conceptos."""
    conceptos = (m.detalle_json or {}).get("conceptos") or []
    return ", ".join(
        f"{c.get('cantidad', 1)} {c.get('descripcion', '')}".strip() for c in conceptos
    )


def _desde(movs: list[Movimiento]) -> date | None:
    """Fecha del primer movimiento aprobado después de la última vez que el saldo fue <= 0."""
    inicio: Movimiento | None = None
    for i, m in enumerate(movs):
        if contador.saldo(_simple(x) for x in movs[:i]) <= 0:
            inicio = m
    return inicio.creado_en.date() if inicio else None


def saldo_cliente(s: Session, negocio_id: int, nombre: str) -> dict:
    """Cuánto debe un cliente y sus últimos 5 movimientos aprobados (el más reciente primero).

    Úsala para "¿cuánto me debe Pepe?". Devuelve
    `{cliente, saldo_centavos, saldo, movimientos: [{fecha, tipo, total_centavos, total}]}`.
    Si el nombre se parece a varios clientes devuelve `{ambiguo: [nombres]}`: pregunta cuál y no
    adivines. Si no existe ese cliente devuelve `{no_encontrado: nombre}`. Copia los montos tal
    cual vienen; no calcules nada.
    """
    r = clientes_lib.buscar(s, negocio_id, nombre)
    if r.ambiguos:
        return {"ambiguo": r.ambiguos}
    if r.cliente is None:
        return {"no_encontrado": nombre}
    c = r.cliente
    saldo = movimientos.saldo_de_cliente(s, negocio_id, c.id)
    ultimos = _aprobados(s, negocio_id, c.id)[::-1][:5]
    return {
        "cliente": c.nombre,
        "saldo_centavos": saldo,
        "saldo": contador.formato_pesos(saldo),
        "movimientos": [_resumen(m) for m in ultimos],
    }


def _saldos(s: Session, negocio_id: int) -> list[tuple[Cliente, int, list[Movimiento]]]:
    """(cliente, saldo, movimientos aprobados) de cada cliente con saldo mayor a cero."""
    salida = []
    for c in s.exec(select(Cliente).where(Cliente.negocio_id == negocio_id)).all():
        movs = _aprobados(s, negocio_id, c.id)
        saldo = contador.saldo(_simple(m) for m in movs)
        if saldo > 0:
            salida.append((c, saldo, movs))
    return salida


def deudores(
    s: Session, negocio_id: int, min_dias: int | None = None, hoy: date | None = None
) -> list[dict]:
    """Quiénes deben, del que más debe al que menos: "¿quién me debe?".

    Devuelve `[{cliente, saldo_centavos, saldo, desde}]`; `desde` es la fecha desde que
    debe (ISO). Sólo clientes con saldo mayor a cero (saldo en cero no aparece). Con
    `min_dias` sólo salen deudas de al menos esos días de antigüedad, contados contra `hoy`
    (fecha de hoy; si no se da, la del sistema).
    """
    hoy = hoy or date.today()
    filas = []
    for c, saldo, movs in _saldos(s, negocio_id):
        desde = _desde(movs)
        if min_dias is not None and (desde is None or (hoy - desde).days < min_dias):
            continue
        filas.append(
            {
                "cliente": c.nombre,
                "saldo_centavos": saldo,
                "saldo": contador.formato_pesos(saldo),
                "desde": desde.isoformat() if desde else None,
            }
        )
    filas.sort(key=lambda f: (-f["saldo_centavos"], f["cliente"]))
    return filas


def movimientos_cliente(
    s: Session, negocio_id: int, nombre: str, limite: int = 10
) -> list[dict] | dict:
    """Historial de un cliente: "¿qué se ha llevado Pepe?". Más reciente primero.

    Devuelve hasta `limite` movimientos aprobados `[{fecha, tipo, detalle, total_centavos,
    total}]` (`detalle` = "2 pan, 1 leche", vacío si no hay conceptos). Si el nombre es
    ambiguo devuelve `{ambiguo: [nombres]}`; si no existe, `[]`.
    """
    r = clientes_lib.buscar(s, negocio_id, nombre)
    if r.ambiguos:
        return {"ambiguo": r.ambiguos}
    if r.cliente is None or limite <= 0:
        return []
    return [
        {**_resumen(m), "detalle": _detalle(m)}
        for m in _aprobados(s, negocio_id, r.cliente.id)[::-1][:limite]
    ]


def total_por_cobrar(s: Session, negocio_id: int) -> dict:
    """Cuánto le deben en total al negocio: "¿cuánto tengo por cobrar?".

    Devuelve `{total_centavos, total, clientes}`; suma sólo los saldos mayores a cero y
    `clientes` es cuántos deben.
    """
    saldos = _saldos(s, negocio_id)
    total = contador.saldo(
        contador.MovimientoSimple(tipo=TipoMovimiento.cargo, total_centavos=saldo)
        for _, saldo, _ in saldos
    )
    return {
        "total_centavos": total,
        "total": contador.formato_pesos(total),
        "clientes": len(saldos),
    }
