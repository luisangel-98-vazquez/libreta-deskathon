from collections.abc import Iterator
from datetime import UTC, date, datetime

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, create_engine, select

from app.contratos import EstadoMovimiento, TipoMovimiento
from app.db import Cliente, Movimiento, Negocio, crear_tablas
from app.libreta import consultas


@pytest.fixture
def s() -> Iterator[Session]:
    motor = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    crear_tablas(motor)
    with Session(motor) as sesion:
        yield sesion


def _negocio(s: Session, telefono: str = "5215550000001") -> int:
    n = Negocio(telefono=telefono, nombre="Tiendita")
    s.add(n)
    s.commit()
    s.refresh(n)
    return n.id


@pytest.fixture
def negocio(s: Session) -> int:
    return _negocio(s)


def _cliente(s: Session, negocio_id: int, nombre: str) -> int:
    c = Cliente(negocio_id=negocio_id, nombre=nombre)
    s.add(c)
    s.commit()
    s.refresh(c)
    return c.id


def _mov(
    s,
    negocio_id,
    cliente_id,
    tipo,
    centavos,
    dia=1,
    estado=EstadoMovimiento.aprobado,
    detalle=None,
):
    s.add(
        Movimiento(
            negocio_id=negocio_id,
            cliente_id=cliente_id,
            tipo=tipo,
            total_centavos=centavos,
            estado=estado,
            detalle_json=detalle or {},
            creado_en=datetime(2026, 12, dia, 10, tzinfo=UTC),
        )
    )
    s.commit()


CARGO, ABONO = TipoMovimiento.cargo, TipoMovimiento.abono


# --- saldo_cliente -----------------------------------------------------------------------------
def test_saldo_cliente_con_movimientos_recientes_primero(s, negocio):
    pepe = _cliente(s, negocio, "Don Pepe")
    _mov(s, negocio, pepe, CARGO, 15000, dia=1)
    _mov(s, negocio, pepe, ABONO, 5600, dia=2)
    r = consultas.saldo_cliente(s, negocio, "pepe")
    assert r["cliente"] == "Don Pepe"
    assert r["saldo_centavos"] == 9400
    assert r["saldo"] == "$94"
    assert [m["tipo"] for m in r["movimientos"]] == ["abono", "cargo"]
    assert r["movimientos"][0] == {
        "fecha": "2026-12-02",
        "tipo": "abono",
        "total_centavos": 5600,
        "total": "$56",
    }


def test_saldo_cliente_limita_a_cinco(s, negocio):
    c = _cliente(s, negocio, "Lupe")
    for d in range(1, 8):
        _mov(s, negocio, c, CARGO, 100, dia=d)
    assert len(consultas.saldo_cliente(s, negocio, "Lupe")["movimientos"]) == 5


def test_saldo_cliente_ignora_borradores_y_anulados(s, negocio):
    c = _cliente(s, negocio, "Lupe")
    _mov(s, negocio, c, CARGO, 1000)
    _mov(s, negocio, c, CARGO, 9999, estado=EstadoMovimiento.borrador)
    _mov(s, negocio, c, CARGO, 8888, estado=EstadoMovimiento.anulado)
    r = consultas.saldo_cliente(s, negocio, "Lupe")
    assert r["saldo_centavos"] == 1000
    assert len(r["movimientos"]) == 1


def test_saldo_cliente_ambiguo_no_adivina(s, negocio):
    _cliente(s, negocio, "Pepe Ruiz")
    _cliente(s, negocio, "Pepe López")
    r = consultas.saldo_cliente(s, negocio, "Pepe")
    assert sorted(r["ambiguo"]) == ["Pepe López", "Pepe Ruiz"]
    assert "saldo_centavos" not in r


def test_saldo_cliente_inexistente_no_lo_crea(s, negocio):
    assert consultas.saldo_cliente(s, negocio, "Nadie") == {"no_encontrado": "Nadie"}
    assert s.exec(select(Cliente)).all() == []


def test_saldo_cliente_en_cero(s, negocio):
    c = _cliente(s, negocio, "Lupe")
    _mov(s, negocio, c, CARGO, 1000)
    _mov(s, negocio, c, ABONO, 1000)
    r = consultas.saldo_cliente(s, negocio, "Lupe")
    assert (r["saldo_centavos"], r["saldo"]) == (0, "$0")


def test_saldo_cliente_abono_mayor_al_saldo_queda_a_favor(s, negocio):
    c = _cliente(s, negocio, "Lupe")
    _mov(s, negocio, c, CARGO, 1000)
    _mov(s, negocio, c, ABONO, 1500)
    r = consultas.saldo_cliente(s, negocio, "Lupe")
    assert (r["saldo_centavos"], r["saldo"]) == (-500, "-$5")


def test_saldo_cliente_aislado_por_negocio(s, negocio):
    otro = _negocio(s, "5215550000002")
    c = _cliente(s, otro, "Lupe")
    _mov(s, otro, c, CARGO, 1000)
    assert consultas.saldo_cliente(s, negocio, "Lupe") == {"no_encontrado": "Lupe"}


# --- deudores ----------------------------------------------------------------------------------
def test_deudores_de_mayor_a_menor_y_sin_saldo_cero_ni_a_favor(s, negocio):
    a = _cliente(s, negocio, "Ana")
    b = _cliente(s, negocio, "Beto")
    c = _cliente(s, negocio, "Cata")
    d = _cliente(s, negocio, "Dani")
    _mov(s, negocio, a, CARGO, 2000, dia=3)
    _mov(s, negocio, b, CARGO, 9000, dia=2)
    _mov(s, negocio, c, CARGO, 500)
    _mov(s, negocio, c, ABONO, 500)
    _mov(s, negocio, d, ABONO, 500)
    r = consultas.deudores(s, negocio, hoy=date(2026, 12, 10))
    assert [f["cliente"] for f in r] == ["Beto", "Ana"]
    assert r[0] == {
        "cliente": "Beto",
        "saldo_centavos": 9000,
        "saldo": "$90",
        "desde": "2026-12-02",
    }


def test_deudores_vacio(s, negocio):
    assert consultas.deudores(s, negocio) == []


def test_deudores_desde_reinicia_tras_saldar(s, negocio):
    c = _cliente(s, negocio, "Ana")
    _mov(s, negocio, c, CARGO, 1000, dia=1)
    _mov(s, negocio, c, ABONO, 1000, dia=2)
    _mov(s, negocio, c, CARGO, 300, dia=5)
    assert consultas.deudores(s, negocio)[0]["desde"] == "2026-12-05"


def test_deudores_min_dias(s, negocio):
    viejo = _cliente(s, negocio, "Viejo")
    nuevo = _cliente(s, negocio, "Nuevo")
    _mov(s, negocio, viejo, CARGO, 1000, dia=1)
    _mov(s, negocio, nuevo, CARGO, 2000, dia=9)
    hoy = date(2026, 12, 10)
    assert [f["cliente"] for f in consultas.deudores(s, negocio, 7, hoy)] == ["Viejo"]
    assert [f["cliente"] for f in consultas.deudores(s, negocio, 1, hoy)] == ["Nuevo", "Viejo"]
    assert consultas.deudores(s, negocio, 30, hoy) == []


def test_deudores_ignora_borradores(s, negocio):
    c = _cliente(s, negocio, "Ana")
    _mov(s, negocio, c, CARGO, 1000, estado=EstadoMovimiento.borrador)
    assert consultas.deudores(s, negocio) == []


# --- movimientos_cliente ----------------------------------------------------------------------
def test_movimientos_cliente_con_detalle_y_limite(s, negocio):
    c = _cliente(s, negocio, "Lupe")
    detalle = {"conceptos": [{"descripcion": "pan", "cantidad": 2}, {"descripcion": "leche"}]}
    _mov(s, negocio, c, CARGO, 4450, dia=1, detalle=detalle)
    _mov(s, negocio, c, ABONO, 1000, dia=2)
    _mov(s, negocio, c, CARGO, 100, dia=3, estado=EstadoMovimiento.borrador)
    r = consultas.movimientos_cliente(s, negocio, "Lupe")
    assert [m["tipo"] for m in r] == ["abono", "cargo"]
    assert r[1]["detalle"] == "2 pan, 1 leche"
    assert r[1]["total"] == "$44.50"
    assert r[0]["detalle"] == ""
    assert len(consultas.movimientos_cliente(s, negocio, "Lupe", limite=1)) == 1
    assert consultas.movimientos_cliente(s, negocio, "Lupe", limite=0) == []


def test_movimientos_cliente_ambiguo_e_inexistente(s, negocio):
    _cliente(s, negocio, "Pepe Ruiz")
    _cliente(s, negocio, "Pepe López")
    assert "ambiguo" in consultas.movimientos_cliente(s, negocio, "Pepe")
    assert consultas.movimientos_cliente(s, negocio, "Nadie") == []
    assert len(s.exec(select(Cliente)).all()) == 2


# --- total_por_cobrar -------------------------------------------------------------------------
def test_total_por_cobrar_suma_solo_deudas(s, negocio):
    a = _cliente(s, negocio, "Ana")
    b = _cliente(s, negocio, "Beto")
    c = _cliente(s, negocio, "Cata")
    _mov(s, negocio, a, CARGO, 100000)
    _mov(s, negocio, b, CARGO, 24000)
    _mov(s, negocio, c, ABONO, 5000)  # a favor: no resta
    r = consultas.total_por_cobrar(s, negocio)
    assert r == {"total_centavos": 124000, "total": "$1,240", "clientes": 2}


def test_total_por_cobrar_sin_deudas(s, negocio):
    assert consultas.total_por_cobrar(s, negocio) == {
        "total_centavos": 0,
        "total": "$0",
        "clientes": 0,
    }
