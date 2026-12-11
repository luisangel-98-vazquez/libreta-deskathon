"""Contador: toda la aritmética del dinero. Sólo funciones puras, sin IA, sin base de datos.

Regla del proyecto: ningún LLM suma, resta ni redondea. Si necesitas un número, sale de aquí.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from app.contratos import Concepto, EstadoMovimiento, TipoMovimiento


class PrecioFaltante(ValueError):
    """Un concepto llegó sin precio. Hay que completarlo (catálogo) o preguntarlo una vez."""

    def __init__(self, descripciones: list[str]):
        self.descripciones = descripciones
        super().__init__(f"Sin precio: {', '.join(descripciones)}")


def total_conceptos(conceptos: Iterable[Concepto]) -> int:
    """Suma cantidad × precio de cada concepto, en centavos."""
    conceptos = list(conceptos)
    faltantes = [c.descripcion for c in conceptos if c.precio_unitario_centavos is None]
    if faltantes:
        raise PrecioFaltante(faltantes)
    return sum(c.cantidad * c.precio_unitario_centavos for c in conceptos)  # type: ignore[operator]


def diferencia(monto_mencionado: int | None, total_calculado: int) -> int | None:
    """Diferencia entre lo que dijo el usuario y lo que suma el código (dicho − calculado).

    None si no se mencionó un total. El borrador muestra la diferencia; manda la suma del código.
    """
    if monto_mencionado is None:
        return None
    return monto_mencionado - total_calculado


@dataclass(frozen=True)
class MovimientoSimple:
    """Lo mínimo para calcular saldos, sin depender de la base de datos."""

    tipo: TipoMovimiento
    total_centavos: int
    estado: EstadoMovimiento = EstadoMovimiento.aprobado


def saldo(movimientos: Iterable[MovimientoSimple]) -> int:
    """Cargos aprobados − abonos aprobados. Borradores y anulados no cuentan."""
    total = 0
    for m in movimientos:
        if m.estado != EstadoMovimiento.aprobado:
            continue
        if m.tipo == TipoMovimiento.cargo:
            total += m.total_centavos
        else:
            total -= m.total_centavos
    return total


def formato_pesos(centavos: int) -> str:
    """1240_00 → '$1,240'; 4450 → '$44.50'; -500 → '-$5'."""
    signo = "-" if centavos < 0 else ""
    centavos = abs(centavos)
    pesos, resto = divmod(centavos, 100)
    texto = f"{pesos:,}"
    if resto:
        texto += f".{resto:02d}"
    return f"{signo}${texto}"
