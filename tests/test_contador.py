import pytest

from app.contador import (
    MovimientoSimple,
    PrecioFaltante,
    diferencia,
    formato_pesos,
    saldo,
    total_conceptos,
)
from app.contratos import Concepto, EstadoMovimiento, TipoMovimiento


def test_total_suma_cantidad_por_precio():
    conceptos = [
        Concepto(descripcion="Coca-Cola 600 ml", cantidad=2, precio_unitario_centavos=1800),
        Concepto(descripcion="pan", cantidad=1, precio_unitario_centavos=800),
    ]
    assert total_conceptos(conceptos) == 4400


def test_total_sin_precio_avisa_que_falta():
    conceptos = [Concepto(descripcion="Sabritas", cantidad=1)]
    with pytest.raises(PrecioFaltante) as e:
        total_conceptos(conceptos)
    assert e.value.descripciones == ["Sabritas"]


def test_diferencia_entre_dicho_y_calculado():
    assert diferencia(None, 4400) is None
    assert diferencia(4500, 4400) == 100


def test_saldo_ignora_borradores_y_anulados():
    movimientos = [
        MovimientoSimple(TipoMovimiento.cargo, 4400),
        MovimientoSimple(TipoMovimiento.cargo, 5000),
        MovimientoSimple(TipoMovimiento.abono, 5000),
        MovimientoSimple(TipoMovimiento.cargo, 9999, EstadoMovimiento.borrador),
        MovimientoSimple(TipoMovimiento.cargo, 9999, EstadoMovimiento.anulado),
    ]
    assert saldo(movimientos) == 4400


@pytest.mark.parametrize(
    ("centavos", "texto"),
    [(4400, "$44"), (4450, "$44.50"), (124000, "$1,240"), (0, "$0"), (-500, "-$5")],
)
def test_formato_pesos(centavos, texto):
    assert formato_pesos(centavos) == texto
