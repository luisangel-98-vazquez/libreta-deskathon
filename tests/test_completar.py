from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, create_engine, select

from app.contratos import Cliente, Concepto, Extraccion, Intencion
from app.db import Negocio, Precio, crear_tablas
from app.libreta.completar import (
    completar_precios,
    datos_completado,
    normalizar_concepto,
    recordar_precios,
)


@pytest.fixture
def s() -> Iterator[Session]:
    motor = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    crear_tablas(motor)
    with Session(motor) as sesion:
        yield sesion


def _negocio(s: Session, telefono: str = "5215550000001") -> int:
    n = Negocio(telefono=telefono, nombre="Tiendita Lupita")
    s.add(n)
    s.commit()
    s.refresh(n)
    return n.id


@pytest.fixture
def negocio(s: Session) -> int:
    return _negocio(s)


def _precio(s: Session, negocio_id: int, concepto: str, centavos: int) -> Precio:
    p = Precio(negocio_id=negocio_id, concepto=concepto, precio_centavos=centavos)
    s.add(p)
    s.commit()
    s.refresh(p)
    return p


def _precios(s: Session, negocio_id: int) -> dict[str, int]:
    filas = s.exec(select(Precio).where(Precio.negocio_id == negocio_id)).all()
    return {p.concepto: p.precio_centavos for p in filas}


def _cargo(*conceptos: Concepto) -> Extraccion:
    return Extraccion(
        intencion=Intencion.registrar_cargo,
        cliente=Cliente(nombre="Don Pepe"),
        conceptos=list(conceptos),
    )


# --- normalizar_concepto ---------------------------------------------------------------------
def test_normalizar_concepto():
    assert normalizar_concepto("Coca-Cola 600 ml") == "coca cola 600 ml"
    assert normalizar_concepto("COCA COLA  600ML") == "coca cola 600 ml"
    assert normalizar_concepto("Pán dulce") == "pan dulce"
    assert normalizar_concepto("tornillo3x4") == "tornillo 3 x 4"
    assert normalizar_concepto(None) == ""


# --- completar_precios -----------------------------------------------------------------------
def test_catalogo_vacio_queda_none(s, negocio):
    ext = _cargo(Concepto(descripcion="Coca-Cola 600 ml", cantidad=2))
    completada = completar_precios(ext, negocio, s)
    assert completada.conceptos[0].precio_unitario_centavos is None
    assert completada.conceptos[0].precio_sugerido is False
    assert datos_completado(completada) == {"sugeridos": []}


def test_con_precio_en_catalogo_sugiere(s, negocio):
    _precio(s, negocio, "coca-cola 600 ml", 1800)
    ext = _cargo(Concepto(descripcion="Coca Cola 600ml", cantidad=2))
    completada = completar_precios(ext, negocio, s)
    assert completada.conceptos[0].precio_unitario_centavos == 1800
    assert completada.conceptos[0].precio_sugerido is True


def test_devuelve_copia_sin_tocar_la_original(s, negocio):
    _precio(s, negocio, "coca cola 600 ml", 1800)
    ext = _cargo(Concepto(descripcion="Coca-Cola 600 ml"))
    completada = completar_precios(ext, negocio, s)
    assert completada is not ext
    assert ext.conceptos[0].precio_unitario_centavos is None
    assert ext.conceptos[0].precio_sugerido is False


def test_precio_dicho_no_se_pisa(s, negocio):
    _precio(s, negocio, "pan", 700)
    ext = _cargo(Concepto(descripcion="pan", precio_unitario_centavos=800))
    completada = completar_precios(ext, negocio, s)
    assert completada.conceptos[0].precio_unitario_centavos == 800
    assert completada.conceptos[0].precio_sugerido is False


def test_precio_dicho_en_cero_no_se_pisa(s, negocio):
    _precio(s, negocio, "pan", 700)
    ext = _cargo(Concepto(descripcion="pan", precio_unitario_centavos=0))
    assert completar_precios(ext, negocio, s).conceptos[0].precio_unitario_centavos == 0


def test_sin_coincidencia_aproximada(s, negocio):
    _precio(s, negocio, "coca cola 600 ml", 1800)
    ext = _cargo(Concepto(descripcion="Coca"))
    assert completar_precios(ext, negocio, s).conceptos[0].precio_unitario_centavos is None


def test_catalogo_de_otro_negocio_no_cuenta(s, negocio):
    otro = _negocio(s, "5215550000002")
    _precio(s, otro, "coca cola 600 ml", 2000)
    ext = _cargo(Concepto(descripcion="Coca-Cola 600 ml"))
    assert completar_precios(ext, negocio, s).conceptos[0].precio_unitario_centavos is None


def test_filas_repetidas_gana_la_mas_reciente(s, negocio):
    _precio(s, negocio, "Coca-Cola 600 ml", 1700)
    _precio(s, negocio, "coca cola 600 ml", 1800)
    ext = _cargo(Concepto(descripcion="Coca-Cola 600 ml"))
    assert completar_precios(ext, negocio, s).conceptos[0].precio_unitario_centavos == 1800


def test_demo_coca_sugerida_y_pan_dicho(s, negocio):
    from app import contador

    _precio(s, negocio, "coca cola 600 ml", 1800)
    ext = _cargo(
        Concepto(descripcion="Coca-Cola 600 ml", cantidad=2),
        Concepto(descripcion="pan", precio_unitario_centavos=800),
    )
    completada = completar_precios(ext, negocio, s)
    assert [c.precio_sugerido for c in completada.conceptos] == [True, False]
    assert contador.total_conceptos(completada.conceptos) == 4400
    assert datos_completado(completada) == {
        "sugeridos": [{"descripcion": "Coca-Cola 600 ml", "precio_centavos": 1800, "precio": "$18"}]
    }


def test_mezcla_conocido_y_nuevo(s, negocio):
    _precio(s, negocio, "pan", 800)
    ext = _cargo(Concepto(descripcion="Pan"), Concepto(descripcion="Gansito"))
    completada = completar_precios(ext, negocio, s)
    assert completada.conceptos[0].precio_unitario_centavos == 800
    assert completada.conceptos[1].precio_unitario_centavos is None
    assert [d["descripcion"] for d in datos_completado(completada)["sugeridos"]] == ["Pan"]


def test_sin_conceptos(s, negocio):
    ext = Extraccion(intencion=Intencion.registrar_abono, monto_mencionado_centavos=5000)
    assert completar_precios(ext, negocio, s) == ext


# --- recordar_precios ------------------------------------------------------------------------
def test_recordar_guarda_solo_los_dichos(s, negocio):
    ext = _cargo(
        Concepto(
            descripcion="Coca-Cola 600 ml", precio_unitario_centavos=1800, precio_sugerido=True
        ),
        Concepto(descripcion="Pan", precio_unitario_centavos=800),
        Concepto(descripcion="Gansito"),
    )
    recordar_precios(ext, negocio, s)
    assert _precios(s, negocio) == {"pan": 800}


def test_recordar_crea_normalizado(s, negocio):
    recordar_precios(
        _cargo(Concepto(descripcion="Coca-Cola 600ml", precio_unitario_centavos=1800)), negocio, s
    )
    assert _precios(s, negocio) == {"coca cola 600 ml": 1800}
    completada = completar_precios(_cargo(Concepto(descripcion="coca cola 600 ml")), negocio, s)
    assert completada.conceptos[0].precio_unitario_centavos == 1800


def test_recordar_actualiza_precio_y_fecha(s, negocio):
    viejo = _precio(s, negocio, "Pan", 700)
    viejo.actualizado_en = datetime(2026, 1, 1, tzinfo=UTC)
    s.add(viejo)
    s.commit()

    recordar_precios(_cargo(Concepto(descripcion="pan", precio_unitario_centavos=900)), negocio, s)

    filas = s.exec(select(Precio).where(Precio.negocio_id == negocio)).all()
    assert len(filas) == 1
    assert filas[0].id == viejo.id
    assert filas[0].precio_centavos == 900
    assert filas[0].concepto == "pan"
    assert filas[0].actualizado_en > datetime(2026, 1, 1, tzinfo=UTC)


def test_recordar_repetido_gana_el_ultimo(s, negocio):
    ext = _cargo(
        Concepto(descripcion="pan", precio_unitario_centavos=800),
        Concepto(descripcion="Pan", precio_unitario_centavos=900),
    )
    recordar_precios(ext, negocio, s)
    assert _precios(s, negocio) == {"pan": 900}


def test_recordar_no_guarda_cero(s, negocio):
    _precio(s, negocio, "pan", 800)
    recordar_precios(_cargo(Concepto(descripcion="pan", precio_unitario_centavos=0)), negocio, s)
    assert _precios(s, negocio) == {"pan": 800}


def test_recordar_no_toca_otro_negocio(s, negocio):
    otro = _negocio(s, "5215550000002")
    _precio(s, otro, "pan", 700)
    recordar_precios(_cargo(Concepto(descripcion="pan", precio_unitario_centavos=900)), negocio, s)
    assert _precios(s, otro) == {"pan": 700}
    assert _precios(s, negocio) == {"pan": 900}
