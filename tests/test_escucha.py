"""Escucha sin red (IA-04): el LLM es el `llm_falso` de tests/fakes.py."""

from __future__ import annotations

import asyncio
from datetime import date

import pytest

from app.agentes import escucha
from app.contratos import Extraccion, Intencion
from app.ia import llm

HOY = date(2026, 12, 15)  # martes
TEXTO = "Don Pepe se llevó dos Coca de 600 y un pan de ocho, me paga el viernes"

VALIDA = {
    "intencion": "registrar_cargo",
    "cliente": {"nombre": "Don Pepe", "referencia": None},
    "conceptos": [
        {
            "descripcion": "Coca-Cola 600 ml",
            "cantidad": 2,
            "precio_unitario_centavos": None,
            "precio_sugerido": False,
        },
        {
            "descripcion": "pan",
            "cantidad": 1,
            "precio_unitario_centavos": 800,
            "precio_sugerido": False,
        },
    ],
    "monto_mencionado_centavos": None,
    "fecha_pago": "2026-12-18",
    "texto_original": TEXTO,
    "dudas": [],
}
# cantidad 0 y precio negativo: el contrato los rechaza.
INVALIDA = {
    "intencion": "registrar_cargo",
    "conceptos": [{"descripcion": "pan", "cantidad": 0, "precio_unitario_centavos": -5}],
}


def _extraer(texto: str = TEXTO, **kwargs) -> Extraccion:
    return asyncio.run(escucha.extraer(texto, HOY, **kwargs))


def test_respuesta_valida(llm_falso):
    llm_falso.json_respuestas = [VALIDA]
    resultado = _extraer()
    assert resultado == Extraccion.model_validate(VALIDA)
    assert len(llm_falso.llamadas) == 1
    assert llm_falso.llamadas[0].usuario == TEXTO


def test_invalida_reintenta_con_el_error_y_vale_la_segunda(llm_falso):
    llm_falso.json_respuestas = [INVALIDA, VALIDA]
    resultado = _extraer()
    assert resultado == Extraccion.model_validate(VALIDA)
    assert len(llm_falso.llamadas) == 2
    primera, segunda = llm_falso.llamadas
    assert "no cumplió el esquema" not in primera.sistema
    assert "no cumplió el esquema" in segunda.sistema
    assert "conceptos.0.cantidad" in segunda.sistema
    assert segunda.usuario == TEXTO


def test_invalida_dos_veces_devuelve_otro_con_duda(llm_falso):
    llm_falso.json_respuestas = [INVALIDA, {"intencion": "inventada"}]
    resultado = _extraer()
    assert len(llm_falso.llamadas) == 2
    assert resultado.intencion == Intencion.otro
    assert resultado.texto_original == TEXTO
    assert resultado.dudas == [escucha.DUDA_SIN_EXTRACCION]
    assert resultado.conceptos == []
    assert resultado.monto_mencionado_centavos is None
    assert resultado.fecha_pago is None


def test_respuesta_que_no_es_objeto_cuenta_como_invalida(llm_falso):
    llm_falso.json_respuestas = [["no", "soy", "objeto"], VALIDA]  # type: ignore[list-item]
    assert _extraer().intencion == Intencion.registrar_cargo
    assert len(llm_falso.llamadas) == 2


@pytest.mark.parametrize("texto_del_modelo", ["Don Pepe se llevó cocas", None, "OMITIR"])
def test_texto_original_es_siempre_el_recibido(llm_falso, texto_del_modelo):
    respuesta = dict(VALIDA)
    if texto_del_modelo == "OMITIR":
        del respuesta["texto_original"]
    else:
        respuesta["texto_original"] = texto_del_modelo
    llm_falso.json_respuestas = [respuesta]
    assert _extraer().texto_original == TEXTO


def test_precio_sugerido_siempre_falso(llm_falso):
    respuesta = dict(VALIDA)
    respuesta["conceptos"] = [
        {"descripcion": "Coca-Cola 600 ml", "cantidad": 2, "precio_unitario_centavos": 1800,
         "precio_sugerido": True},
        {"descripcion": "pan", "cantidad": 1, "precio_sugerido": True},
    ]  # fmt: skip
    llm_falso.json_respuestas = [respuesta]
    resultado = _extraer()
    assert [c.precio_sugerido for c in resultado.conceptos] == [False, False]
    # El precio que sí dio el modelo no se toca; el que no dio sigue en None.
    assert [c.precio_unitario_centavos for c in resultado.conceptos] == [1800, None]


def test_sistema_incluye_fecha_dia_giro_y_clientes(llm_falso):
    llm_falso.json_respuestas = [VALIDA]
    _extraer(giro="plomería", clientes_conocidos=["Don Pepe", "Doña Carmen"])
    sistema = llm_falso.llamadas[0].sistema
    assert "2026-12-15" in sistema
    assert "martes" in sistema
    assert "plomería" in sistema
    assert "Don Pepe, Doña Carmen" in sistema
    assert "{" + "calendario}" not in sistema and "{" + "giro}" not in sistema


def test_sin_clientes_conocidos_dice_ninguno(llm_falso):
    llm_falso.json_respuestas = [VALIDA]
    _extraer()
    assert "(ninguno)" in llm_falso.llamadas[0].sistema


def test_errores_del_llm_suben(monkeypatch):
    async def sin_cuota(sistema, usuario, esquema):
        raise llm.LLMLimiteError("429", reintentar_en=30)

    monkeypatch.setattr(llm, "extraer_json", sin_cuota)
    with pytest.raises(llm.LLMLimiteError):
        _extraer()


def test_manda_el_esquema_del_contrato(monkeypatch):
    recibido = {}

    async def falso(sistema, usuario, esquema):
        recibido["esquema"] = esquema
        return VALIDA

    monkeypatch.setattr(llm, "extraer_json", falso)
    _extraer()
    assert recibido["esquema"]["title"] == "Extraccion"
    assert "intencion" in recibido["esquema"]["properties"]


@pytest.mark.parametrize(
    ("hoy", "esperado"),
    [
        (date(2026, 12, 15), {"viernes": "2026-12-18", "martes": "2026-12-22"}),
        (date(2026, 12, 18), {"viernes": "2026-12-25"}),  # hoy viernes → el que entra
    ],
)
def test_calendario_proximo_dia_nunca_es_hoy(hoy, esperado):
    texto = escucha.calendario(hoy)
    for dia, fecha in esperado.items():
        assert f"- el {dia} (el próximo): {fecha}" in texto


@pytest.mark.parametrize(
    ("hoy", "quincena", "fin_de_mes"),
    [
        (date(2026, 12, 3), "2026-12-15", "2026-12-31"),
        (date(2026, 12, 15), "2026-12-31", "2026-12-31"),
        (date(2026, 12, 31), "2027-01-15", "2027-01-31"),
        (date(2027, 2, 10), "2027-02-15", "2027-02-28"),
        (date(2028, 2, 20), "2028-02-29", "2028-02-29"),
    ],
)
def test_calendario_quincena_y_fin_de_mes(hoy, quincena, fin_de_mes):
    texto = escucha.calendario(hoy)
    assert f"- en la quincena: {quincena}" in texto
    assert f"- a fin de mes: {fin_de_mes}" in texto
