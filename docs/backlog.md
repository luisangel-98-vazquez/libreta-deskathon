# Backlog: división por frente y por agente

Todo el código lo hace **Claude Code con sus subagentes** (`.claude/agents/`): la sesión principal
coordina, delega cada tarea en el subagente de su frente, pide revisión al `revisor` y une a
`master`. **Quién** dice si la tarea la hace una persona (decisiones, cuentas, grabaciones), el
agente (código) o ambos.

Ya está en el esqueleto: contratos en código, Contador básico, tablas, eventos y
`GET /api/eventos`, verificación y lectura del webhook de WhatsApp, prompts iniciales, 8 casos
de prueba de Escucha y CI. La Fase 0 agrega dobles de prueba (`tests/fakes.py`) y la
configuración que necesitan las olas 1 y 2.

## Resumen

| ID | Tarea | Frente | Quién | Depende de | Día |
| --- | --- | --- | --- | --- | --- |
| INF-02 | App de Meta, número de prueba y webhook verificado | canal-infra | Persona | INF-03 | Vie 11 |
| INF-03 | Túnel HTTPS (o despliegue) con URL estable | canal-infra | Ambos | — | Vie 11 |
| INF-04 | WhatsApp: enviar texto, botones y descargar audio | canal-infra | Agente | — (INF-02 sólo para probar en real) | Sáb 12 |
| INF-05 | Telegram con polling (respaldo) | canal-infra | Agente | — | Sáb 12 |
| ORQ-01 | Orquestador de punta a punta | canal-infra | Agente | IA-03, IA-04, LIB-03, LIB-04 (prueba con `tests/fakes.py`) | Sáb 12–Dom 13 |
| INF-06 | Arranque de demo y chequeo previo | canal-infra | Agente | ORQ-01, LIB-06 | Lun 14 |
| IA-01 | Cliente de LLM: salida estructurada y herramientas | agentes-ia | Agente | — (proveedor por `.env`) | Vie 11 |
| IA-02 | Transcripción con Groq y respaldo local | agentes-ia | Agente | — | Vie 11 |
| IA-05 | 20 casos de prueba con notas reales | agentes-ia | Ambos | Entrevistas | Vie 11–Sáb 12 |
| IA-03 | Recepcionista: alta y clasificación | agentes-ia | Agente | IA-01, LIB-01 | Sáb 12 |
| IA-04 | Escucha: extracción al contrato | agentes-ia | Agente | IA-01 | Sáb 12 |
| IA-06 | Memoria: respuestas con herramientas | agentes-ia | Agente | IA-01, LIB-05 | Dom 13 |
| IA-07 | Correcciones por voz contra el último borrador | agentes-ia | Agente | IA-04, LIB-07 | Dom 13 |
| IA-08 | Redacción del mensaje del Cobrador | agentes-ia | Agente | IA-01 | Dom 13 |
| LIB-01 | Buscar o crear cliente, con ambigüedad | libreta-cobros | Agente | — | Vie 11 |
| LIB-02 | Datos de la demo y reinicio | libreta-cobros | Agente | LIB-01 | Vie 11 |
| LIB-03 | Borrador → aprobado | libreta-cobros | Agente | LIB-01 | Sáb 12 |
| LIB-04 | Catálogo: completar y recordar precios | libreta-cobros | Agente | LIB-01 | Sáb 12 |
| LIB-05 | Consultas para Memoria | libreta-cobros | Agente | LIB-03 | Sáb 12 |
| LIB-06 | Cobrador: recordatorios, simular fecha, resumen | libreta-cobros | Agente | LIB-03, INF-04 | Dom 13 |
| LIB-07 | Abonos y correcciones | libreta-cobros | Agente | LIB-03 | Dom 13 |
| PAN-01 | Panel conectado a `/api/eventos` | panel-ux | Agente | — | Sáb 12 |
| PAN-02 | Modo demo con eventos fijos | panel-ux | Agente | PAN-01 | Sáb 12 |
| PAN-03 | Botones del presentador | panel-ux | Agente | LIB-06, LIB-02 | Dom 13 |
| PAN-04 | Textos finales tras la prueba con usuario | panel-ux | Ambos | Prueba del lunes | Lun 14 |
| PAN-05 | Capturas, envío a Deska, guion y video | panel-ux | Persona | PAN-03 | Lun 14–Mar 15 |

## Plan por olas

Cada ola corre en paralelo: una tarea = un worktree (`../libreta-<ID>`, rama `feat/<ID>-<slug>`)
= un subagente. Al terminar la ola, el `revisor` revisa cada rama, se une a `master` y la ola
siguiente parte de ese `master`.

| Ola | Tareas en paralelo (código) | Personas, en paralelo | Empieza cuando |
| --- | --- | --- | --- |
| 0 | Fase 0: base común en `chore/fase-0` | Llaves de AI Studio (LLM) y Groq (STT); INF-03; INF-02; grabaciones IA-05 | — |
| 1 | IA-01, IA-02 · LIB-01 · INF-04, INF-05 · PAN-01 | Siguen INF-02 e IA-05 | Fase 0 unida |
| 2 | IA-03, IA-04 · LIB-02, LIB-03, LIB-04 · PAN-02 | Revisar casos de IA-05 | Ola 1 unida |
| 3 | LIB-05, LIB-07 · LIB-06 + IA-08 (libreta-cobros, misma rama) · ORQ-01 | — | Ola 2 unida |
| 4 | IA-06, IA-07 · PAN-03 · INF-06 · primera prueba real por WhatsApp | Prueba con usuario | ORQ-01 unido e INF-02 listo |
| 5 | Ajustes de PAN-04 | PAN-04, PAN-05 | Demo funcionando |

### Archivos compartidos (para que los PR no choquen)

| Archivo | Regla |
| --- | --- |
| `pyproject.toml` | Las dependencias de las olas 1 y 2 entran en la Fase 0. Una tarea que necesite otra lo dice en su PR. |
| `app/main.py` | Lo tocan LIB-02, LIB-06 y ORQ-01. Dentro de una ola, el segundo en unirse rebasa sobre `master`. |
| `app/agentes/cobrador.py` | LIB-06 e IA-08 los hace `libreta-cobros` en la misma rama; toca `app/agentes/prompts/cobrador.md` (de agentes-ia) y lo dice en el PR (regla 9). |
| `app/textos.py` | Sólo panel-ux lo edita; quien necesite un texto nuevo lo pide en su PR. |
| `app/ia/llm.py`, `app/ia/stt.py` | Se llaman siempre por módulo (`from app.ia import llm`) para que los fixtures de `tests/fakes.py` los reemplacen. |

### Proveedor del LLM

IA-01 se escribe contra una API **compatible con OpenAI** (`/chat/completions`) con `httpx`, sin SDK
de proveedor: `LLM_BASE_URL`, `LLM_API_KEY` y `LLM_MODEL` en `.env`. Así se cambia entre opciones
gratuitas (Groq, Gemini, Ollama local, OpenRouter) sin tocar código. Si se elige un proveedor de
pago con SDK propio, el cambio queda dentro de `app/ia/llm.py`.

**Elegido: Gemini con llave de Google AI Studio** (plan gratuito), en
`https://generativelanguage.googleapis.com/v1beta/openai/`. Hay reportes de que la capa compatible
con OpenAI a veces ignora `response_format` `json_schema`: IA-01 debe probarlo con el modelo elegido
y, si falla, caer a modo JSON con el esquema en el prompt (la validación Pydantic con un reintento
ya está en Escucha). En el plan gratuito Google usa lo enviado para mejorar sus productos: las notas
reales de IA-05 se anonimizan (nombres y montos cambiados) antes de mandarlas al modelo.

---

## Detalle

### INF-02 · App de Meta y número de prueba
**Archivos:** `.env` (local), `README.md` (pasos). **Quién:** persona.
- [ ] App creada con WhatsApp; número de prueba activo.
- [ ] Los 4 celulares del equipo y el del escenario verificados como destinatarios (máximo 5).
- [ ] Webhook configurado a `https://<túnel>/webhook/whatsapp` y suscrito a `messages`.
- [ ] Un "Hola" desde un celular aparece como `mensaje_recibido` en `/api/eventos`.

### INF-03 · Túnel HTTPS
**Archivos:** `scripts/tunel.sh`, `README.md`.
- [ ] Una URL HTTPS que llega a `uvicorn` en la laptop (o el servicio en la nube).
- [ ] La misma URL sirve al panel de Deska con CORS (`PANEL_ORIGIN`).

### INF-04 · WhatsApp: enviar y descargar
**Archivos:** `app/canales/whatsapp.py`, `tests/test_whatsapp.py`.
- [ ] `enviar_texto`, `enviar_botones` (máx. 3, títulos ≤ 20) y `descargar_audio` implementados
  según la documentación oficial de la Cloud API.
- [ ] Pruebas con `httpx` simulado: verifican URL, cabeceras y cuerpo; sin llamadas reales.
- [ ] Si `WHATSAPP_API_VERSION` está vacía, error claro en español (no armar `graph.facebook.com//…`).

### INF-05 · Telegram
**Archivos:** `app/canales/telegram.py`, `scripts/telegram_polling.py`, pruebas.
- [ ] Produce los mismos `MensajeEntrante`; botones como inline keyboard con el mismo `id`.

### ORQ-01 · Orquestador
**Archivos:** `app/orquestador.py`, `tests/test_orquestador.py`.
- [ ] Sigue los pasos del docstring y registra el evento de cada paso con los `datos` del
  contrato.
- [ ] Prueba de punta a punta con un canal falso y un LLM falso: nota → borrador → Guardar →
  saldo; y pregunta → respuesta.

### INF-06 · Arranque de demo
**Archivos:** `scripts/demo.sh`, `scripts/chequeo.py`.
- [ ] Un comando levanta servidor, scheduler y túnel.
- [ ] `chequeo.py` verifica llaves, túnel, webhook, LLM y STT, y dice qué falla en español.

### IA-01 · Cliente de LLM
**Archivos:** `app/ia/llm.py`, `tests/test_llm.py`.
- [ ] `extraer_json` contra `/chat/completions` compatible con OpenAI, con `response_format`
  `json_schema` (si el modelo no lo soporta, modo JSON) y temperatura 0; la validación final
  siempre es Pydantic.
- [ ] `responder_con_herramientas` con `tools` / `tool_calls`, bucle y límite de vueltas.
- [ ] `LLM_BASE_URL`, `LLM_API_KEY` y `LLM_MODEL` desde `app/config.py`; un 429 (límite del plan
  gratuito) da una excepción clara. Pruebas con `httpx` simulado, sin red.

### IA-02 · Transcripción
**Archivos:** `app/ia/stt.py`, pruebas.
- [ ] Groq `whisper-large-v3-turbo`, `language="es"`, `prompt` con vocabulario del negocio.
- [ ] Respaldo local con `STT_LOCAL=1`. Errores de red → excepción clara, no texto vacío.

### IA-05 · Casos de prueba
**Archivos:** `tests/casos/extraccion/*.json`. **Quién:** ambos.
- [ ] 20 casos en total; al menos 10 salen de notas reales (con permiso) transcritas.
- [ ] Cubren: montos en palabras, correcciones, abonos, consultas, referencias sin nombre,
  totales dichos, fechas relativas.

### IA-03 · Recepcionista
**Archivos:** `app/agentes/recepcionista.py`, pruebas.
- [ ] `alta_o_buscar` crea el negocio con el teléfono y el nombre de perfil; sin preguntas.
- [ ] `clasificar` acierta las 5 intenciones en los ejemplos del prompt y en los 20 casos.

### IA-04 · Escucha
**Archivos:** `app/agentes/escucha.py`, `app/agentes/prompts/escucha.md`.
- [ ] `pytest -m llm`: montos, cantidades y fechas exactos en el 100 % de los casos.
- [ ] Respuesta inválida del LLM → un reintento → si falla, `intencion=otro` con la duda.

### IA-06 · Memoria
**Archivos:** `app/agentes/memoria.py`, `app/agentes/prompts/memoria.md`, casos de consulta.
- [ ] Toda cifra de la respuesta aparece en la salida de una herramienta.
- [ ] Nombre ambiguo → pregunta cuál, en una línea.

### IA-07 · Correcciones por voz
**Archivos:** `app/agentes/escucha.py`, casos nuevos.
- [ ] "No, eran tres" sobre el último borrador produce la extracción corregida completa.

### IA-08 · Mensaje del Cobrador
**Archivos:** `app/agentes/cobrador.py` (sólo `redactar_mensaje_cliente`), su prompt.
- [ ] Una o dos líneas, de usted, sin palabras de cobranza; plantilla de respaldo si falla.

### LIB-01 · Clientes
**Archivos:** `app/libreta/clientes.py`, pruebas.
- [ ] `buscar_o_crear(negocio_id, nombre, referencia)` con coincidencia aproximada
  ("don pepe" = "Don Pepe"); si hay varios parecidos devuelve la lista, no adivina.

### LIB-02 · Datos de la demo
**Archivos:** `scripts/sembrar_demo.py`, `app/main.py` (`/api/demo/reiniciar`).
- [ ] Negocio "Tienda de Doña Lupe" con catálogo (Coca-Cola 600 ml $18, pan $8, Sabritas $20…)
  y Don Pepe con $50 aprobados del sábado anterior.
- [ ] Reiniciar deja la base igual que recién sembrada.

### LIB-03 · Borrador → aprobado
**Archivos:** `app/libreta/movimientos.py`, pruebas.
- [ ] `crear_borrador` usa `contador.total_conceptos`; `aprobar` cambia estado, guarda precios
  en el catálogo y programa recordatorio si hay `fecha_pago`.

### LIB-04 · Catálogo
**Archivos:** `app/libreta/completar.py`, pruebas.
- [ ] Llena precios faltantes con el último precio del negocio y marca `precio_sugerido`.
- [ ] Producto sin historial queda `None` (el orquestador hace la única pregunta).

### LIB-05 · Consultas
**Archivos:** `app/libreta/consultas.py`, pruebas.
- [ ] Las 4 funciones con las formas de `docs/contratos.md`, incluida la ambigüedad.

### LIB-06 · Cobrador
**Archivos:** `app/agentes/cobrador.py`, `app/main.py` (`/api/demo/simular-fecha`), pruebas.
- [ ] Recordatorio pendiente con fecha ≤ hoy → aviso al dueño + mensaje para reenviar.
- [ ] Máximo un aviso al día por negocio; resumen semanal los lunes.

### LIB-07 · Abonos y correcciones
**Archivos:** `app/libreta/movimientos.py`, pruebas.
- [ ] Abono reduce el saldo; abono mayor al saldo se registra y el saldo queda a favor.
- [ ] Corregir anula el anterior y crea un borrador nuevo.

### PAN-01 · Panel conectado
**Archivos:** `panel/`.
- [ ] Tres columnas (eventos, nota entendida, libreta), reconstruidas sólo desde
  `/api/eventos`; aguanta recargas; sin `localStorage` ni cookies.

### PAN-02 · Modo demo
**Archivos:** `panel/demo-eventos.json`, `panel/`.
- [ ] El guion de Doña Lupe completo con eventos fijos, sin servidor.

### PAN-03 · Botones del presentador
**Archivos:** `panel/`.
- [ ] Simular viernes, Modo demo y Reiniciar llaman a la API del contrato.

### PAN-04 · Textos finales
**Archivos:** `app/textos.py`. **Quién:** ambos.
- [ ] Ajustados con lo que falló en la prueba con usuario del lunes.

### PAN-05 · Entrega
**Quién:** persona.
- [ ] 1 a 5 capturas y envío a revisión de Deska el lunes 14.
- [ ] Guion de 90 s ensayado y video de respaldo grabado.
