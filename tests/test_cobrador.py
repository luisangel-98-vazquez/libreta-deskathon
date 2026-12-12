"""LIB-06 + IA-08: Cobrador, simular fecha y mensaje para el cliente."""

import asyncio
import functools
from collections.abc import Iterator
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, create_engine, select

from app import textos
from app.agentes import cobrador
from app.contratos import EstadoMovimiento, TipoEvento, TipoMovimiento
from app.db import Cliente, Evento, Movimiento, Negocio, Recordatorio, crear_tablas
from app.ia import llm


def _sync(prueba):
    """Corre la prueba async con asyncio.run (el proyecto no usa pytest-asyncio)."""

    @functools.wraps(prueba)
    def envuelta(*args, **kwargs):
        return asyncio.run(prueba(*args, **kwargs))

    return envuelta


VIERNES = date(2026, 12, 18)
LUNES = date(2026, 12, 21)
DUENO = "5215550000001"


@pytest.fixture
def s() -> Iterator[Session]:
    motor = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    crear_tablas(motor)
    with Session(motor) as sesion:
        yield sesion


def _negocio(s: Session, telefono: str = DUENO) -> Negocio:
    n = Negocio(telefono=telefono, nombre="Tienda de Doña Lupe")
    s.add(n)
    s.commit()
    s.refresh(n)
    return n


def _deuda(
    s: Session, negocio: Negocio, nombre: str, centavos: int, recordar: date | None = VIERNES
) -> Cliente:
    c = Cliente(negocio_id=negocio.id, nombre=nombre, referencia="5219990000000")
    s.add(c)
    s.commit()
    s.refresh(c)
    s.add(
        Movimiento(
            negocio_id=negocio.id,
            cliente_id=c.id,
            tipo=TipoMovimiento.cargo,
            total_centavos=centavos,
            estado=EstadoMovimiento.aprobado,
        )
    )
    if recordar:
        s.add(Recordatorio(negocio_id=negocio.id, cliente_id=c.id, fecha=recordar))
    s.commit()
    return c


def _eventos(s: Session, tipo: TipoEvento) -> list[Evento]:
    return list(s.exec(select(Evento).where(Evento.tipo == tipo.value)).all())


# --- revisar ------------------------------------------------------------------------------------
@_sync
async def test_avisa_al_dueno_con_mensaje_listo(s, canal_falso, llm_falso):
    n = _negocio(s)
    _deuda(s, n, "Don Pepe", 5000)
    llm_falso.json_respuestas.append(
        {"mensaje": "Buen día, don Pepe. Le recuerdo su saldo de $50. ¡Gracias!"}
    )

    assert await cobrador.revisar(s, VIERNES, canal=canal_falso) == 1

    assert [e.telefono for e in canal_falso.enviados] == [DUENO, DUENO]  # nunca al cliente
    assert canal_falso.enviados[0].texto == textos.RECORDATORIO.format(
        cliente="Don Pepe", saldo="$50"
    )
    assert "$50" in canal_falso.enviados[1].texto
    assert s.exec(select(Recordatorio)).one().estado == "enviado"
    [ev] = _eventos(s, TipoEvento.recordatorio_enviado)
    assert ev.negocio_id == n.id
    assert ev.datos_json["cliente"] == "Don Pepe"
    assert ev.datos_json["mensaje_para_cliente"] == canal_falso.enviados[1].texto


@_sync
async def test_no_avisa_antes_de_la_fecha(s, canal_falso, llm_falso):
    _deuda(s, _negocio(s), "Don Pepe", 5000)
    assert await cobrador.revisar(s, date(2026, 12, 17), canal=canal_falso) == 0
    assert canal_falso.enviados == []
    assert s.exec(select(Recordatorio)).one().estado == "pendiente"


@_sync
async def test_un_solo_aviso_al_dia_y_el_resto_espera(s, canal_falso, llm_falso):
    n = _negocio(s)
    _deuda(s, n, "Don Pepe", 5000)
    _deuda(s, n, "Doña Rosa", 9400)
    llm_falso.json_respuestas.extend([{"mensaje": "x"}, {"mensaje": "x"}])  # inválidos: plantilla

    assert await cobrador.revisar(s, VIERNES, canal=canal_falso) == 1
    assert "Doña Rosa" in canal_falso.enviados[0].texto  # el que más debe
    assert await cobrador.revisar(s, VIERNES, canal=canal_falso) == 0  # mismo día: nada
    assert len(canal_falso.enviados) == 2
    assert await cobrador.revisar(s, date(2026, 12, 19), canal=canal_falso) == 1  # al otro día
    assert "Don Pepe" in canal_falso.enviados[2].texto


@_sync
async def test_saldo_cero_cancela_el_recordatorio(s, canal_falso, llm_falso):
    n = _negocio(s)
    c = _deuda(s, n, "Don Pepe", 5000)
    s.add(
        Movimiento(
            negocio_id=n.id,
            cliente_id=c.id,
            tipo=TipoMovimiento.abono,
            total_centavos=5000,
            estado=EstadoMovimiento.aprobado,
        )
    )
    s.commit()
    assert await cobrador.revisar(s, VIERNES, canal=canal_falso) == 0
    assert canal_falso.enviados == []
    assert s.exec(select(Recordatorio)).one().estado == "cancelado"


@_sync
async def test_abono_mayor_al_saldo_no_avisa(s, canal_falso, llm_falso):
    n = _negocio(s)
    c = _deuda(s, n, "Don Pepe", 5000)
    s.add(
        Movimiento(
            negocio_id=n.id,
            cliente_id=c.id,
            tipo=TipoMovimiento.abono,
            total_centavos=8000,
            estado=EstadoMovimiento.aprobado,
        )
    )
    s.commit()
    assert await cobrador.revisar(s, VIERNES, canal=canal_falso) == 0


@_sync
async def test_borrador_no_cuenta_para_el_aviso(s, canal_falso, llm_falso):
    n = _negocio(s)
    c = _deuda(s, n, "Don Pepe", 5000)
    mov = s.exec(select(Movimiento)).one()
    mov.estado = EstadoMovimiento.borrador
    s.add(mov)
    s.commit()
    assert c.id
    assert await cobrador.revisar(s, VIERNES, canal=canal_falso) == 0


@_sync
async def test_cada_negocio_recibe_su_aviso(s, canal_falso, llm_falso):
    a, b = _negocio(s), _negocio(s, "5215550000002")
    _deuda(s, a, "Don Pepe", 5000)
    _deuda(s, b, "Doña Rosa", 3000)
    llm_falso.json_respuestas.extend([{"mensaje": "x"}, {"mensaje": "x"}])
    assert await cobrador.revisar(s, VIERNES, canal=canal_falso) == 2
    assert {e.telefono for e in canal_falso.enviados} == {DUENO, "5215550000002"}


@_sync
async def test_fallo_del_canal_se_registra_y_sigue(s, canal_falso, llm_falso):
    n = _negocio(s)
    _deuda(s, n, "Don Pepe", 5000)
    llm_falso.json_respuestas.append({"mensaje": "x"})

    async def falla(telefono, texto):
        raise RuntimeError("sin red")

    canal_falso.enviar_texto = falla
    assert await cobrador.revisar(s, VIERNES, canal=canal_falso) == 0
    assert _eventos(s, TipoEvento.error)[0].datos_json["paso"] == "cobrador"
    assert s.exec(select(Recordatorio)).one().estado == "pendiente"  # reintenta mañana


@_sync
async def test_segundo_envio_fallido_no_repite_el_primer_aviso(s, canal_falso, llm_falso):
    n = _negocio(s)
    _deuda(s, n, "Don Pepe", 5000)
    llm_falso.json_respuestas.append({"mensaje": "x"})
    envios = []

    async def segundo_falla(telefono, texto):
        envios.append(texto)
        if len(envios) == 2:
            raise RuntimeError("sin red")

    canal_falso.enviar_texto = segundo_falla
    assert await cobrador.revisar(s, VIERNES, canal=canal_falso) == 0
    assert s.exec(select(Recordatorio)).one().estado == "enviado"
    assert _eventos(s, TipoEvento.error)
    assert await cobrador.revisar(s, VIERNES, canal=canal_falso) == 0
    assert len(envios) == 2  # el aviso no se repite


@_sync
async def test_revisar_solo_el_negocio_pedido(s, canal_falso, llm_falso):
    a, b = _negocio(s), _negocio(s, "5215550000002")
    _deuda(s, a, "Don Pepe", 5000)
    _deuda(s, b, "Doña Rosa", 3000)
    llm_falso.json_respuestas.extend([{"mensaje": "x"}, {"mensaje": "x"}])
    assert await cobrador.revisar(s, VIERNES, canal=canal_falso, telefono="5215550000002") == 1
    assert {e.telefono for e in canal_falso.enviados} == {"5215550000002"}


@_sync
async def test_canal_de_avisos_invalido_registra_error(s, monkeypatch):
    from dataclasses import replace

    _deuda(s, _negocio(s), "Don Pepe", 5000)
    monkeypatch.setattr(cobrador, "config", replace(cobrador.config, canal_avisos="sms"))
    assert await cobrador.revisar(s, VIERNES) == 0
    assert _eventos(s, TipoEvento.error)[0].datos_json["detalle"] == "canal_avisos"


def test_canal_de_avisos_valido(monkeypatch):
    from dataclasses import replace

    from app.canales.telegram import Telegram

    monkeypatch.setattr(cobrador, "config", replace(cobrador.config, canal_avisos="telegram"))
    assert isinstance(cobrador.canal_de_avisos(), Telegram)


# --- resumen semanal ----------------------------------------------------------------------------
@_sync
async def test_resumen_semanal_formatea_con_el_contador(s):
    n = _negocio(s)
    _deuda(s, n, "Don Pepe", 5000, recordar=None)
    _deuda(s, n, "Doña Rosa", 9400, recordar=None)
    assert await cobrador.resumen_semanal(s, n.id) == textos.RESUMEN_SEMANAL.format(
        total="$144", n=2, top="Doña Rosa ($94), Don Pepe ($50)"
    )


@_sync
async def test_resumen_con_un_solo_deudor_va_en_singular(s):
    n = _negocio(s)
    _deuda(s, n, "Don Pepe", 5000, recordar=None)
    texto = await cobrador.resumen_semanal(s, n.id)
    assert "1 persona." in texto
    assert "personas" not in texto


@_sync
async def test_sin_nombre_de_negocio_usa_el_texto_comun(s, canal_falso, llm_falso):
    n = _negocio(s)
    n.nombre = None
    s.add(n)
    _deuda(s, n, "Don Pepe", 5000)
    llm_falso.json_respuestas.append({"mensaje": "x"})
    await cobrador.revisar(s, VIERNES, canal=canal_falso)
    assert "mi negocio" in canal_falso.enviados[1].texto


@_sync
async def test_resumen_sin_deudores_es_vacio(s):
    assert await cobrador.resumen_semanal(s, _negocio(s).id) == ""


@_sync
async def test_el_lunes_manda_resumen_una_sola_vez(s, canal_falso, llm_falso):
    n = _negocio(s)
    _deuda(s, n, "Don Pepe", 5000, recordar=None)
    assert await cobrador.revisar(s, VIERNES, canal=canal_falso) == 0  # no es lunes
    assert await cobrador.revisar(s, LUNES, canal=canal_falso) == 1
    assert await cobrador.revisar(s, LUNES, canal=canal_falso) == 0
    assert "Don Pepe" in canal_falso.enviados[0].texto
    assert len(canal_falso.enviados) == 1


@_sync
async def test_lunes_sin_deudores_no_manda_nada(s, canal_falso):
    _negocio(s)
    assert await cobrador.revisar(s, LUNES, canal=canal_falso) == 0


# --- redactar_mensaje_cliente (IA-08) -----------------------------------------------------------
def _plantilla(cliente="Don Pepe", saldo="$50"):
    return textos.MENSAJE_PARA_CLIENTE.format(cliente=cliente, saldo=saldo, negocio="Lupe")


@_sync
async def test_mensaje_del_llm_valido(llm_falso):
    texto = "Buen día, don Pepe. Le recuerdo su saldo de $50 en Lupe. ¡Gracias!"
    llm_falso.json_respuestas.append({"mensaje": texto})
    assert await cobrador.redactar_mensaje_cliente("Don Pepe", "$50", "Lupe") == texto
    assert "$50" in llm_falso.llamadas[0].sistema
    assert "usted" in llm_falso.llamadas[0].sistema


@pytest.mark.parametrize(
    "salida",
    [
        {"mensaje": "Le recuerdo el interés de $50."},  # palabra de cobranza con acento
        {"mensaje": "Le recuerdo su adeudo de $50."},  # palabra de cobranza
        {"mensaje": "Le recuerdo $60, gracias."},  # monto cambiado
        {"mensaje": "Le recuerdo su saldo, gracias."},  # sin monto
        {"mensaje": "uno $50\ndos\ntres"},  # más de dos líneas
        {"mensaje": "   "},
        {"mensaje": 5},
        {"otro": "x"},
        {"mensaje": "a $50 " + "x" * 300},
    ],
)
@_sync
async def test_salida_invalida_usa_la_plantilla(llm_falso, salida):
    llm_falso.json_respuestas.append(salida)
    assert await cobrador.redactar_mensaje_cliente("Don Pepe", "$50", "Lupe") == _plantilla()


@pytest.mark.parametrize("error", [llm.LLMError("x"), llm.LLMLimiteError("cuota")])
@_sync
async def test_error_del_llm_usa_la_plantilla(monkeypatch, error):
    async def falla(*a, **k):
        raise error

    monkeypatch.setattr(llm, "extraer_json", falla)
    assert await cobrador.redactar_mensaje_cliente("Don Pepe", "$50", "Lupe") == _plantilla()


# --- POST /api/demo/simular-fecha ---------------------------------------------------------------
def test_simular_fecha_deshabilitado(monkeypatch):
    from app.main import app

    monkeypatch.delenv("DEMO_HABILITADA", raising=False)
    assert TestClient(app).post("/api/demo/simular-fecha").status_code == 403


def test_simular_fecha_corre_el_cobrador(monkeypatch, canal_falso, llm_falso):
    from app import main

    motor = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    crear_tablas(motor)
    llamadas = []

    async def revisar(sesion, fecha, telefono=None):
        llamadas.append((fecha, telefono))
        return 1

    def sesion_de_prueba():
        with Session(motor) as x:
            yield x

    monkeypatch.setenv("DEMO_HABILITADA", "1")
    monkeypatch.setenv("DEMO_TELEFONO", "5215559999999")
    monkeypatch.setattr(main.cobrador, "revisar", revisar)
    main.app.dependency_overrides[main.sesion] = sesion_de_prueba
    try:
        cliente = TestClient(main.app)
        r = cliente.post("/api/demo/simular-fecha", json={"fecha": "2026-12-18"})
        assert r.json() == {"ok": True, "fecha": "2026-12-18", "avisos": 1}
        r = cliente.post("/api/demo/simular-fecha")  # sin fecha: próximo viernes
        assert date.fromisoformat(r.json()["fecha"]).weekday() == 4
    finally:
        main.app.dependency_overrides.clear()
    assert llamadas[0] == (VIERNES, "5215559999999")


@pytest.mark.llm
@_sync
async def test_mensaje_con_llm_real():
    texto = await cobrador.redactar_mensaje_cliente("Don Pepe", "$50", "Tienda de Doña Lupe")
    assert "$50" in texto
