"""Recepcionista: alta automática con el primer mensaje y ruteo por intención (IA-03).

- `alta_o_buscar`: código puro. El teléfono del canal es la cuenta; no hay formulario.
- `clasificar`: una llamada corta al LLM con prompts/recepcionista.md.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.agentes import cargar_prompt
from app.contratos import Intencion
from app.db import Negocio
from app.ia import llm  # por módulo: el fixture `llm_falso` lo reemplaza en las pruebas


@dataclass
class Clasificacion:
    intencion: Intencion
    pregunta_identidad: bool = False


# --- Alta -------------------------------------------------------------------------------------
def _buscar_negocio(s: Session, telefono: str) -> Negocio | None:
    return s.exec(select(Negocio).where(Negocio.telefono == telefono)).first()


def alta_o_buscar(s: Session, telefono: str, nombre_perfil: str | None) -> tuple[Negocio, bool]:
    """Devuelve (negocio, es_nuevo). Si es nuevo, el orquestador manda textos.BIENVENIDA.

    El teléfono (o id de chat) que trae el canal es la cuenta: sólo se le quitan espacios de
    los extremos, sin más normalización, para no mezclar cuentas. Si no existe, se crea con el
    nombre de perfil del canal, sin preguntar nada. Un negocio que ya existe no se modifica.
    """
    telefono = telefono.strip()
    if not telefono:
        raise ValueError("alta_o_buscar necesita el teléfono del canal")

    existente = _buscar_negocio(s, telefono)
    if existente is not None:
        return existente, False

    nombre = (nombre_perfil or "").strip() or None
    negocio = Negocio(telefono=telefono, nombre=nombre)
    s.add(negocio)
    try:
        s.commit()
    except IntegrityError:
        # Dos mensajes del mismo número llegaron a la vez y el otro lo creó primero.
        s.rollback()
        existente = _buscar_negocio(s, telefono)
        if existente is None:
            raise
        return existente, False
    s.refresh(negocio)
    return negocio, True


# --- Clasificación ----------------------------------------------------------------------------
ESQUEMA_CLASIFICACION: dict[str, Any] = {
    "title": "Clasificacion",
    "type": "object",
    "properties": {
        "intencion": {"type": "string", "enum": [i.value for i in Intencion]},
        "pregunta_identidad": {"type": "boolean"},
    },
    "required": ["intencion", "pregunta_identidad"],
    "additionalProperties": False,
}


class _Respuesta(BaseModel):
    intencion: Intencion
    pregunta_identidad: bool = Field(strict=True)


async def clasificar(texto: str) -> Clasificacion:
    """Clasifica el mensaje del dueño en una `Intencion` con una sola llamada corta al LLM.

    Si la respuesta del modelo no cumple el esquema (intención desconocida, campos que faltan
    o de otro tipo), devuelve `Intencion.otro`: no se adivina. Un texto vacío es `otro` sin
    llamar al modelo.

    Si el modelo no responde (`llm.LLMError`, incluido `llm.LLMLimiteError`), el error sube
    tal cual: el orquestador decide qué texto ve el usuario y registra el evento `error`.
    """
    texto = texto.strip()
    if not texto:
        return Clasificacion(Intencion.otro)

    respuesta = await llm.extraer_json(cargar_prompt("recepcionista"), texto, ESQUEMA_CLASIFICACION)
    try:
        valida = _Respuesta.model_validate(respuesta)
    except ValidationError:
        return Clasificacion(Intencion.otro)
    return Clasificacion(valida.intencion, valida.pregunta_identidad)
