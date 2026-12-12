# Panel del operador (Deska)

Panel HTML de la demo: `index.html`, `estilos.css` y `panel.js`. Sin frameworks, sin build y sin
recursos externos. Todo lo que pinta lo reconstruye desde los eventos de
`GET /api/eventos?desde=<id>` (formas en `docs/contratos.md`, sección 5).

## Cómo abrirlo

Hay que servir la carpeta por HTTP, porque el navegador no deja leer el JSON de la demo desde
`file://`. Desde la raíz del repo:

```bash
python -m http.server 8765 --directory panel
```

### Modo demo (sin servidor de la libreta)

<http://localhost:8765/?demo=1>

Reproduce el guion de Doña Lupe de `demo-eventos.json`, por pasos:

| Paso | Qué pasa | Qué se ve |
| --- | --- | --- |
| a) Don Pepe fía | Audio: "Don Pepe se llevó dos Coca de 600 y un pan de ocho, me paga el viernes" | Transcripción, cliente en azul, Coca-Cola a $18 marcada "de siempre" (ámbar punteado), pan a $8 dicho, paga el viernes 18, total $44 y el borrador en "Por guardar". |
| b) Lo guarda | Toca Guardar | "Guardado. Don Pepe me debe $94" ($50 de antes + $44), "Te aviso el viernes 18 de diciembre", la respuesta "Listo. Don Pepe te debe $94 en total." y Don Pepe en "Quién me debe". |
| c) Pregunta un saldo | Escribe "¿Cuánto me debe Don Pepe?" | "Busqué en la libreta: cuánto debe el cliente" y la respuesta "Don Pepe te debe $94: $44 de hoy y $50 del sábado pasado." |
| d) Rosa abona $100 | Audio: "Rosa me dejó cien pesos de abono" y Guardar | Pago de $100, borrador, guardado: Rosa queda con $160 (debía $260). |
| e) Llega el viernes | "Simular viernes" | El aviso para Doña Lupe con el mensaje listo para reenviar a Don Pepe, de usted y sin palabras de cobranza. |

Cómo avanzar (pensado para el presentador):

- **Siguiente**, barra espaciadora, `→` o `PageDown` (los presentadores inalámbricos): reproduce
  el paso siguiente evento por evento. Si lo pulsas a media reproducción, termina el paso de golpe.
- **Anterior**, `←` o `PageUp`: regresa al final del paso anterior (reconstruye la pantalla desde
  cero con los eventos, igual que una recarga del modo real).
- Clic en una pastilla (a–e): salta a ese paso y lo reproduce.
- **Automático** o `A`: avanza solo (1.3 s entre eventos, 3.5 s entre pasos). Otra vez para
  pausar: termina el paso en curso y se detiene. `?demo=1&auto=1` arranca en automático.
- **Desde el inicio** o `Inicio`: deja la pantalla vacía, lista para empezar.

La barra muestra el paso en pantalla (relleno), los ya vistos (verde) y el siguiente (punteado),
con una línea de guion para quien presenta. Recargar vuelve al inicio: la demo no guarda nada en
el navegador.

`?ejemplo=1` (el modo de PAN-01) sigue funcionando: es lo mismo que `?demo=1&auto=1`.

Los eventos del guion cumplen exactamente `EventoPublico` y la extracción cumple `Extraccion`;
los montos vienen en centavos y formateados como `contador.formato_pesos`, y las cuentas cuadran
($18 × 2 + $8 = $44; $50 + $44 = $94; $260 − $100 = $160). Si cambias el guion, valídalo contra
`app/contratos.py` antes de subirlo. Para que la demo real (LIB-02) coincida, la semilla debe
traer a Don Pepe con $50 del sábado 12 y a Rosa con $260.

### Modo real (servidor local)

```bash
# en otra terminal, desde la raíz del repo
PANEL_ORIGIN=http://localhost:8765 uvicorn app.main:app   # en PowerShell: $env:PANEL_ORIGIN="http://localhost:8765"
```

<http://localhost:8765/?api=http://localhost:8000>

- Pregunta cada 1.5 s por los eventos nuevos (`desde=<último id>`); si llegan 200, sigue de
  inmediato hasta ponerse al día. Si el servidor no contesta, reintenta cada vez más espaciado
  (hasta 8 s) y lo dice en la esquina.
- Sin `?api=` usa la misma origin (para cuando el servidor sirva el panel).
- `?api=` sólo acepta una lista fija: la misma origin, `localhost` / `127.0.0.1` (http o https)
  y los hosts https de `HOSTS_PERMITIDOS` en `panel.js` (vacía por defecto; ahí va el host del
  túnel). Cualquier otro host se rechaza antes de pedir nada. El servidor debe declarar la origin
  del panel en `PANEL_ORIGIN` (CORS).
- `index.html` trae un `Content-Security-Policy`: sólo scripts y estilos propios (sin inline) y
  `connect-src` limitado a la misma origin y localhost. **Si agregas un host a
  `HOSTS_PERMITIDOS`, agrégalo también a `connect-src`** (`https://<host>`), o el navegador lo
  bloqueará.
- Al recargar vuelve a pedir desde 0 y queda igual: no usa `localStorage`, `sessionStorage` ni
  cookies, y nunca recibe llaves.

## Qué pinta

| Columna | Qué muestra | Eventos que usa |
| --- | --- | --- |
| Lo que va pasando | Línea de tiempo con hora local, lo más nuevo arriba. Los `error` van en rojo tenue. | todos |
| La nota | La última nota: "Lo que escuché", "Lo que entendí" (cliente, cantidades, precios dichos y los "de siempre" aparte, fecha de pago, dudas), "Busqué en la libreta", "La cuenta" (total y, si lo dicho no cuadra, cuánto de más o de menos), "Lo que anoté" (borrador o guardado y cuándo aviso), "Lo que contesté", "Te dejé un aviso" (con el mensaje para reenviar) y "Algo no me salió" (errores de esa nota). Se desplaza sola a lo más nuevo. | `mensaje_recibido`, `transcripcion`, `intencion`, `extraccion`, `completado_con_historial`, `calculo`, `borrador`, `aprobacion`, `consulta`, `respuesta`, `recordatorio_programado`, `recordatorio_enviado`, `error` |
| Mi libreta | Quién me debe (último saldo de cada cliente, de mayor a menor), Por guardar (borradores sin aprobar) y Avisos (programados y mensajes listos para reenviar). | `borrador`, `aprobacion`, `recordatorio_programado`, `recordatorio_enviado` |

Colores fijos: azul = cliente, verde = dinero, ámbar punteado = precio de siempre (sugerido).

El panel no hace cuentas de dinero: copia los montos formateados que manda el servidor y, para
ordenar saldos o saber si lo dicho fue de más o de menos, sólo compara centavos (`<` / `>`). Los
montos que el contrato manda sólo en centavos (el precio dicho de cada concepto y la diferencia)
se convierten a texto partiendo la cadena, igual que `contador.formato_pesos`.

## Pendiente

- PAN-03: botones del presentador que llaman a la API (Simular viernes, Reiniciar). Tras
  `POST /api/demo/reiniciar` los ids vuelven a empezar; hasta PAN-03, recarga el panel después
  de reiniciar.
