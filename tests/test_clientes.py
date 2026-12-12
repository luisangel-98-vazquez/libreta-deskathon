from collections.abc import Iterator

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, create_engine, select

from app.db import Cliente, Negocio, crear_tablas
from app.libreta.clientes import (
    UMBRAL_SIMILITUD,
    buscar_o_crear,
    clave,
    normalizar,
    similitud,
)


@pytest.fixture
def s() -> Iterator[Session]:
    motor = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    crear_tablas(motor)
    with Session(motor) as sesion:
        yield sesion


@pytest.fixture
def negocio(s: Session) -> int:
    n = Negocio(telefono="5215550000001", nombre="Tiendita Lupita")
    s.add(n)
    s.commit()
    s.refresh(n)
    return n.id


def _alta(s: Session, negocio_id: int, nombre: str, referencia: str | None = None) -> Cliente:
    c = Cliente(negocio_id=negocio_id, nombre=nombre, referencia=referencia)
    s.add(c)
    s.commit()
    s.refresh(c)
    return c


def _cuantos(s: Session, negocio_id: int) -> int:
    return len(s.exec(select(Cliente).where(Cliente.negocio_id == negocio_id)).all())


# --- normalización ---------------------------------------------------------------------------
def test_normalizar_minusculas_acentos_signos_y_espacios():
    assert normalizar("  Doña   LUPE. ") == "dona lupe"
    assert normalizar("José Ñúñez") == "jose nunez"
    assert normalizar(None) == ""


def test_clave_quita_tratamientos_solo_al_inicio():
    assert clave("Don Pepe") == "pepe"
    assert clave("La Sra. Lupe") == "lupe"
    assert clave("Señora Rosa") == "rosa"
    assert clave("Pepe el de la tienda") == "pepe el de la tienda"


def test_clave_con_solo_tratamientos_no_queda_vacia():
    assert clave("La Señora") == "la senora"


def test_similitud_y_umbral():
    assert similitud("pepe", "Pepe Ruiz") == 1.0  # dijo menos palabras
    assert similitud("Pepe Ruis", "Pepe Ruiz") >= UMBRAL_SIMILITUD  # errata
    assert similitud("María", "Mario") < UMBRAL_SIMILITUD
    assert similitud("Pepe", "Pepa") < UMBRAL_SIMILITUD
    assert similitud("Juan Pérez", "Juan") < UMBRAL_SIMILITUD  # dijo más: no es el mismo


# --- buscar_o_crear --------------------------------------------------------------------------
def test_coincidencia_exacta(s, negocio):
    pepe = _alta(s, negocio, "Don Pepe")
    r = buscar_o_crear(s, negocio, "Don Pepe")
    assert r.cliente.id == pepe.id
    assert r.ambiguos is None
    assert r.es_nuevo is False


def test_mayusculas_y_acentos(s, negocio):
    lupe = _alta(s, negocio, "Doña Lupe")
    jose = _alta(s, negocio, "José Ramírez")
    assert buscar_o_crear(s, negocio, "DONA LUPE").cliente.id == lupe.id
    assert buscar_o_crear(s, negocio, "jose ramirez").cliente.id == jose.id
    assert _cuantos(s, negocio) == 2


def test_don_pepe_minusculas_es_el_mismo_y_no_crea_otro(s, negocio):
    pepe = _alta(s, negocio, "Don Pepe")
    r = buscar_o_crear(s, negocio, "don pepe")
    assert r.cliente.id == pepe.id
    assert r.es_nuevo is False
    assert _cuantos(s, negocio) == 1


def test_sin_tratamiento_encuentra_al_que_lo_tiene(s, negocio):
    pepe = _alta(s, negocio, "Don Pepe")
    assert buscar_o_crear(s, negocio, "Pepe").cliente.id == pepe.id
    assert buscar_o_crear(s, negocio, "el señor Pepe").cliente.id == pepe.id
    assert _cuantos(s, negocio) == 1


def test_errata_dentro_del_umbral(s, negocio):
    ruiz = _alta(s, negocio, "Pepe Ruiz")
    assert buscar_o_crear(s, negocio, "Pepe Ruis").cliente.id == ruiz.id


def test_nombre_parcial_con_un_solo_parecido(s, negocio):
    ruiz = _alta(s, negocio, "Pepe Ruiz")
    r = buscar_o_crear(s, negocio, "pepe")
    assert r.cliente.id == ruiz.id
    assert r.es_nuevo is False


def test_ambiguo_devuelve_lista_y_no_crea(s, negocio):
    _alta(s, negocio, "Don Pepe")
    _alta(s, negocio, "Pepe Ruiz")
    r = buscar_o_crear(s, negocio, "Pepe")
    assert r.cliente is None
    assert r.es_nuevo is False
    assert sorted(r.ambiguos) == ["Don Pepe", "Pepe Ruiz"]
    assert _cuantos(s, negocio) == 2


def test_elegir_de_la_lista_resuelve(s, negocio):
    don = _alta(s, negocio, "Don Pepe")
    ruiz = _alta(s, negocio, "Pepe Ruiz")
    r = buscar_o_crear(s, negocio, "Pepe")
    elegidos = {nombre: buscar_o_crear(s, negocio, nombre).cliente.id for nombre in r.ambiguos}
    assert elegidos == {"Don Pepe": don.id, "Pepe Ruiz": ruiz.id}


def test_ambiguo_lo_resuelve_la_referencia(s, negocio):
    _alta(s, negocio, "Don Pepe", referencia="el de la esquina")
    ruiz = _alta(s, negocio, "Pepe Ruiz", referencia="el del taller")
    r = buscar_o_crear(s, negocio, "Pepe", referencia="el del taller")
    assert r.cliente.id == ruiz.id
    assert r.ambiguos is None


def test_ambiguo_con_referencia_que_no_ayuda_sigue_ambiguo(s, negocio):
    _alta(s, negocio, "Don Pepe")
    _alta(s, negocio, "Pepe Ruiz")
    r = buscar_o_crear(s, negocio, "Pepe", referencia="el de la bici")
    assert r.cliente is None
    assert len(r.ambiguos) == 2
    assert _cuantos(s, negocio) == 2


def test_parecidos_pero_no_iguales_no_se_confunden(s, negocio):
    _alta(s, negocio, "María")
    r = buscar_o_crear(s, negocio, "Mario")
    assert r.es_nuevo is True
    assert r.cliente.nombre == "Mario"
    assert _cuantos(s, negocio) == 2


def test_nuevo_se_guarda_como_lo_dijo_el_dueno(s, negocio):
    r = buscar_o_crear(s, negocio, "  Doña   Chela ", referencia="la de las tortillas")
    assert r.es_nuevo is True
    assert r.ambiguos is None
    assert r.cliente.id is not None
    assert r.cliente.nombre == "Doña Chela"
    assert r.cliente.referencia == "la de las tortillas"
    assert r.cliente.negocio_id == negocio
    # la segunda vez ya existe
    r2 = buscar_o_crear(s, negocio, "doña chela")
    assert r2.cliente.id == r.cliente.id
    assert r2.es_nuevo is False


def test_existente_no_se_modifica_con_la_referencia(s, negocio):
    pepe = _alta(s, negocio, "Don Pepe")
    r = buscar_o_crear(s, negocio, "Don Pepe", referencia="el de la esquina")
    assert r.cliente.id == pepe.id
    assert r.cliente.referencia is None


def test_solo_referencia_crea_con_la_referencia_como_nombre(s, negocio):
    r = buscar_o_crear(s, negocio, None, referencia="la de la casa azul")
    assert r.es_nuevo is True
    assert r.cliente.nombre == "la de la casa azul"
    assert r.cliente.referencia == "la de la casa azul"


def test_solo_referencia_encuentra_existente(s, negocio):
    azul = _alta(s, negocio, "Rosa", referencia="la de la casa azul")
    r = buscar_o_crear(s, negocio, "", referencia="La de la Casa Azul")
    assert r.cliente.id == azul.id
    assert r.es_nuevo is False
    assert _cuantos(s, negocio) == 1


def test_solo_referencia_encuentra_la_creada_por_referencia(s, negocio):
    primera = buscar_o_crear(s, negocio, None, referencia="la de la casa azul")
    segunda = buscar_o_crear(s, negocio, None, referencia="la de la casa azul")
    assert segunda.cliente.id == primera.cliente.id
    assert segunda.es_nuevo is False


def test_solo_referencia_ambigua(s, negocio):
    _alta(s, negocio, "Rosa", referencia="la de la casa azul")
    _alta(s, negocio, "Lupe", referencia="la de la casa azul grande")
    r = buscar_o_crear(s, negocio, None, referencia="casa azul")
    assert r.cliente is None
    assert sorted(r.ambiguos) == ["Lupe", "Rosa"]


@pytest.mark.parametrize("nombre", [None, "", "   ", "..."])
def test_sin_nombre_ni_referencia_falla_sin_crear(s, negocio, nombre):
    with pytest.raises(ValueError):
        buscar_o_crear(s, negocio, nombre, referencia=None)
    with pytest.raises(ValueError):
        buscar_o_crear(s, negocio, nombre, referencia="  ")
    assert _cuantos(s, negocio) == 0


def test_aislamiento_entre_negocios(s, negocio):
    otro = Negocio(telefono="5215550000002", nombre="Plomería Chuy")
    s.add(otro)
    s.commit()
    s.refresh(otro)
    del_otro = _alta(s, otro.id, "Don Pepe")
    _alta(s, otro.id, "Pepe Ruiz")

    r = buscar_o_crear(s, negocio, "Pepe")
    assert r.es_nuevo is True  # los Pepes del otro negocio no cuentan ni lo hacen ambiguo
    assert r.cliente.id != del_otro.id
    assert r.cliente.negocio_id == negocio
    assert _cuantos(s, otro.id) == 2


# --- buscar (no crea) ------------------------------------------------------------------------
def test_buscar_encuentra_sin_crear(s, negocio):
    from app.libreta.clientes import buscar

    _alta(s, negocio, "Don Pepe")
    assert buscar(s, negocio, "pepe").cliente.nombre == "Don Pepe"
    assert _cuantos(s, negocio) == 1


def test_buscar_inexistente_no_crea(s, negocio):
    from app.libreta.clientes import buscar

    r = buscar(s, negocio, "Nadie")
    assert r.cliente is None and r.ambiguos is None and not r.es_nuevo
    assert _cuantos(s, negocio) == 0


def test_buscar_ambiguo_y_sin_datos(s, negocio):
    from app.libreta.clientes import buscar

    _alta(s, negocio, "Pepe Ruiz")
    _alta(s, negocio, "Pepe López")
    assert sorted(buscar(s, negocio, "Pepe").ambiguos) == ["Pepe López", "Pepe Ruiz"]
    with pytest.raises(ValueError):
        buscar(s, negocio, "  ")
