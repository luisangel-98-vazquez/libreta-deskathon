# Contratos

Frontera entre los cuatro frentes. Cambiarlos = PR propio con `CONTRATO:` en el título, aprobado
por el equipo. El código fuente de verdad es `app/contratos.py` y `app/db.py`; este archivo lo
explica. Dinero siempre en centavos enteros.

## 1. Salida de Escucha: `Extraccion`

Esquema JSON generado: `docs/extraccion.schema.json` (`python scripts/exportar_schema.py`).

```json
{
  "intencion": "registrar_cargo",
  "cliente": {"nombre": "Don Pepe", "referencia": null},
  "conceptos": [
    {"descripcion": "Coca-Cola 600 ml", "cantidad": 2, "precio_unitario_centavos": null, "precio_sugerido": false},
    {"descripcion": "pan", "cantidad": 1, "precio_unitario_centavos": 800, "precio_sugerido": false}
  ],
  "monto_mencionado_centavos": null,
  "fecha_pago": "2026-12-18",
  "texto_original": "Don Pepe se llevó dos Coca de 600 y un pan de ocho, me paga el viernes",
  "dudas": []
}
```

- `intencion`: `registrar_cargo` | `registrar_abono` | `consultar` | `corregir` | `otro`.
- Escucha sólo llena precios dichos. `completar_precios` llena los demás desde el catálogo y
  pone `precio_sugerido: true`. Si el producto nunca se anotó, queda `null` y se hace la única
  pregunta permitida (`textos.PRODUCTO_NUEVO`).

## 2. Tablas (`app/db.py`)

| Tabla | Campos |
| --- | --- |
| negocios | id, telefono (único: es la cuenta), nombre, giro, creado_en |
| clientes | id, negocio_id, nombre, referencia |
| precios | id, negocio_id, concepto (minúsculas), precio_centavos, actualizado_en |
| movimientos | id, negocio_id, cliente_id, tipo (`cargo`/`abono`), total_centavos, detalle_json, estado (`borrador`/`aprobado`/`anulado`), fecha_pago, audio_id, creado_en |
| audios | id, ruta, duracion_s, transcripcion |
| recordatorios | id, negocio_id, cliente_id, fecha, estado (`pendiente`/`enviado`/`cancelado`) |
| eventos | id, negocio_id, tipo, datos_json, creado_en (UTC) |

Saldo = cargos aprobados − abonos aprobados (`contador.saldo`). Nunca se guarda.
`detalle_json` de un movimiento = la `Extraccion` ya completada (`model_dump(mode="json")`).

## 3. Botones

`id` del botón = `<accion>:<movimiento_id>`. Acciones: `guardar`, `corregir`, `detalle`,
`ya_pago`, `recordar_lunes`. Título de máximo 20 caracteres.

## 4. Herramientas de Memoria (`app/libreta/consultas.py`)

| Función | Devuelve |
| --- | --- |
| `saldo_cliente(nombre)` | `{cliente, saldo_centavos, saldo, movimientos:[{fecha, tipo, total}]}` o `{ambiguo:[nombres]}` |
| `deudores(min_dias=None)` | `[{cliente, saldo_centavos, saldo, desde}]` de mayor a menor |
| `movimientos_cliente(nombre, limite=10)` | `[{fecha, tipo, detalle, total}]` |
| `total_por_cobrar()` | `{total_centavos, total, clientes}` |

Los montos vienen también formateados (`"$94"`) para que el LLM sólo los copie.

## 5. API del panel

- `GET /api/eventos?desde=<id>` → `[{id, negocio_id, tipo, datos, creado_en}]` en orden.
- `POST /api/demo/simular-fecha` con `{"fecha": "2026-12-18"}` → corre el Cobrador con esa fecha.
- `POST /api/demo/reiniciar` → borra los datos y vuelve a sembrar la demo.

### `datos` de cada evento

El panel se construye sólo con esto. Montos en centavos y también formateados.

| tipo | datos |
| --- | --- |
| `mensaje_recibido` | `{canal, tipo, texto}` |
| `transcripcion` | `{texto, duracion_s}` |
| `intencion` | `{intencion}` |
| `extraccion` | `{extraccion}` (la `Extraccion` tal como salió de Escucha) |
| `completado_con_historial` | `{sugeridos: [{descripcion, precio_centavos, precio}]}` |
| `calculo` | `{total_centavos, total, diferencia_centavos}` |
| `borrador` | `{movimiento_id, cliente, tipo, total, fecha_pago}`; si corrige otro movimiento, también `corrige_movimiento_id` |
| `aprobacion` | `{movimiento_id, cliente, saldo_centavos, saldo}` |
| `consulta` | `{pregunta, herramientas: [nombres]}` |
| `respuesta` | `{texto}`; el resumen semanal del Cobrador agrega `fecha` y `aviso: "resumen"` |
| `recordatorio_programado` | `{cliente, fecha}` |
| `recordatorio_enviado` | `{cliente, saldo, mensaje_para_cliente, fecha, aviso}` (`fecha` y `aviso` evitan repetir el aviso del día) |
| `error` | `{paso, detalle}` (nunca llaves ni trazas completas) |
