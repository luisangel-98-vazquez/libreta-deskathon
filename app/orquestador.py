"""Orquestador: el recorrido de un mensaje por los agentes (ORQ-01).

Cada paso registra su evento para el panel. Pasos (docs/contratos.md, "Flujo de un mensaje"):

1. Recepcionista: buscar o crear el negocio por teléfono; si es nuevo, bienvenida y fin.
2. Botón (guardar:<id> / corregir:<id>) -> movimientos.aprobar / pedir corrección.
3. Audio -> canal.descargar_audio -> stt.transcribir           [evento transcripcion]
4. Recepcionista.clasificar(texto)                             [evento intencion]
5a. registrar_cargo / registrar_abono:
    Escucha.extraer                                            [evento extraccion]
    completar.completar_precios                                [evento completado_con_historial]
    contador.total_conceptos                                   [evento calculo]
    movimientos.crear_borrador + canal.enviar_botones          [evento borrador]
5b. consultar: Memoria.responder                               [eventos consulta, respuesta]
5c. corregir: Escucha.extraer + movimientos.corregir
5d. otro: textos.NO_ENTENDI
"""

from __future__ import annotations

from app.contratos import MensajeEntrante


async def procesar(mensaje: MensajeEntrante) -> None:
    raise NotImplementedError("ORQ-01")
