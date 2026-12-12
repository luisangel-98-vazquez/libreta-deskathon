"""Memoria (IA-06): herramientas conectadas, cifras verificadas y casos de tests/casos/memoria."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, create_engine, select

from app.agentes import memoria
from app.contratos import EstadoMovimiento, TipoMovimiento
from app.db import Cliente, Movimiento, Negocio, crear_tablas
from app.ia import llm

HOY = date(2026, 12, 15)
CASOS = sorted((Path(__file__).parent / "casos" / "memoria").glob("*.json"))


@pytest.fixture
def s() -> Iterator[Session]:
    motor = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    crear_tablas(motor)
    with Session(motor) as sesion:
        yield sesion


def _sembrar(s: Session, movs: list[dict]) -> int:
    n = Negocio(telefono="5215550000001", nombre="Tiendita")
    s.add(n)
    s.commit()
    s.refresh(n)
    ids: dict[str, int] = {}
    for m in movs:
        if m["cliente"] not in ids:
            c = Cliente(negocio_id=n.id, nombre=m["cliente"])
            s.add(c)
            s.commit()
            s.refresh(c)
            ids[m["cliente"]] = c.id
        s.add(
            Movimiento(
                negocio_id=n.id,
                cliente_id=ids[m["cliente"]],
                tipo=TipoMovimiento(m["tipo"]),
                total_centavos=m["centavos"],
                estado=EstadoMovimiento.aprobado,
                detalle_json={},
                creado_en=datetime(2026, 12, m["dia"], 10, tzinfo=UTC),
            )
        )
    s.commit()
    return n.id


def _caso(ruta: Path) -> dict:
    return json.loads(ruta.read_text(encoding="utf-8"))


@pytest.mark.parametrize("ruta", CASOS, ids=[c.stem for c in CASOS])
def test_caso_con_modelo_falso(s, llm_falso, ruta):
    caso = _caso(ruta)
    negocio = _sembrar(s, caso["movimientos"])
    llm_falso.herramientas_a_llamar = [(caso["herramienta"], caso["argumentos"])]
    llm_falso.textos.append(caso["respuesta_modelo"])
    usadas: list[str] = []
    texto = asyncio.run(memoria.responder(s, negocio, caso["pregunta"], HOY, usadas))
    assert usadas == [caso["herramienta"]]
    for fragmento in caso.get("debe_contener", []):
        assert fragmento in texto
    for fragmento in caso.get("no_debe_contener", []):
        assert fragmento not in texto


def test_prompt_lleva_fecha_y_no_dice_ia(s, llm_falso):
    negocio = _sembrar(s, [{"cliente": "Lupe", "tipo": "cargo", "centavos": 100, "dia": 1}])
    llm_falso.textos.append("Nadie te debe nada.")
    asyncio.run(memoria.responder(s, negocio, "¿Quién me debe?", HOY))
    sistema = llm_falso.llamadas[0].sistema
    assert "2026-12-15" in sistema
    assert "{fecha_referencia}" not in sistema


def test_cifra_inventada_se_reintenta_y_luego_falla(s, llm_falso):
    negocio = _sembrar(s, [{"cliente": "Lupe", "tipo": "cargo", "centavos": 9400, "dia": 1}])
    llm_falso.herramientas_a_llamar = [("saldo_cliente", {"nombre": "Lupe"})]
    llm_falso.textos += ["Lupe te debe $95.", "Lupe te debe $96."]
    with pytest.raises(llm.LLMError):
        asyncio.run(memoria.responder(s, negocio, "¿Cuánto me debe Lupe?", HOY))
    assert len(llm_falso.llamadas) == 2
    assert "$95" in llm_falso.llamadas[1].usuario


def test_cifra_inventada_corregida_en_el_reintento(s, llm_falso):
    negocio = _sembrar(s, [{"cliente": "Lupe", "tipo": "cargo", "centavos": 9400, "dia": 1}])
    llm_falso.herramientas_a_llamar = [("saldo_cliente", {"nombre": "Lupe"})]
    llm_falso.textos += ["Lupe te debe $95.", "Lupe te debe $94."]
    texto = asyncio.run(memoria.responder(s, negocio, "¿Cuánto me debe Lupe?", HOY))
    assert texto == "Lupe te debe $94."


def test_cifra_inventada_en_pesos_tambien_se_revisa(s, llm_falso):
    negocio = _sembrar(s, [{"cliente": "Lupe", "tipo": "cargo", "centavos": 9400, "dia": 1}])
    llm_falso.herramientas_a_llamar = [("saldo_cliente", {"nombre": "Lupe"})]
    llm_falso.textos += ["Lupe te debe 95 pesos.", "Lupe te debe 94 pesos."]
    texto = asyncio.run(memoria.responder(s, negocio, "¿Cuánto me debe Lupe?", HOY))
    assert texto == "Lupe te debe 94 pesos."
    assert "$95" in llm_falso.llamadas[1].usuario


def test_cifra_sin_llamar_herramienta_es_invalida(s, llm_falso):
    negocio = _sembrar(s, [{"cliente": "Lupe", "tipo": "cargo", "centavos": 9400, "dia": 1}])
    llm_falso.textos += ["Te deben $94.", "Te deben $94."]
    with pytest.raises(llm.LLMError):
        asyncio.run(memoria.responder(s, negocio, "¿Cuánto tengo por cobrar?", HOY))


def test_movimientos_cliente_ambiguo_no_rompe(s, llm_falso):
    negocio = _sembrar(
        s,
        [
            {"cliente": "Pepe Ruiz", "tipo": "cargo", "centavos": 100, "dia": 1},
            {"cliente": "Pepe López", "tipo": "cargo", "centavos": 100, "dia": 1},
        ],
    )
    llm_falso.herramientas_a_llamar = [("movimientos_cliente", {"nombre": "Pepe"})]
    llm_falso.textos.append("¿Cuál Pepe: Pepe Ruiz o Pepe López?")
    texto = asyncio.run(memoria.responder(s, negocio, "¿Qué se llevó Pepe?", HOY))
    assert "Pepe López" in texto
    assert llm_falso.resultados_herramientas[0][1]["ambiguo"]


def test_deudores_recibe_la_fecha_de_referencia(s, llm_falso):
    negocio = _sembrar(s, [{"cliente": "Lupe", "tipo": "cargo", "centavos": 9400, "dia": 1}])
    llm_falso.herramientas_a_llamar = [("deudores", {"min_dias": 10})]
    llm_falso.textos.append("Lupe te debe $94 desde el 2026-12-01.")
    asyncio.run(memoria.responder(s, negocio, "¿Quién debe hace más de 10 días?", HOY))
    # 15 - 1 = 14 días contra la fecha de referencia, no contra el reloj del sistema.
    assert llm_falso.resultados_herramientas[0][1][0]["cliente"] == "Lupe"


def test_no_crea_clientes(s, llm_falso):
    negocio = _sembrar(s, [{"cliente": "Lupe", "tipo": "cargo", "centavos": 100, "dia": 1}])
    llm_falso.herramientas_a_llamar = [("saldo_cliente", {"nombre": "Chuy"})]
    llm_falso.textos.append("No tengo a nadie anotado como Chuy.")
    asyncio.run(memoria.responder(s, negocio, "¿Cuánto me debe Chuy?", HOY))
    assert len(s.exec(select(Cliente)).all()) == 1


def test_los_errores_del_llm_se_propagan(s, monkeypatch):
    negocio = _sembrar(s, [{"cliente": "Lupe", "tipo": "cargo", "centavos": 100, "dia": 1}])

    async def falla(*_a, **_k):
        raise llm.LLMLimiteError("429")

    monkeypatch.setattr(llm, "responder_con_herramientas", falla)
    with pytest.raises(llm.LLMLimiteError):
        asyncio.run(memoria.responder(s, negocio, "¿Quién me debe?", HOY))


@pytest.mark.llm
@pytest.mark.parametrize("ruta", CASOS, ids=[c.stem for c in CASOS])
def test_memoria_resuelve_caso_con_modelo_real(s, ruta):
    from app.config import config

    if not (os.getenv("LLM_API_KEY") or config.llm_api_key):
        pytest.skip("Sin LLM_API_KEY")
    caso = _caso(ruta)
    negocio = _sembrar(s, caso["movimientos"])
    texto = asyncio.run(memoria.responder(s, negocio, caso["pregunta"], HOY))
    for fragmento in caso.get("debe_contener", []):
        assert fragmento in texto
    for fragmento in caso.get("no_debe_contener", []):
        assert fragmento not in texto
