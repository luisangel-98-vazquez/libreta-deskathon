"""Clientes del negocio (LIB-01).

Coincidencia aproximada sin adivinar: "don pepe" y "Don Pepe" son el mismo; si "Pepe" se
parece a dos clientes, se devuelve la lista para que el dueño elija.

Cómo se decide (sólo entre clientes del mismo negocio):

1. Se normaliza el texto: minúsculas, sin acentos, sin signos y espacios colapsados.
2. Si un cliente tiene exactamente ese nombre normalizado y es el único, es él. Así, cada
   nombre de una lista de `ambiguos` resuelve a su cliente cuando el dueño lo elige.
3. Si no, se compara la "clave" (normalizado sin tratamientos al inicio: "don", "doña", "la"…).
   Un cliente se parece si la clave es igual, si todas las palabras dichas están en su nombre
   ("Pepe" → "Pepe Ruiz") o si `difflib` da una similitud >= `UMBRAL_SIMILITUD` (erratas).
4. Uno parecido: es él. Varios: `ambiguos` (si la referencia deja uno solo, es ése).
   Ninguno: se crea con el nombre como lo dijo el dueño.

Sin nombre, se busca por referencia con la misma lógica y, si no existe, se crea un cliente
cuyo nombre es la referencia. Sin nombre ni referencia se lanza `ValueError` y no se crea nada.
Un cliente que ya existe no se modifica (no se le agrega ni cambia la referencia).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from difflib import SequenceMatcher

from sqlmodel import Session, select

from app.db import Cliente

# Similitud mínima de difflib (0 a 1) entre claves para considerar que dos nombres se parecen.
# 0.85 acepta erratas ("Gonzales" ~ "González", "Pepe Ruis" ~ "Pepe Ruiz") y rechaza nombres
# distintos que comparten letras ("María" ≠ "Mario" = 0.80, "Pepe" ≠ "Pepa" = 0.75).
UMBRAL_SIMILITUD = 0.85

# Tratamientos que no forman parte del nombre; se quitan sólo al inicio y ya normalizados.
TRATAMIENTOS = frozenset(
    {
        "don",
        "dona",
        "sr",
        "sra",
        "srta",
        "srita",
        "senor",
        "senora",
        "senorita",
        "seno",
        "la",
        "el",
        "lic",
        "ing",
        "dr",
        "dra",
    }
)


@dataclass
class Resultado:
    cliente: Cliente | None = None
    ambiguos: list[str] | None = None
    es_nuevo: bool = False


def normalizar(texto: str | None) -> str:
    """Minúsculas, sin acentos, sin signos y espacios colapsados: "Doña  Lupe." → "dona lupe"."""
    if not texto:
        return ""
    sin_acentos = "".join(
        c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c)
    )
    return " ".join(re.sub(r"[^\w\s]", " ", sin_acentos.lower()).split())


def clave(texto: str | None) -> str:
    """Normalizado sin tratamientos al inicio: "Don Pepe" → "pepe", "La Sra. Lupe" → "lupe".

    Si sólo hay tratamientos ("la señora") se deja el normalizado completo.
    """
    palabras = normalizar(texto).split()
    i = 0
    while i < len(palabras) and palabras[i] in TRATAMIENTOS:
        i += 1
    return " ".join(palabras[i:]) if i < len(palabras) else " ".join(palabras)


def similitud(dicho: str, guardado: str) -> float:
    """Qué tanto se parece lo dicho a lo guardado (0 a 1), comparando claves.

    1.0 si las claves son iguales o si todas las palabras dichas están en lo guardado.
    """
    a, b = clave(dicho), clave(guardado)
    if not a or not b:
        return 0.0
    if a == b or set(a.split()) <= set(b.split()):
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def _limpiar(texto: str | None) -> str:
    """Quita espacios sobrantes sin cambiar mayúsculas ni acentos."""
    return " ".join((texto or "").split())


def _parecidos(
    dicho: str, clientes: Iterable[Cliente], textos: Callable[[Cliente], list[str]]
) -> list[Cliente]:
    """Clientes parecidos a lo dicho, del más al menos parecido (empate: por nombre)."""
    puntuados = []
    for c in clientes:
        puntos = max((similitud(dicho, t) for t in textos(c) if t), default=0.0)
        if puntos >= UMBRAL_SIMILITUD:
            puntuados.append((puntos, c))
    puntuados.sort(key=lambda p: (-p[0], normalizar(p[1].nombre)))
    return [c for _, c in puntuados]


def _buscar(
    dicho: str, clientes: list[Cliente], textos: Callable[[Cliente], list[str]]
) -> list[Cliente]:
    """Coincidencia exacta única (normalizada) o, si no, todos los parecidos."""
    exactos = [c for c in clientes if normalizar(dicho) in {normalizar(t) for t in textos(c)}]
    if len(exactos) == 1:
        return exactos
    return _parecidos(dicho, clientes, textos)


def _crear(s: Session, negocio_id: int, nombre: str, referencia: str | None) -> Resultado:
    cliente = Cliente(negocio_id=negocio_id, nombre=nombre, referencia=referencia)
    s.add(cliente)
    s.commit()
    s.refresh(cliente)
    return Resultado(cliente=cliente, es_nuevo=True)


def _normalizar_datos(nombre: str | None, referencia: str | None) -> tuple[str, str | None]:
    """Limpia nombre y referencia; lanza `ValueError` si no queda ninguno."""
    nombre = _limpiar(nombre)
    referencia = _limpiar(referencia) or None
    if not normalizar(nombre):
        nombre = ""
    if referencia and not normalizar(referencia):
        referencia = None
    if not nombre and not referencia:
        raise ValueError("LIB-01: se necesita el nombre o la referencia del cliente")
    return nombre, referencia


def _encontrar(s: Session, negocio_id: int, nombre: str, referencia: str | None) -> list[Cliente]:
    clientes = list(s.exec(select(Cliente).where(Cliente.negocio_id == negocio_id)).all())
    if nombre:
        encontrados = _buscar(nombre, clientes, lambda c: [c.nombre])
        if len(encontrados) > 1 and referencia:
            por_referencia = _parecidos(referencia, encontrados, lambda c: [c.referencia or ""])
            if len(por_referencia) == 1:
                encontrados = por_referencia
        return encontrados
    return _buscar(referencia, clientes, lambda c: [c.referencia or "", c.nombre])


def buscar(
    s: Session, negocio_id: int, nombre: str | None, referencia: str | None = None
) -> Resultado:
    """Como `buscar_o_crear` pero NUNCA crea ni escribe nada (para consultas de lectura).

    - Uno: `Resultado(cliente=...)`. Varios parecidos: `Resultado(ambiguos=[nombres])`.
    - Ninguno: `Resultado()` (sin cliente ni ambiguos).
    Lanza `ValueError` si no hay nombre ni referencia.
    """
    nombre, referencia = _normalizar_datos(nombre, referencia)
    encontrados = _encontrar(s, negocio_id, nombre, referencia)
    if len(encontrados) == 1:
        return Resultado(cliente=encontrados[0])
    return Resultado(ambiguos=[c.nombre for c in encontrados] or None)


def buscar_o_crear(
    s: Session, negocio_id: int, nombre: str | None, referencia: str | None = None
) -> Resultado:
    """Encuentra al cliente de este negocio, avisa si hay varios parecidos o lo crea.

    - Encontrado: `Resultado(cliente=..., es_nuevo=False)`.
    - Varios parecidos: `Resultado(ambiguos=[nombres])`; no crea ni elige.
    - Ninguno: crea con el nombre tal como lo dijo el dueño y `es_nuevo=True`.

    Lanza `ValueError` si no hay nombre ni referencia (no se crea un cliente vacío).
    """
    nombre, referencia = _normalizar_datos(nombre, referencia)
    encontrados = _encontrar(s, negocio_id, nombre, referencia)
    if len(encontrados) == 1:
        return Resultado(cliente=encontrados[0])
    if encontrados:
        return Resultado(ambiguos=[c.nombre for c in encontrados])
    return _crear(s, negocio_id, nombre or referencia, referencia)
