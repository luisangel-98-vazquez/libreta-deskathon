# Panel del operador (Deska)

Panel HTML de la demo: `index.html`, `estilos.css` y `panel.js`. Sin frameworks, sin build y sin
recursos externos. Todo lo que pinta lo reconstruye desde los eventos de
`GET /api/eventos?desde=<id>` (formas en `docs/contratos.md`, sección 5).

## Cómo abrirlo

Hay que servir la carpeta por HTTP, porque el navegador no deja leer el JSON del ejemplo desde
`file://`. Desde la raíz del repo:

```bash
python -m http.server 8765 --directory panel
```

### Modo ejemplo (sin servidor de la libreta)

<http://localhost:8765/?ejemplo=1>

Lee `ejemplo-eventos.json` (Don Pepe y la tienda de Doña Lupe: audio, transcripción, intención,
extracción con Coca-Cola sin precio y pan a $8, precio de siempre de la Coca a $18, cuenta de
$44, borrador, guardado con saldo de $94 y aviso programado) y muestra un evento cada 1.5 s. Al
terminar aparece **Ver de nuevo**.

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
- `?api=` sólo acepta `https://…` o `http://localhost` / `127.0.0.1`. El servidor debe declarar
  la origin del panel en `PANEL_ORIGIN` (CORS).
- Al recargar vuelve a pedir desde 0 y queda igual: no usa `localStorage`, `sessionStorage` ni
  cookies, y nunca recibe llaves.

## Qué pinta

| Columna | Qué muestra | Eventos que usa |
| --- | --- | --- |
| Lo que va pasando | Línea de tiempo con hora local, lo más nuevo arriba. Los `error` van en rojo tenue. | todos |
| La nota | La última nota: "Lo que escuché", "Lo que entendí" (cliente, cantidades, precios dichos y los "de siempre" aparte, fecha de pago, dudas), "La cuenta" (total y diferencia) y "Lo que anoté" (borrador o guardado). | `mensaje_recibido`, `transcripcion`, `intencion`, `extraccion`, `completado_con_historial`, `calculo`, `borrador`, `aprobacion`, `consulta`, `respuesta` |
| Mi libreta | Quién me debe (último saldo de cada cliente), Por guardar (borradores sin aprobar) y Avisos (programados y mensajes listos para reenviar). | `borrador`, `aprobacion`, `recordatorio_programado`, `recordatorio_enviado` |

Colores fijos: azul = cliente, verde = dinero, ámbar punteado = precio de siempre (sugerido).

El panel no hace cuentas de dinero: copia los montos formateados que manda el servidor. El único
monto que el contrato manda sólo en centavos (el precio dicho de cada concepto) se convierte a
texto partiendo la cadena, igual que `contador.formato_pesos`.

## Pendiente

- PAN-02: guion completo de Doña Lupe en `demo-eventos.json`.
- PAN-03: botones del presentador (Simular viernes, Reiniciar). Tras `POST /api/demo/reiniciar`
  los ids vuelven a empezar; hasta PAN-03, recarga el panel después de reiniciar.
