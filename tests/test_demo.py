"""LIB-02: datos de la demo y reinicio."""

from collections.abc import Iterator
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app import contador
from app.config import config
from app.contratos import EstadoMovimiento, Extraccion, Intencion, TipoMovimiento
from app.db import Cliente, Evento, Movimiento, Negocio, Precio, crear_tablas, engine
from app.libreta import demo
from app.libreta.clientes import buscar_o_crear
from app.main import app
from scripts import sembrar_demo

MARTES = date(2026, 12, 15)  # día de la demo; el sábado anterior es el 12


@pytest.fixture
def s() -> Iterator[Session]:
    motor = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    crear_tablas(motor)
    with Session(motor) as sesion:
        yield sesion


def _cliente(s: Session, nombre: str) -> Cliente:
    return s.exec(select(Cliente).where(Cliente.nombre == nombre)).one()


def _saldo(s: Session, cliente_id: int) -> int:
    movs = s.exec(select(Movimiento).where(Movimiento.cliente_id == cliente_id)).all()
    return contador.saldo(
        contador.MovimientoSimple(m.tipo, m.total_centavos, m.estado) for m in movs
    )


def _foto(s: Session) -> dict[str, list[dict]]:
    """Contenido de todas las tablas, sin las marcas de tiempo que pone `ahora()`."""
    foto = {}
    for tabla in SQLModel.metadata.sorted_tables:
        filas = s.connection().execute(tabla.select().order_by(*tabla.primary_key)).mappings()
        sin_reloj = {"creado_en", "actualizado_en"} - (
            {"creado_en"} if tabla.name == "movimientos" else set()
        )
        foto[tabla.name] = [{k: v for k, v in f.items() if k not in sin_reloj} for f in filas]
    return foto


# --- fechas -------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("hoy", "esperado"),
    [
        (date(2026, 12, 15), date(2026, 12, 12)),  # martes
        (date(2026, 12, 13), date(2026, 12, 12)),  # domingo: ayer
        (date(2026, 12, 12), date(2026, 12, 5)),  # sábado: el de la semana pasada
        (date(2026, 12, 18), date(2026, 12, 12)),  # viernes
        (date(2027, 1, 1), date(2026, 12, 26)),  # cambio de año
    ],
)
def test_sabado_anterior(hoy: date, esperado: date):
    assert demo.sabado_anterior(hoy) == esperado
    assert esperado.weekday() == 5


# --- sembrar ------------------------------------------------------------------------------------
def test_sembrar_crea_negocio_catalogo_y_clientes(s: Session):
    negocio = demo.sembrar(s, "5215550001111", hoy=MARTES)

    assert (negocio.nombre, negocio.giro, negocio.telefono) == (
        "Tienda de Doña Lupe",
        "tiendita",
        "5215550001111",
    )
    precios = {p.concepto: p.precio_centavos for p in s.exec(select(Precio)).all()}
    assert precios["coca-cola 600 ml"] == 1800
    assert precios["pan"] == 800
    assert precios["sabritas"] == 2000
    assert 6 <= len(precios) <= 8
    assert all(c == c.lower() for c in precios)
    assert all(type(v) is int and v > 0 for v in precios.values())
    assert all(p.negocio_id == negocio.id for p in s.exec(select(Precio)).all())

    nombres = {c.nombre for c in s.exec(select(Cliente)).all()}
    assert "Don Pepe" in nombres
    assert 2 <= len(nombres) <= 3


def test_don_pepe_debe_50_aprobados_del_sabado(s: Session):
    negocio = demo.sembrar(s, "5215550001111", hoy=MARTES)
    pepe = _cliente(s, "Don Pepe")

    [mov] = s.exec(select(Movimiento).where(Movimiento.cliente_id == pepe.id)).all()
    assert mov.negocio_id == negocio.id and mov.cliente_id == pepe.id
    assert mov.tipo == TipoMovimiento.cargo
    assert mov.estado == EstadoMovimiento.aprobado
    assert mov.total_centavos == 5000
    assert mov.fecha_pago is None

    assert _saldo(s, pepe.id) == 5000
    assert contador.formato_pesos(_saldo(s, pepe.id)) == "$50"
    assert _saldo(s, _cliente(s, "Doña Rosa").id) == 26000  # guion: abona $100 y queda en $160
    assert _saldo(s, _cliente(s, "Juanita").id) == 0

    # creado_en se guarda en UTC; en hora local cae en el sábado anterior al martes.
    local = mov.creado_en.replace(tzinfo=UTC).astimezone(ZoneInfo(config.zona_horaria))
    assert local.date() == date(2026, 12, 12)


def test_detalle_del_fiado_es_una_extraccion_coherente(s: Session):
    demo.sembrar(s, "5215550001111", hoy=MARTES)
    movs = s.exec(select(Movimiento)).all()
    precios = {p.concepto: p.precio_centavos for p in s.exec(select(Precio)).all()}
    assert sorted(m.total_centavos for m in movs) == [5000, 26000]

    for mov in movs:
        extraccion = Extraccion.model_validate(mov.detalle_json)
        assert extraccion.intencion == Intencion.registrar_cargo
        assert extraccion.cliente.nombre in demo.FIADOS
        assert contador.total_conceptos(extraccion.conceptos) == mov.total_centavos
        for c in extraccion.conceptos:
            assert c.precio_unitario_centavos == precios[c.descripcion.lower()]  # del catálogo
            assert c.precio_sugerido is False
        assert extraccion.texto_original


def test_sembrar_no_registra_eventos(s: Session):
    demo.sembrar(s, "demo", hoy=MARTES)
    assert s.exec(select(Evento)).all() == []


def test_don_pepe_de_la_voz_encuentra_al_sembrado(s: Session):
    negocio = demo.sembrar(s, "demo", hoy=MARTES)
    pepe = _cliente(s, "Don Pepe")
    for dicho in ("Don Pepe", "don pepe", "Pepe"):
        r = buscar_o_crear(s, negocio.id, dicho)
        assert r.cliente is not None and r.cliente.id == pepe.id and not r.es_nuevo
    r = buscar_o_crear(s, negocio.id, None, "la de la casa azul")
    assert r.cliente is not None and r.cliente.nombre == "Juanita"


def test_sembrar_dos_veces_el_mismo_telefono_falla(s: Session):
    demo.sembrar(s, "demo", hoy=MARTES)
    with pytest.raises(Exception, match="UNIQUE"):
        demo.sembrar(s, "demo", hoy=MARTES)


def test_reiniciar_es_idempotente_y_borra_todo(s: Session):
    primero = demo.reiniciar(s, "demo", hoy=MARTES)
    foto = _foto(s)

    # Ensuciar todas las tablas: cliente nuevo, borrador, precio, evento.
    nuevo = Cliente(negocio_id=primero.id, nombre="Don Pepe Ruiz")
    s.add(nuevo)
    s.flush()
    s.add(Movimiento(negocio_id=primero.id, cliente_id=nuevo.id, tipo="cargo", total_centavos=1))
    s.add(Precio(negocio_id=primero.id, concepto="chicle", precio_centavos=100))
    s.add(Evento(negocio_id=primero.id, tipo="respuesta", datos_json={"texto": "x"}))
    s.add(Negocio(telefono="otro"))
    s.commit()

    segundo = demo.reiniciar(s, "demo", hoy=MARTES)
    assert segundo.id == primero.id
    assert _foto(s) == foto
    assert s.exec(select(Evento)).all() == []


def test_telefono_demo_lee_la_variable(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DEMO_TELEFONO", " 5215512345678 ")
    assert demo.telefono_demo() == demo.TelefonoDemo("5215512345678", de_relleno=False)
    monkeypatch.setenv("DEMO_TELEFONO", "  ")
    assert demo.telefono_demo() == demo.TelefonoDemo("demo", de_relleno=True)
    monkeypatch.delenv("DEMO_TELEFONO")
    assert demo.telefono_demo().de_relleno


def test_el_script_reexporta_sembrar():
    assert sembrar_demo.sembrar is demo.sembrar


# --- POST /api/demo/reiniciar ----------------------------------------------------------------
@pytest.mark.parametrize("valor", [None, "", "0", "si", "true"])
def test_reiniciar_sin_habilitar_no_borra_nada(monkeypatch: pytest.MonkeyPatch, valor):
    if valor is None:
        monkeypatch.delenv("DEMO_HABILITADA", raising=False)
    else:
        monkeypatch.setenv("DEMO_HABILITADA", valor)
    with TestClient(app) as cliente:
        with Session(engine) as s:
            s.add(Evento(tipo="respuesta", datos_json={"texto": "no me borres"}))
            s.commit()
            antes = len(s.exec(select(Evento)).all())
        r = cliente.post("/api/demo/reiniciar")
        assert r.status_code == 403
        with Session(engine) as s:
            assert len(s.exec(select(Evento)).all()) == antes


def test_reiniciar_por_api(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DEMO_HABILITADA", "1")
    monkeypatch.setenv("DEMO_TELEFONO", "5215512345678")
    with TestClient(app) as cliente:
        r = cliente.post("/api/demo/reiniciar")
        assert r.status_code == 200
        cuerpo = r.json()
        assert cuerpo["ok"] is True
        assert cuerpo["telefono_configurado"] is True
        with Session(engine) as s:
            foto = _foto(s)
            [negocio] = s.exec(select(Negocio)).all()
            assert cuerpo["negocio_id"] == negocio.id
            assert negocio.telefono == "5215512345678"
            assert _saldo(s, _cliente(s, "Don Pepe").id) == 5000
            assert s.exec(select(Evento)).all() == []
            s.add(Evento(tipo="respuesta", datos_json={"texto": "algo de la demo"}))
            s.add(Cliente(negocio_id=negocio.id, nombre="Doña Rosa Pérez"))
            s.commit()

        # Segunda vez: la base queda igual que recién sembrada (mismos ids y datos).
        r2 = cliente.post("/api/demo/reiniciar")
        assert r2.json() == cuerpo
        with Session(engine) as s:
            assert _foto(s) == foto
        assert cliente.get("/api/eventos").json() == []


def test_reiniciar_por_api_sin_telefono_usa_relleno(monkeypatch: pytest.MonkeyPatch, caplog):
    monkeypatch.setenv("DEMO_HABILITADA", "1")
    monkeypatch.delenv("DEMO_TELEFONO", raising=False)
    with TestClient(app) as cliente, caplog.at_level("WARNING", logger="libreta"):
        r = cliente.post("/api/demo/reiniciar")
    assert r.status_code == 200 and r.json()["telefono_configurado"] is False
    assert any("DEMO_TELEFONO" in m.getMessage() for m in caplog.records)
    with Session(engine) as s:
        assert s.exec(select(Negocio)).one().telefono == "demo"


def test_ids_empiezan_de_nuevo_tras_reiniciar(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DEMO_HABILITADA", "1")
    with TestClient(app) as cliente:
        cliente.post("/api/demo/reiniciar")
        with Session(engine) as s:
            for _ in range(3):
                s.add(Evento(tipo="respuesta", datos_json={}))
            s.commit()
        cliente.post("/api/demo/reiniciar")
        with Session(engine) as s:
            e = Evento(tipo="respuesta", datos_json={})
            s.add(e)
            s.commit()
            assert e.id == 1
            # El reloj del movimiento sembrado viene de hoy en la zona del negocio.
            mov = s.exec(select(Movimiento)).first()
            hoy = datetime.now(ZoneInfo(config.zona_horaria)).date()
            local = mov.creado_en.replace(tzinfo=UTC).astimezone(ZoneInfo(config.zona_horaria))
            assert local.date() == demo.sabado_anterior(hoy)
