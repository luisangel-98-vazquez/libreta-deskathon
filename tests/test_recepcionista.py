"""Recepcionista (IA-03): alta por teléfono y clasificación de intención.

- `alta_o_buscar` se prueba con una base SQLite en memoria propia.
- `clasificar` se prueba con `llm_falso` (sin red) y, si hay LLM_API_KEY, con el modelo real
  contra los ejemplos del prompt y los casos de tests/casos/extraccion/.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, create_engine, select

from app.agentes import cargar_prompt
from app.agentes.recepcionista import (
    ESQUEMA_CLASIFICACION,
    Clasificacion,
    alta_o_buscar,
    clasificar,
)
from app.contratos import Intencion
from app.db import Negocio, crear_tablas
from app.ia import llm


@pytest.fixture
def s() -> Iterator[Session]:
    motor = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    crear_tablas(motor)
    with Session(motor) as sesion:
        yield sesion


# --- alta_o_buscar ----------------------------------------------------------------------------
def test_alta_crea_negocio_nuevo_con_nombre_de_perfil(s: Session):
    negocio, es_nuevo = alta_o_buscar(s, "5215550000001", "Tiendita Lupita")

    assert es_nuevo is True
    assert negocio.id is not None
    assert negocio.telefono == "5215550000001"
    assert negocio.nombre == "Tiendita Lupita"
    assert len(s.exec(select(Negocio)).all()) == 1


def test_alta_sin_nombre_de_perfil(s: Session):
    negocio, es_nuevo = alta_o_buscar(s, "5215550000001", None)
    assert es_nuevo is True
    assert negocio.nombre is None

    otro, _ = alta_o_buscar(s, "5215550000002", "   ")
    assert otro.nombre is None


def test_alta_existente_devuelve_el_mismo_sin_modificarlo(s: Session):
    primero, _ = alta_o_buscar(s, "5215550000001", "Tiendita Lupita")

    segundo, es_nuevo = alta_o_buscar(s, "5215550000001", "Otro nombre de perfil")

    assert es_nuevo is False
    assert segundo.id == primero.id
    assert segundo.nombre == "Tiendita Lupita"
    assert len(s.exec(select(Negocio)).all()) == 1


def test_alta_aisla_por_telefono(s: Session):
    a, nuevo_a = alta_o_buscar(s, "5215550000001", "Lupita")
    b, nuevo_b = alta_o_buscar(s, "5215550000002", "Lupita")
    telegram, nuevo_t = alta_o_buscar(s, "123456789", "Lupita")

    assert (nuevo_a, nuevo_b, nuevo_t) == (True, True, True)
    assert len({a.id, b.id, telegram.id}) == 3
    assert alta_o_buscar(s, "5215550000002", None) == (b, False)


def test_alta_solo_quita_espacios_del_telefono(s: Session):
    negocio, _ = alta_o_buscar(s, "  5215550000001\n", "Lupita")
    assert negocio.telefono == "5215550000001"

    mismo, es_nuevo = alta_o_buscar(s, "5215550000001", None)
    assert (mismo.id, es_nuevo) == (negocio.id, False)

    # Sin más normalización: un "+" o un "1" de más es otra cuenta (no se mezclan).
    distinto, es_nuevo = alta_o_buscar(s, "+5215550000001", None)
    assert es_nuevo is True
    assert distinto.id != negocio.id


def test_alta_sin_telefono_falla(s: Session):
    with pytest.raises(ValueError):
        alta_o_buscar(s, "   ", "Lupita")


# --- clasificar con LLM falso -----------------------------------------------------------------
def test_esquema_es_pequeno_y_estricto():
    assert ESQUEMA_CLASIFICACION["required"] == ["intencion", "pregunta_identidad"]
    assert ESQUEMA_CLASIFICACION["additionalProperties"] is False
    assert set(ESQUEMA_CLASIFICACION["properties"]["intencion"]["enum"]) == {
        i.value for i in Intencion
    }


def test_clasificar_manda_prompt_esquema_y_texto(llm_falso, monkeypatch):
    esquemas: list[dict] = []
    original = llm.extraer_json

    async def espia(sistema: str, usuario: str, esquema: dict) -> dict:
        esquemas.append(esquema)
        return await original(sistema, usuario, esquema)

    monkeypatch.setattr(llm, "extraer_json", espia)
    llm_falso.json_respuestas = [{"intencion": "consultar", "pregunta_identidad": False}]

    resultado = asyncio.run(clasificar("¿Cuánto me debe Don Pepe?"))

    assert resultado == Clasificacion(Intencion.consultar, False)
    assert len(llm_falso.llamadas) == 1
    llamada = llm_falso.llamadas[0]
    assert llamada.funcion == "extraer_json"
    assert llamada.sistema == cargar_prompt("recepcionista")
    assert llamada.usuario == "¿Cuánto me debe Don Pepe?"
    assert esquemas == [ESQUEMA_CLASIFICACION]


@pytest.mark.parametrize("intencion", list(Intencion))
def test_clasificar_devuelve_cada_intencion(llm_falso, intencion: Intencion):
    llm_falso.json_respuestas = [{"intencion": intencion.value, "pregunta_identidad": False}]
    assert asyncio.run(clasificar("algo")) == Clasificacion(intencion, False)


def test_clasificar_pregunta_identidad(llm_falso):
    llm_falso.json_respuestas = [{"intencion": "otro", "pregunta_identidad": True}]
    assert asyncio.run(clasificar("¿Quién eres?")) == Clasificacion(Intencion.otro, True)


@pytest.mark.parametrize(
    "respuesta",
    [
        {"intencion": "pagar", "pregunta_identidad": False},
        {"intencion": "REGISTRAR_CARGO", "pregunta_identidad": False},
        {"intencion": None, "pregunta_identidad": False},
        {"pregunta_identidad": True},
        {"intencion": "consultar"},
        {"intencion": "consultar", "pregunta_identidad": "quizá"},
        {},
    ],
)
def test_clasificar_respuesta_invalida_da_otro(llm_falso, respuesta: dict):
    llm_falso.json_respuestas = [respuesta]
    assert asyncio.run(clasificar("Don Pepe se llevó dos refrescos")) == Clasificacion(
        Intencion.otro, False
    )


def test_clasificar_texto_vacio_no_llama_al_llm(llm_falso):
    assert asyncio.run(clasificar("   ")) == Clasificacion(Intencion.otro, False)
    assert llm_falso.llamadas == []


def test_clasificar_deja_subir_el_error_del_llm(monkeypatch):
    async def falla(sistema: str, usuario: str, esquema: dict) -> dict:
        raise llm.LLMLimiteError("límite", reintentar_en=10)

    monkeypatch.setattr(llm, "extraer_json", falla)
    with pytest.raises(llm.LLMError):
        asyncio.run(clasificar("Rosa me dejó cien"))


# --- clasificar con el modelo real ------------------------------------------------------------
# Los mismos ejemplos que trae prompts/recepcionista.md.
EJEMPLOS_DEL_PROMPT: list[tuple[str, Intencion, bool]] = [
    ("Don Pepe se llevó dos refrescos", Intencion.registrar_cargo, False),
    ("Rosa me dejó cien", Intencion.registrar_abono, False),
    ("¿Cuánto me debe Don Pepe?", Intencion.consultar, False),
    ("No, eran tres, no dos", Intencion.corregir, False),
    ("Gracias", Intencion.otro, False),
    ("¿Quién eres?", Intencion.otro, True),
]

CASOS = sorted((Path(__file__).parent / "casos" / "extraccion").glob("*.json"))
_ESPERA_LIMITE_S = 60.0


def _casos_de_extraccion() -> list[tuple[str, Intencion, bool]]:
    casos = []
    for ruta in CASOS:
        caso = json.loads(ruta.read_text(encoding="utf-8"))
        casos.append((caso["texto"], Intencion(caso["esperado"]["intencion"]), False))
    return casos


@pytest.mark.llm
def test_clasificar_con_modelo_real():
    from app.config import config

    if not config.llm_api_key:
        pytest.skip("Sin LLM_API_KEY")

    casos = EJEMPLOS_DEL_PROMPT + _casos_de_extraccion()

    async def una(texto: str) -> Clasificacion:
        # Plan gratuito: si se agota la cuota por minuto, espera y reintenta una vez.
        try:
            return await clasificar(texto)
        except llm.LLMLimiteError as e:
            await asyncio.sleep(min(e.reintentar_en or _ESPERA_LIMITE_S, _ESPERA_LIMITE_S))
            return await clasificar(texto)

    async def correr() -> list[Clasificacion]:
        return [await una(texto) for texto, _, _ in casos]

    obtenidos = asyncio.run(correr())
    fallas = [
        f"{texto!r}: {o.intencion}/{o.pregunta_identidad} != {i}/{p}"
        for (texto, i, p), o in zip(casos, obtenidos, strict=True)
        if (o.intencion, o.pregunta_identidad) != (i, p)
    ]
    print(f"\nRecepcionista: {len(casos) - len(fallas)} de {len(casos)} aciertos")
    for falla in fallas:
        print("  FALLA", falla)
    assert not fallas, "\n".join(fallas)
