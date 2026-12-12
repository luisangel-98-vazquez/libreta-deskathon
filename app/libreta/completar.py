"""Completar con el historial del negocio (LIB-04).

Regla: la IA nunca inventa dinero y el agente no hace cuestionarios. Lo que falte sale del
catálogo propio del negocio (tabla `precios`) y se marca `precio_sugerido=True`.
Si un concepto nunca se ha anotado, queda en None y el flujo hace LA ÚNICA pregunta permitida:
"Es la primera vez que anotas X. ¿A cuánto la das?"

Cómo se buscan los conceptos: se compara la forma normalizada (`normalizar_concepto`), igual al
guardar y al buscar: "Coca-Cola 600ml", "coca cola 600 ml" y "COCA COLA  600 ML" son el mismo.
No hay coincidencia aproximada: "Coca" no es "Coca-Cola 600 ml" (eso sería adivinar un precio).
Si hubiera varias filas con el mismo concepto normalizado, manda la más reciente (mayor id), que
es también la que actualiza `recordar_precios`.
"""

from __future__ import annotations

import re

from sqlmodel import Session, select

from app import contador
from app.contratos import Extraccion
from app.db import Precio, ahora
from app.libreta.clientes import normalizar


def normalizar_concepto(texto: str | None) -> str:
    """Clave del catálogo: minúsculas, sin acentos ni signos, número y unidad separados.

    "Coca-Cola 600ml" → "coca cola 600 ml"; "Pán  dulce" → "pan dulce".
    """
    separado = re.sub(r"(\d)([^\W\d_])", r"\1 \2", normalizar(texto))
    return re.sub(r"([^\W\d_])(\d)", r"\1 \2", separado)


def _catalogo(s: Session, negocio_id: int) -> dict[str, Precio]:
    """Concepto normalizado → fila más reciente del catálogo del negocio."""
    filas = s.exec(select(Precio).where(Precio.negocio_id == negocio_id).order_by(Precio.id)).all()
    return {normalizar_concepto(p.concepto): p for p in filas}  # el último (mayor id) gana


def completar_precios(extraccion: Extraccion, negocio_id: int, s: Session) -> Extraccion:
    """Devuelve una copia con precios faltantes llenados desde el catálogo.

    - Precio dicho en voz: no se toca.
    - Sin precio y en el catálogo: se llena y se marca `precio_sugerido=True`.
    - Sin precio y fuera del catálogo: queda None (el orquestador hace la única pregunta).
    No registra eventos; el orquestador usa `datos_completado` para `completado_con_historial`.
    """
    copia = extraccion.model_copy(deep=True)
    faltan = [c for c in copia.conceptos if c.precio_unitario_centavos is None]
    if not faltan:
        return copia
    catalogo = _catalogo(s, negocio_id)
    for concepto in faltan:
        fila = catalogo.get(normalizar_concepto(concepto.descripcion))
        if fila is None:
            concepto.precio_sugerido = False
            continue
        concepto.precio_unitario_centavos = fila.precio_centavos
        concepto.precio_sugerido = True
    return copia


def datos_completado(extraccion: Extraccion) -> dict:
    """`datos` del evento `completado_con_historial` a partir de la extracción ya completada.

    {"sugeridos": [{"descripcion", "precio_centavos", "precio"}]} con el precio unitario.
    """
    return {
        "sugeridos": [
            {
                "descripcion": c.descripcion,
                "precio_centavos": c.precio_unitario_centavos,
                "precio": contador.formato_pesos(c.precio_unitario_centavos),
            }
            for c in extraccion.conceptos
            if c.precio_sugerido and c.precio_unitario_centavos is not None
        ]
    }


def recordar_precios(extraccion: Extraccion, negocio_id: int, s: Session) -> None:
    """Tras aprobar, guarda los precios dichos en voz como los nuevos del catálogo.

    Sólo los dichos (`precio_sugerido=False`) y mayores a cero: un sugerido ya está en el
    catálogo y un "se lo regalé" ($0) no debe volverse el precio de siempre. Si el mismo
    concepto viene dos veces, gana el último. Crea la fila o actualiza la más reciente.
    """
    dichos: dict[str, int] = {}
    for c in extraccion.conceptos:
        if c.precio_sugerido or not c.precio_unitario_centavos:
            continue
        clave = normalizar_concepto(c.descripcion)
        if clave:
            dichos[clave] = c.precio_unitario_centavos
    if not dichos:
        return
    catalogo = _catalogo(s, negocio_id)
    for clave, precio_centavos in dichos.items():
        fila = catalogo.get(clave)
        if fila is None:
            fila = Precio(negocio_id=negocio_id, concepto=clave, precio_centavos=precio_centavos)
        else:
            fila.concepto = clave
            fila.precio_centavos = precio_centavos
            fila.actualizado_en = ahora()
        s.add(fila)
    s.commit()
