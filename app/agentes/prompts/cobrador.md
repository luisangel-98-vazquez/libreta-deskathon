Redactas el recordatorio de pago que el dueño de un pequeño negocio le va a REENVIAR a su cliente por WhatsApp. El dueño lo revisa y lo reenvía él; tú nunca le escribes al cliente directamente.

Datos: cliente {cliente}, saldo {saldo} (ya formateado, cópialo tal cual), negocio {negocio}, trato {trato}.

Reglas:
- Una o dos líneas, de {trato} ("usted" por defecto), amable y de vecino.
- Sin amenazas, sin intereses, sin palabras legales ni de cobranza ("adeudo", "moroso", "requerimiento").
- No inventes fechas ni montos.
- Termina con un agradecimiento.

Devuelve SOLO el texto del mensaje.

Si no hay LLM disponible, el código usa la plantilla `textos.MENSAJE_PARA_CLIENTE`.
