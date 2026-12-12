from collections.abc import Iterator
from datetime import date

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, create_engine, select

from app import contador
from app.contratos import (
    Cliente,
    Concepto,
    EstadoMovimiento,
    Extraccion,
    Intencion,
    TipoMovimiento,
)
from app.db import Cliente as ClienteDB
from app.db import Evento, Movimiento, Negocio, Precio, Recordatorio, crear_tablas
from app.libreta import completar
from app.libreta.movimientos import (
    ClienteAmbiguo,
    ClienteFaltante,
    IntencionNoRegistrable,
    MontoFaltante,
    MovimientoNoAprobable,
    MovimientoNoEncontrado,
    MovimientoYaAnulado,
    aprobar,
    calcular_total,
    corregir,
    crear_borrador,
    datos_calculo,
    saldo_de_cliente,
)

VIERNES = date(2026, 12, 18)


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


def _cliente(s: Session, negocio_id: int, nombre: str) -> ClienteDB:
    c = ClienteDB(negocio_id=negocio_id, nombre=nombre)
    s.add(c)
    s.commit()
    s.refresh(c)
    return c


def _cargo(
    *conceptos: Concepto,
    nombre: str | None = "Don Pepe",
    fecha_pago: date | None = None,
    monto: int | None = None,
) -> Extraccion:
    return Extraccion(
        intencion=Intencion.registrar_cargo,
        cliente=Cliente(nombre=nombre),
        conceptos=list(conceptos),
        monto_mencionado_centavos=monto,
        fecha_pago=fecha_pago,
        texto_original="nota de prueba",
    )


def _abono(monto: int | None, nombre: str = "Don Pepe") -> Extraccion:
    return Extraccion(
        intencion=Intencion.registrar_abono,
        cliente=Cliente(nombre=nombre),
        monto_mencionado_centavos=monto,
    )


def _eventos(s: Session, tipo: str | None = None) -> list[Evento]:
    consulta = select(Evento).order_by(Evento.id)
    if tipo:
        consulta = consulta.where(Evento.tipo == tipo)
    return list(s.exec(consulta).all())


def _cuantos(s: Session, modelo) -> int:
    return len(s.exec(select(modelo)).all())


def _pan(centavos: int = 800, cantidad: int = 1) -> Concepto:
    return Concepto(descripcion="pan", cantidad=cantidad, precio_unitario_centavos=centavos)


# --- funciones puras -------------------------------------------------------------------------
def test_calcular_total_cargo_suma_con_el_contador():
    ext = _cargo(_pan(800, 2), Concepto(descripcion="leche", precio_unitario_centavos=2850))
    assert calcular_total(ext) == 4450


def test_calcular_total_cargo_sin_conceptos_usa_el_monto_dicho():
    assert calcular_total(_cargo(monto=20000)) == 20000


def test_calcular_total_cargo_sin_conceptos_ni_monto():
    with pytest.raises(MontoFaltante):
        calcular_total(_cargo())


def test_calcular_total_precio_faltante():
    with pytest.raises(contador.PrecioFaltante) as e:
        calcular_total(_cargo(Concepto(descripcion="Gansito"), _pan()))
    assert e.value.descripciones == ["Gansito"]


@pytest.mark.parametrize("monto", [None, 0])
def test_calcular_total_abono_sin_monto(monto):
    with pytest.raises(MontoFaltante):
        calcular_total(_abono(monto))


@pytest.mark.parametrize("intencion", [Intencion.consultar, Intencion.corregir, Intencion.otro])
def test_calcular_total_intencion_no_registrable(intencion):
    with pytest.raises(IntencionNoRegistrable):
        calcular_total(Extraccion(intencion=intencion))


def test_datos_calculo_con_y_sin_monto_dicho():
    assert datos_calculo(_cargo(_pan(800, 2))) == {
        "total_centavos": 1600,
        "total": "$16",
        "diferencia_centavos": None,
    }
    assert datos_calculo(_cargo(_pan(800, 2), monto=2000)) == {
        "total_centavos": 1600,
        "total": "$16",
        "diferencia_centavos": 400,
    }


# --- crear_borrador --------------------------------------------------------------------------
def test_borrador_de_cargo(s, negocio):
    ext = _cargo(_pan(800, 3), fecha_pago=VIERNES)
    mov = crear_borrador(s, negocio, ext)

    assert mov.id is not None
    assert mov.negocio_id == negocio
    assert mov.tipo == TipoMovimiento.cargo
    assert mov.estado == EstadoMovimiento.borrador
    assert mov.total_centavos == 2400
    assert isinstance(mov.total_centavos, int)
    assert mov.fecha_pago == VIERNES
    assert mov.detalle_json == ext.model_dump(mode="json")
    assert s.get(ClienteDB, mov.cliente_id).nombre == "Don Pepe"

    (evento,) = _eventos(s)
    assert evento.tipo == "borrador"
    assert evento.negocio_id == negocio
    assert evento.datos_json == {
        "movimiento_id": mov.id,
        "cliente": "Don Pepe",
        "tipo": "cargo",
        "total": "$24",
        "fecha_pago": "2026-12-18",
    }


def test_borrador_sin_fecha_de_pago(s, negocio):
    mov = crear_borrador(s, negocio, _cargo(_pan()))
    assert mov.fecha_pago is None
    assert _eventos(s, "borrador")[0].datos_json["fecha_pago"] is None


def test_borrador_usa_cliente_existente(s, negocio):
    pepe = _cliente(s, negocio, "Don Pepe")
    mov = crear_borrador(s, negocio, _cargo(_pan(), nombre="don pepe"))
    assert mov.cliente_id == pepe.id
    assert _cuantos(s, ClienteDB) == 1


def test_borrador_manda_la_suma_del_codigo(s, negocio):
    mov = crear_borrador(s, negocio, _cargo(_pan(800, 2), monto=2000))
    assert mov.total_centavos == 1600


def test_borrador_precio_faltante_no_crea_nada(s, negocio):
    with pytest.raises(contador.PrecioFaltante):
        crear_borrador(s, negocio, _cargo(Concepto(descripcion="Gansito"), nombre="Rosa"))
    assert _cuantos(s, Movimiento) == 0
    assert _cuantos(s, ClienteDB) == 0
    assert _eventos(s) == []


def test_borrador_de_abono(s, negocio):
    mov = crear_borrador(s, negocio, _abono(5000))
    assert mov.tipo == TipoMovimiento.abono
    assert mov.total_centavos == 5000
    assert mov.estado == EstadoMovimiento.borrador
    assert _eventos(s, "borrador")[0].datos_json["tipo"] == "abono"


def test_borrador_de_abono_sin_monto(s, negocio):
    with pytest.raises(MontoFaltante):
        crear_borrador(s, negocio, _abono(None))
    assert _cuantos(s, Movimiento) == 0


def test_borrador_cliente_ambiguo(s, negocio):
    _cliente(s, negocio, "Don Pepe")
    _cliente(s, negocio, "Pepe Ruiz")
    with pytest.raises(ClienteAmbiguo) as e:
        crear_borrador(s, negocio, _cargo(_pan(), nombre="Pepe"))
    assert sorted(e.value.nombres) == ["Don Pepe", "Pepe Ruiz"]
    assert _cuantos(s, Movimiento) == 0
    assert _cuantos(s, ClienteDB) == 2
    assert _eventos(s) == []


def test_borrador_sin_cliente(s, negocio):
    with pytest.raises(ClienteFaltante):
        crear_borrador(s, negocio, _cargo(_pan(), nombre=None))
    assert _cuantos(s, Movimiento) == 0


def test_borrador_intencion_no_registrable(s, negocio):
    ext = Extraccion(intencion=Intencion.consultar, cliente=Cliente(nombre="Don Pepe"))
    with pytest.raises(IntencionNoRegistrable):
        crear_borrador(s, negocio, ext)
    assert _cuantos(s, ClienteDB) == 0


def test_borrador_no_cuenta_en_saldo(s, negocio):
    mov = crear_borrador(s, negocio, _cargo(_pan()))
    assert saldo_de_cliente(s, negocio, mov.cliente_id) == 0


# --- aprobar ---------------------------------------------------------------------------------
def test_aprobar_cambia_estado_guarda_precios_y_programa_recordatorio(s, negocio):
    mov = crear_borrador(s, negocio, _cargo(_pan(800, 2), fecha_pago=VIERNES))
    aprobado = aprobar(s, mov.id, negocio)

    assert aprobado.id == mov.id
    assert aprobado.estado == EstadoMovimiento.aprobado
    assert s.get(Movimiento, mov.id).estado == EstadoMovimiento.aprobado

    (precio,) = s.exec(select(Precio)).all()
    assert (precio.negocio_id, precio.concepto, precio.precio_centavos) == (negocio, "pan", 800)

    (rec,) = s.exec(select(Recordatorio)).all()
    assert (rec.negocio_id, rec.cliente_id, rec.fecha, rec.estado) == (
        negocio,
        mov.cliente_id,
        VIERNES,
        "pendiente",
    )

    tipos = [e.tipo for e in _eventos(s)]
    assert tipos == ["borrador", "aprobacion", "recordatorio_programado"]
    aprobacion, programado = _eventos(s)[1:]
    assert aprobacion.negocio_id == negocio
    assert aprobacion.datos_json == {
        "movimiento_id": mov.id,
        "cliente": "Don Pepe",
        "saldo_centavos": 1600,
        "saldo": "$16",
    }
    assert programado.negocio_id == negocio
    assert programado.datos_json == {"cliente": "Don Pepe", "fecha": "2026-12-18"}


def test_aprobar_sin_fecha_no_programa(s, negocio):
    mov = crear_borrador(s, negocio, _cargo(_pan()))
    aprobar(s, mov.id, negocio)
    assert _cuantos(s, Recordatorio) == 0
    assert [e.tipo for e in _eventos(s)] == ["borrador", "aprobacion"]


def test_aprobar_no_guarda_sugeridos(s, negocio):
    s.add(Precio(negocio_id=negocio, concepto="coca cola 600 ml", precio_centavos=1800))
    s.commit()
    ext = completar.completar_precios(
        _cargo(Concepto(descripcion="Coca-Cola 600 ml", cantidad=2), _pan()), negocio, s
    )
    aprobar(s, crear_borrador(s, negocio, ext).id, negocio)
    precios = {p.concepto: p.precio_centavos for p in s.exec(select(Precio)).all()}
    assert precios == {"coca cola 600 ml": 1800, "pan": 800}


def test_aprobar_abono_no_toca_catalogo(s, negocio):
    mov = crear_borrador(s, negocio, _abono(5000))
    aprobar(s, mov.id, negocio)
    assert _cuantos(s, Precio) == 0
    assert _eventos(s, "aprobacion")[0].datos_json["saldo"] == "-$50"


def test_aprobar_es_idempotente(s, negocio):
    mov = crear_borrador(s, negocio, _cargo(_pan(), fecha_pago=VIERNES))
    aprobar(s, mov.id, negocio)
    eventos_antes = len(_eventos(s))

    otra_vez = aprobar(s, mov.id, negocio)

    assert otra_vez.id == mov.id
    assert otra_vez.estado == EstadoMovimiento.aprobado
    assert len(_eventos(s)) == eventos_antes
    assert _cuantos(s, Recordatorio) == 1
    assert _cuantos(s, Precio) == 1
    assert saldo_de_cliente(s, negocio, mov.cliente_id) == 800


def test_aprobar_otro_negocio_rechazado(s, negocio):
    otro = _negocio(s, "5215550000002")
    mov = crear_borrador(s, negocio, _cargo(_pan()))
    with pytest.raises(MovimientoNoEncontrado):
        aprobar(s, mov.id, otro)
    assert s.get(Movimiento, mov.id).estado == EstadoMovimiento.borrador
    assert _eventos(s, "aprobacion") == []


def test_aprobar_inexistente(s, negocio):
    with pytest.raises(MovimientoNoEncontrado):
        aprobar(s, 999, negocio)


def test_aprobar_anulado_rechazado(s, negocio):
    mov = crear_borrador(s, negocio, _cargo(_pan()))
    mov.estado = EstadoMovimiento.anulado
    s.add(mov)
    s.commit()
    with pytest.raises(MovimientoNoAprobable):
        aprobar(s, mov.id, negocio)
    assert _cuantos(s, Precio) == 0


def test_recordatorio_no_se_duplica_para_el_mismo_dia(s, negocio):
    for _ in range(2):
        aprobar(s, crear_borrador(s, negocio, _cargo(_pan(), fecha_pago=VIERNES)).id, negocio)
    assert _cuantos(s, Recordatorio) == 1
    assert len(_eventos(s, "recordatorio_programado")) == 2


# --- saldo -----------------------------------------------------------------------------------
def test_saldo_cargos_aprobados_menos_abonos_aprobados(s, negocio):
    c1 = crear_borrador(s, negocio, _cargo(_pan(800, 5)))  # $40
    c2 = crear_borrador(s, negocio, _cargo(_pan(1000, 3)))  # $30
    a1 = crear_borrador(s, negocio, _abono(1500))  # $15
    crear_borrador(s, negocio, _cargo(_pan(10000)))  # borrador: no cuenta
    anulado = crear_borrador(s, negocio, _abono(2000))
    for m in (c1, c2, a1, anulado):
        aprobar(s, m.id, negocio)
    anulado = s.get(Movimiento, anulado.id)
    anulado.estado = EstadoMovimiento.anulado
    s.add(anulado)
    s.commit()

    assert saldo_de_cliente(s, negocio, c1.cliente_id) == 5500


def test_saldo_cero_y_abono_mayor_al_saldo(s, negocio):
    cargo = crear_borrador(s, negocio, _cargo(_pan(5000)))
    aprobar(s, cargo.id, negocio)
    abono = crear_borrador(s, negocio, _abono(5000))
    aprobar(s, abono.id, negocio)
    assert saldo_de_cliente(s, negocio, cargo.cliente_id) == 0
    assert _eventos(s, "aprobacion")[-1].datos_json["saldo"] == "$0"

    extra = crear_borrador(s, negocio, _abono(2000))
    aprobar(s, extra.id, negocio)
    assert saldo_de_cliente(s, negocio, cargo.cliente_id) == -2000
    assert _eventos(s, "aprobacion")[-1].datos_json["saldo_centavos"] == -2000


def test_saldo_no_mezcla_clientes_ni_negocios(s, negocio):
    otro = _negocio(s, "5215550000002")
    pepe = crear_borrador(s, negocio, _cargo(_pan(800)))
    rosa = crear_borrador(s, negocio, _cargo(_pan(900), nombre="Rosa"))
    ajeno = crear_borrador(s, otro, _cargo(_pan(1000)))
    for m, n in ((pepe, negocio), (rosa, negocio), (ajeno, otro)):
        aprobar(s, m.id, n)
    assert saldo_de_cliente(s, negocio, pepe.cliente_id) == 800
    assert saldo_de_cliente(s, negocio, rosa.cliente_id) == 900
    assert saldo_de_cliente(s, otro, ajeno.cliente_id) == 1000


# --- caso de la demo -------------------------------------------------------------------------
def test_demo_dos_coca_sugeridas_y_pan_dicho(s, negocio):
    s.add(Precio(negocio_id=negocio, concepto="coca cola 600 ml", precio_centavos=1800))
    s.commit()
    pepe = _cliente(s, negocio, "Don Pepe")
    previo = crear_borrador(s, negocio, _cargo(_pan(5000)))  # ya debía $50
    aprobar(s, previo.id, negocio)

    escuchado = _cargo(
        Concepto(descripcion="Coca-Cola 600 ml", cantidad=2),
        _pan(800),
        nombre="don pepe",
        fecha_pago=VIERNES,
    )
    ext = completar.completar_precios(escuchado, negocio, s)
    assert completar.datos_completado(ext) == {
        "sugeridos": [{"descripcion": "Coca-Cola 600 ml", "precio_centavos": 1800, "precio": "$18"}]
    }
    assert datos_calculo(ext) == {
        "total_centavos": 4400,
        "total": "$44",
        "diferencia_centavos": None,
    }

    mov = crear_borrador(s, negocio, ext)
    assert mov.cliente_id == pepe.id
    assert mov.total_centavos == 4400
    assert mov.detalle_json["conceptos"][0]["precio_sugerido"] is True
    assert _eventos(s, "borrador")[-1].datos_json == {
        "movimiento_id": mov.id,
        "cliente": "Don Pepe",
        "tipo": "cargo",
        "total": "$44",
        "fecha_pago": "2026-12-18",
    }

    aprobar(s, mov.id, negocio)
    assert _eventos(s, "aprobacion")[-1].datos_json == {
        "movimiento_id": mov.id,
        "cliente": "Don Pepe",
        "saldo_centavos": 9400,
        "saldo": "$94",
    }
    assert _eventos(s)[-1].datos_json == {"cliente": "Don Pepe", "fecha": "2026-12-18"}


# --- corregir --------------------------------------------------------------------------------
def test_corregir_anula_y_crea_borrador_nuevo(s, negocio):
    viejo = aprobar(s, crear_borrador(s, negocio, _cargo(_pan(800, 2))).id, negocio)
    nuevo = corregir(s, viejo.id, negocio, _cargo(_pan(800, 3)))
    assert nuevo.id != viejo.id
    assert nuevo.estado == EstadoMovimiento.borrador
    assert nuevo.total_centavos == 2400
    assert nuevo.cliente_id == viejo.cliente_id
    assert s.get(Movimiento, viejo.id).estado == EstadoMovimiento.anulado
    # ni el anulado ni el borrador cuentan
    assert saldo_de_cliente(s, negocio, viejo.cliente_id) == 0
    aprobar(s, nuevo.id, negocio)
    assert saldo_de_cliente(s, negocio, viejo.cliente_id) == 2400


def test_corregir_registra_evento_borrador_con_referencia(s, negocio):
    viejo = crear_borrador(s, negocio, _cargo(_pan()))
    nuevo = corregir(s, viejo.id, negocio, _cargo(_pan(900)))
    ultimo = _eventos(s, "borrador")[-1].datos_json
    assert ultimo["movimiento_id"] == nuevo.id
    assert ultimo["corrige_movimiento_id"] == viejo.id
    assert ultimo["total"] == contador.formato_pesos(900)


def test_corregir_sin_cliente_conserva_el_original(s, negocio):
    viejo = crear_borrador(s, negocio, _cargo(_pan()))
    nuevo = corregir(s, viejo.id, negocio, _cargo(_pan(900), nombre=None))
    assert nuevo.cliente_id == viejo.cliente_id


def test_corregir_cargo_a_abono(s, negocio):
    viejo = aprobar(s, crear_borrador(s, negocio, _cargo(_pan(5000))).id, negocio)
    nuevo = corregir(s, viejo.id, negocio, _abono(5000))
    assert nuevo.tipo == TipoMovimiento.abono


def test_corregir_inexistente_u_otro_negocio(s, negocio):
    with pytest.raises(MovimientoNoEncontrado):
        corregir(s, 999, negocio, _cargo(_pan()))
    otro = _negocio(s, "5215550000002")
    ajeno = crear_borrador(s, otro, _cargo(_pan()))
    with pytest.raises(MovimientoNoEncontrado):
        corregir(s, ajeno.id, negocio, _cargo(_pan()))
    assert s.get(Movimiento, ajeno.id).estado == EstadoMovimiento.borrador


def test_corregir_ya_anulado(s, negocio):
    viejo = crear_borrador(s, negocio, _cargo(_pan()))
    corregir(s, viejo.id, negocio, _cargo(_pan(900)))
    with pytest.raises(MovimientoYaAnulado):
        corregir(s, viejo.id, negocio, _cargo(_pan(1000)))
    assert _cuantos(s, Movimiento) == 2


def test_corregir_con_error_no_toca_el_anterior(s, negocio):
    viejo = crear_borrador(s, negocio, _cargo(_pan()))
    with pytest.raises(MontoFaltante):
        corregir(s, viejo.id, negocio, _abono(None))
    _cliente(s, negocio, "Pepe Lopez")  # "Don Pepe" y "Pepe Lopez" -> ambiguo
    with pytest.raises(ClienteAmbiguo):
        corregir(s, viejo.id, negocio, _cargo(_pan(), nombre="Pepe"))
    assert s.get(Movimiento, viejo.id).estado == EstadoMovimiento.borrador
    assert _cuantos(s, Movimiento) == 1


def test_abono_mayor_al_saldo_queda_a_favor_y_corregirlo_lo_recalcula(s, negocio):
    cargo = aprobar(s, crear_borrador(s, negocio, _cargo(_pan(5000))).id, negocio)
    abono = aprobar(s, crear_borrador(s, negocio, _abono(7000)).id, negocio)
    assert abono.total_centavos == 7000
    assert saldo_de_cliente(s, negocio, cargo.cliente_id) == -2000
    corregir(s, abono.id, negocio, _abono(3000))
    assert saldo_de_cliente(s, negocio, cargo.cliente_id) == 5000  # el abono anulado no cuenta
