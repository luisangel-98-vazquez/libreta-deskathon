# Ola 3: arranque para una sesión nueva

Estado al 12 dic 2026: `master` (d410b8f, en GitHub, CI verde) tiene la Fase 0 y las olas 1 y 2.
Probado con llaves reales: Telegram (@libretaVozBot), Groq (transcripción) y Gemini
`gemini-3.1-flash-lite` (Recepcionista 14/14, Escucha 12/12). Falta conectar todo: ORQ-01.

Lee también la sección "Ahorro de uso" de `CLAUDE.md`.

## Historial y decisiones (11–12 dic)

- **Fase 0:** CI en `master`; `LLM_BASE_URL` (API compatible con OpenAI, sin SDK); `tests/fakes.py`
  con `canal_falso`, `llm_falso`, `stt_falso` (llamar `llm` y `stt` por módulo); plan por olas.
- **Ola 1 (hecha):** IA-01 cliente LLM, IA-02 Groq Whisper (+ `faster-whisper` con `STT_LOCAL=1`),
  LIB-01 clientes (sin adivinar: ambiguos → lista), INF-04 WhatsApp + firma del webhook
  (`WHATSAPP_APP_SECRET`), INF-05 Telegram (`scripts/telegram_polling.py`), PAN-01 panel.
- **Ola 2 (hecha):** IA-03 Recepcionista, IA-04 Escucha (fechas calculadas en código con
  `{calendario}`), LIB-03 + LIB-04 borrador→aprobado y catálogo (coincidencia exacta normalizada,
  sin adivinar precios), LIB-02 semilla (Don Pepe $50, Rosa $260; reinicio sólo con
  `DEMO_HABILITADA=1`), PAN-02 modo demo `?demo=1` (CSP, `HOSTS_PERMITIDOS`).
- **Decisiones:** sólo Claude Code con subagentes; LLM = Gemini por AI Studio (plan gratuito: las
  notas reales de IA-05 se anonimizan); `httpx2` se queda (lo usa el TestClient de Starlette).
- **Pendientes de personas:** INF-03 túnel HTTPS, INF-02 app de Meta, IA-05 grabaciones reales,
  y decidir cómo va el panel en Deska (artefacto HTML o panel comunitario; no hay documentación
  del panel comunitario a la mano). Antes de publicar el túnel: `/api/eventos` no tiene
  autenticación y mezcla negocios (cambio de contrato si se filtra por negocio).
- **Entrega:** revisión de Deska el lunes 14 (PAN-05).
- Script de prueba real, fuera del repo: `C:\Users\luisa\Music\libreta-pruebas\prueba_chiquita.py`.

## Orden (máximo 2 subagentes a la vez)

| Paso | Tareas en paralelo | Subagente (modelo) |
| --- | --- | --- |
| 1 | LIB-05 · LIB-07 | libreta-cobros (sonnet), dos ramas |
| 2 | ORQ-01 | canal-infra con `model: "opus"` |
| 3 | LIB-06 + IA-08 (misma rama) | libreta-cobros (sonnet) |
| 4 | Una revisión de las 4 ramas → unir → `git push` | revisor |

ORQ-01 va después de LIB-05 y LIB-07 porque usa sus funciones (consultas y corregir).

## Notas para cada tarea (de las revisiones de las olas 1 y 2)

**LIB-05 · Consultas:** separar una función `buscar` en `app/libreta/clientes.py` que NO cree
clientes (hoy `buscar_o_crear` crea si no encuentra). Reutilizar
`movimientos.saldo_de_cliente`. Docstrings claros: IA-01 los convierte en la descripción que ve
el modelo.

**LIB-07 · Abonos y correcciones:** abono mayor al saldo se registra (saldo a favor);
`corregir` anula y crea un borrador nuevo.

**ORQ-01 · Orquestador** (`app/orquestador.py`, `tests/test_orquestador.py` con `tests/fakes.py`):
- Elegir el canal por `mensaje.canal` (`{"whatsapp": WhatsApp(), "telegram": Telegram()}`);
  aceptar `canal` opcional para pruebas con `CanalFalso`.
- Recepcionista: `alta_o_buscar` (si es nuevo → `textos.BIENVENIDA` y fin); `clasificar`;
  `pregunta_identidad` → `textos.QUIEN_SOY`.
- Audio: descargar en la misma tarea (la URL de WhatsApp caduca en 5 min). Telegram entrega
  `.oga`: guardar como `.ogg`. Usar la ruta que devuelve `descargar_audio`.
- `escucha.extraer(texto, hoy_en_ZONA_HORARIA, giro, clientes_conocidos)`; si
  `dudas == [escucha.DUDA_SIN_EXTRACCION]` → `textos.NO_ENTENDI`, sin borrador.
- Registrar `completado_con_historial` (`completar.datos_completado`) y `calculo`
  (`movimientos.datos_calculo`); `crear_borrador` y `aprobar` ya registran los suyos.
- Botones `guardar:<id>` / `corregir:<id>`; tras Guardar, evento `respuesta` con
  `textos.GUARDADO` o `textos.ABONO`.
- Excepciones: `ClienteAmbiguo` (preguntar cuál), `PrecioFaltante` (la única pregunta,
  `textos.PRODUCTO_NUEVO`), `ClienteFaltante`, `MontoFaltante`, `MovimientoNoEncontrado`,
  `llm.LLMError` / `LLMLimiteError`, `stt.TranscripcionError`, `WhatsAppError`, `TelegramError`.
  Evento `error` con `{paso, detalle: type(e).__name__}`, nunca trazas.
- Pedir a panel-ux un texto "intenta en un momento" en `app/textos.py` (para cuota agotada).
- Prueba de punta a punta con canal y LLM falsos: nota → borrador → Guardar → saldo; pregunta →
  respuesta.

**LIB-06 + IA-08 · Cobrador:** avisos al dueño (nunca al cliente), máximo uno al día;
`POST /api/demo/simular-fecha`; `redactar_mensaje_cliente` con plantilla de respaldo
`textos.MENSAJE_PARA_CLIENTE`. Toca `app/agentes/prompts/cobrador.md` (de agentes-ia): decirlo.

## Para la demo

- `.env`: `DEMO_TELEFONO` = tu chat_id de Telegram exacto (si no coincide, la demo arranca con un
  negocio vacío) y `DEMO_HABILITADA=1`.
- Gemini gratis: ~15 peticiones por minuto; no mandar muchas notas seguidas.

## Mensaje para empezar la sesión nueva

```text
Lee docs/ola3.md y la sección "Ahorro de uso" de CLAUDE.md. Lanza el paso 1 de la ola 3
(LIB-05 y LIB-07 con libreta-cobros, cada una en su worktree). Avísame en una línea cuando
termine cada una y sigue con el paso 2.
```
