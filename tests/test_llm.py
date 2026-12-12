"""Cliente de LLM compatible con OpenAI (IA-01), con httpx simulado: sin red ni llaves reales."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from functools import partial
from typing import Any

import httpx
import pytest

from app.config import Config
from app.ia import llm

LLAVE = "llave-secreta-de-prueba"
ESQUEMA = {
    "title": "Extraccion",
    "type": "object",
    "properties": {"intencion": {"type": "string"}},
    "required": ["intencion"],
}


def _respuesta_texto(contenido: str | None) -> dict[str, Any]:
    return {"choices": [{"message": {"role": "assistant", "content": contenido}}]}


def _respuesta_herramienta(nombre: str, argumentos: dict[str, Any], id_: str = "c1") -> dict:
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": id_,
                            "type": "function",
                            "function": {"name": nombre, "arguments": json.dumps(argumentos)},
                        }
                    ],
                }
            }
        ]
    }


class Servidor:
    """Responde en cola y guarda cada petición recibida."""

    def __init__(self, respuestas: list[httpx.Response]) -> None:
        self.respuestas = respuestas
        self.peticiones: list[httpx.Request] = []

    def __call__(self, peticion: httpx.Request) -> httpx.Response:
        self.peticiones.append(peticion)
        assert self.respuestas, "El servidor simulado no tiene más respuestas"
        return self.respuestas.pop(0)

    def cuerpo(self, i: int) -> dict[str, Any]:
        return json.loads(self.peticiones[i].content)


@pytest.fixture
def configurar(monkeypatch) -> Callable[..., Servidor]:
    def _configurar(
        *respuestas: httpx.Response,
        base: str = "https://proveedor.test/v1beta/openai/",
        llave: str = LLAVE,
    ) -> Servidor:
        servidor = Servidor(list(respuestas))
        monkeypatch.setattr(
            llm, "config", Config(llm_base_url=base, llm_api_key=llave, llm_model="modelo-x")
        )
        monkeypatch.setattr(
            llm, "_cliente", lambda: httpx.AsyncClient(transport=httpx.MockTransport(servidor))
        )
        return servidor

    return _configurar


# --- extraer_json -------------------------------------------------------------------------------
def test_extraer_json_manda_esquema_estricto_y_temperatura_cero(configurar):
    servidor = configurar(httpx.Response(200, json=_respuesta_texto('{"intencion": "venta"}')))

    resultado = asyncio.run(llm.extraer_json("sistema", "Don Pepe, 2 cocas", ESQUEMA))

    assert resultado == {"intencion": "venta"}
    peticion = servidor.peticiones[0]
    assert str(peticion.url) == "https://proveedor.test/v1beta/openai/chat/completions"
    assert peticion.headers["authorization"] == f"Bearer {LLAVE}"
    cuerpo = servidor.cuerpo(0)
    assert cuerpo["model"] == "modelo-x"
    assert cuerpo["temperature"] == 0
    assert cuerpo["messages"] == [
        {"role": "system", "content": "sistema"},
        {"role": "user", "content": "Don Pepe, 2 cocas"},
    ]
    assert cuerpo["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "Extraccion", "schema": ESQUEMA, "strict": True},
    }


@pytest.mark.parametrize("base", ["https://proveedor.test/v1", "https://proveedor.test/v1/"])
def test_url_con_o_sin_diagonal_final(configurar, base):
    servidor = configurar(httpx.Response(200, json=_respuesta_texto("{}")), base=base)

    asyncio.run(llm.extraer_json("s", "u", ESQUEMA))

    assert str(servidor.peticiones[0].url) == "https://proveedor.test/v1/chat/completions"


def test_extraer_json_acepta_cercas_de_markdown(configurar):
    configurar(httpx.Response(200, json=_respuesta_texto('```json\n{"intencion": "abono"}\n```')))

    assert asyncio.run(llm.extraer_json("s", "u", ESQUEMA)) == {"intencion": "abono"}


def test_si_ignora_el_esquema_reintenta_en_modo_json(configurar):
    servidor = configurar(
        httpx.Response(200, json=_respuesta_texto("Claro, Don Pepe compró dos cocas.")),
        httpx.Response(200, json=_respuesta_texto('{"intencion": "venta"}')),
    )

    resultado = asyncio.run(llm.extraer_json("sistema", "u", ESQUEMA))

    assert resultado == {"intencion": "venta"}
    segundo = servidor.cuerpo(1)
    assert segundo["response_format"] == {"type": "json_object"}
    assert segundo["temperature"] == 0
    assert segundo["messages"][0]["content"].startswith("sistema")
    assert json.dumps(ESQUEMA, ensure_ascii=False) in segundo["messages"][0]["content"]


def test_si_rechaza_json_schema_reintenta_en_modo_json(configurar):
    servidor = configurar(
        httpx.Response(400, json={"error": {"message": "json_schema no soportado"}}),
        httpx.Response(200, json=_respuesta_texto('{"intencion": "consulta"}')),
    )

    assert asyncio.run(llm.extraer_json("s", "u", ESQUEMA)) == {"intencion": "consulta"}
    assert servidor.cuerpo(1)["response_format"] == {"type": "json_object"}


def test_si_tampoco_hay_json_al_segundo_intento_falla_claro(configurar):
    configurar(
        httpx.Response(200, json=_respuesta_texto("no sé")),
        httpx.Response(200, json=_respuesta_texto("tampoco")),
    )

    with pytest.raises(llm.LLMError, match="JSON"):
        asyncio.run(llm.extraer_json("s", "u", ESQUEMA))


# --- Errores ------------------------------------------------------------------------------------
def test_429_da_error_de_limite_sin_reintentar(configurar):
    servidor = configurar(
        httpx.Response(
            429,
            headers={"retry-after": "30"},
            json={"error": {"message": "Quota exceeded " + "x" * 5000}},
        )
    )

    with pytest.raises(llm.LLMLimiteError) as error:
        asyncio.run(llm.extraer_json("s", "u", ESQUEMA))

    assert error.value.reintentar_en == 30.0
    assert "límite" in str(error.value)
    assert len(str(error.value)) < 400  # no se copia el cuerpo completo
    assert len(servidor.peticiones) == 1


def test_el_error_nunca_incluye_la_llave(configurar):
    configurar(httpx.Response(401, json={"error": {"message": f"API key {LLAVE} not valid"}}))

    with pytest.raises(llm.LLMError) as error:
        asyncio.run(llm.extraer_json("s", "u", ESQUEMA))

    assert LLAVE not in str(error.value)
    assert not isinstance(error.value, llm.LLMLimiteError)


def test_error_del_servidor_no_reintenta(configurar):
    servidor = configurar(httpx.Response(503, text="<html>caído</html>"))

    with pytest.raises(llm.LLMError, match="503"):
        asyncio.run(llm.extraer_json("s", "u", ESQUEMA))
    assert len(servidor.peticiones) == 1


def test_sin_llave_falla_antes_de_llamar(configurar):
    servidor = configurar(llave="")

    with pytest.raises(llm.LLMError, match="LLM_API_KEY"):
        asyncio.run(llm.extraer_json("s", "u", ESQUEMA))
    assert servidor.peticiones == []


def test_falla_de_red_da_error_claro(monkeypatch):
    def caido(peticion: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sin red", request=peticion)

    monkeypatch.setattr(
        llm, "config", Config(llm_base_url="https://x.test", llm_api_key=LLAVE, llm_model="m")
    )
    monkeypatch.setattr(
        llm, "_cliente", lambda: httpx.AsyncClient(transport=httpx.MockTransport(caido))
    )

    with pytest.raises(llm.LLMError, match="conectar"):
        asyncio.run(llm.extraer_json("s", "u", ESQUEMA))


# --- Herramientas -------------------------------------------------------------------------------
class SesionFalsa:
    pass


def saldo_cliente(s: SesionFalsa, negocio_id: int, nombre: str) -> dict:
    """Saldo de un cliente por nombre."""
    return {"cliente": nombre, "negocio": negocio_id, "saldo_centavos": 9400, "saldo": "$94"}


async def deudores(s: SesionFalsa, negocio_id: int, min_dias: int | None = None) -> list[dict]:
    """Clientes con saldo."""
    return [{"cliente": "Don Pepe", "min_dias": min_dias}]


def test_definicion_de_herramienta_expone_solo_lo_no_amarrado():
    sesion = SesionFalsa()
    por_posicion = llm.definicion_herramienta("saldo_cliente", partial(saldo_cliente, sesion, 7))
    por_nombre = llm.definicion_herramienta("deudores", partial(deudores, s=sesion, negocio_id=7))

    assert por_posicion == {
        "type": "function",
        "function": {
            "name": "saldo_cliente",
            "description": "Saldo de un cliente por nombre.",
            "parameters": {
                "type": "object",
                "properties": {"nombre": {"type": "string"}},
                "required": ["nombre"],
            },
        },
    }
    assert por_nombre["function"]["parameters"] == {
        "type": "object",
        "properties": {"min_dias": {"type": "integer"}},
        "required": [],
    }


def test_herramienta_sin_amarrar_la_sesion_falla_claro():
    with pytest.raises(TypeError, match="partial"):
        llm.definicion_herramienta("saldo_cliente", saldo_cliente)


def test_bucle_llama_la_herramienta_y_devuelve_el_texto_final(configurar):
    servidor = configurar(
        httpx.Response(200, json=_respuesta_herramienta("saldo_cliente", {"nombre": "Pepe"})),
        httpx.Response(200, json=_respuesta_texto("Don Pepe te debe $94.")),
    )
    herramientas = {
        "saldo_cliente": partial(saldo_cliente, SesionFalsa(), 7),
        "deudores": partial(deudores, s=SesionFalsa(), negocio_id=7),
    }

    texto = asyncio.run(
        llm.responder_con_herramientas("sistema", "¿Cuánto debe Pepe?", herramientas)
    )

    assert texto == "Don Pepe te debe $94."
    primero = servidor.cuerpo(0)
    assert primero["temperature"] == 0
    assert [t["function"]["name"] for t in primero["tools"]] == ["saldo_cliente", "deudores"]
    mensajes = servidor.cuerpo(1)["messages"]
    assert [m["role"] for m in mensajes] == ["system", "user", "assistant", "tool"]
    assert mensajes[2]["tool_calls"][0]["id"] == "c1"
    assert "content" not in mensajes[2]  # el null no se reenvía
    assert mensajes[3]["tool_call_id"] == "c1"
    assert json.loads(mensajes[3]["content"]) == {
        "cliente": "Pepe",
        "negocio": 7,
        "saldo_centavos": 9400,
        "saldo": "$94",
    }


def test_bucle_ejecuta_herramientas_async(configurar):
    servidor = configurar(
        httpx.Response(200, json=_respuesta_herramienta("deudores", {"min_dias": 15})),
        httpx.Response(200, json=_respuesta_texto("Sólo Don Pepe.")),
    )
    herramientas = {"deudores": partial(deudores, s=SesionFalsa(), negocio_id=7)}

    assert asyncio.run(llm.responder_con_herramientas("s", "u", herramientas)) == "Sólo Don Pepe."
    resultado = json.loads(servidor.cuerpo(1)["messages"][3]["content"])
    assert resultado == [{"cliente": "Don Pepe", "min_dias": 15}]


def test_el_modelo_no_puede_pisar_lo_amarrado(configurar):
    servidor = configurar(
        httpx.Response(
            200, json=_respuesta_herramienta("deudores", {"negocio_id": 99, "min_dias": 1})
        ),
        httpx.Response(200, json=_respuesta_texto("No pude.")),
    )
    herramientas = {"deudores": partial(deudores, s=SesionFalsa(), negocio_id=7)}

    asyncio.run(llm.responder_con_herramientas("s", "u", herramientas))

    resultado = json.loads(servidor.cuerpo(1)["messages"][3]["content"])
    assert "negocio_id" in resultado["error"]


def test_herramienta_desconocida_vuelve_como_error_al_modelo(configurar):
    servidor = configurar(
        httpx.Response(200, json=_respuesta_herramienta("borrar_todo", {})),
        httpx.Response(200, json=_respuesta_texto("No puedo hacer eso.")),
    )

    texto = asyncio.run(llm.responder_con_herramientas("s", "u", {}))

    assert texto == "No puedo hacer eso."
    assert "error" in json.loads(servidor.cuerpo(1)["messages"][3]["content"])


def test_herramienta_que_falla_vuelve_como_error_al_modelo(configurar):
    def saldo_cliente(nombre: str) -> dict:
        """Saldo de un cliente."""
        raise ValueError("nombre vacío")

    servidor = configurar(
        httpx.Response(200, json=_respuesta_herramienta("saldo_cliente", {"nombre": ""})),
        httpx.Response(200, json=_respuesta_texto("¿De quién me preguntas?")),
    )

    texto = asyncio.run(llm.responder_con_herramientas("s", "u", {"saldo_cliente": saldo_cliente}))

    assert texto == "¿De quién me preguntas?"
    assert "error" in json.loads(servidor.cuerpo(1)["messages"][3]["content"])


def test_limite_de_vueltas_lanza_error_claro(configurar):
    servidor = configurar(
        *[
            httpx.Response(200, json=_respuesta_herramienta("deudores", {}, id_=f"c{i}"))
            for i in range(3)
        ]
    )
    herramientas = {"deudores": partial(deudores, s=SesionFalsa(), negocio_id=7)}

    with pytest.raises(llm.LLMError, match="3 vueltas"):
        asyncio.run(llm.responder_con_herramientas("s", "u", herramientas, max_vueltas=3))
    assert len(servidor.peticiones) == 3


def test_429_en_herramientas_da_error_de_limite(configurar):
    configurar(httpx.Response(429, json={"error": {"message": "Resource exhausted"}}))

    with pytest.raises(llm.LLMLimiteError):
        asyncio.run(llm.responder_con_herramientas("s", "u", {}))
