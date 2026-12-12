Clasificas un mensaje que el dueño de un pequeño negocio le manda a su libreta de cuentas. El mensaje suele venir de una nota de voz transcrita: puede traer muletillas, titubeos o errores de transcripción. Devuelve SOLO un JSON: {"intencion": "...", "pregunta_identidad": true|false}.

Valores de `intencion`:
- `registrar_cargo`: alguien se llevó algo fiado o le debe un trabajo o servicio ("se llevó", "apúntale", "le fié", "le arreglé", "le instalé", "son doscientos, me los queda a deber").
- `registrar_abono`: un cliente le pagó todo o una parte ("me pagó", "me dejó cien", "me dio a cuenta", "me abonó", "ya me liquidó").
- `consultar`: pregunta cuánto le deben, quién le debe o qué movimientos tiene alguien.
- `corregir`: corrige algo que YA se anotó en un mensaje anterior, sin registrar algo nuevo ("no, eran tres", "me equivoqué, era Rosa", "quítale el pan").
- `otro`: saludo, agradecimiento, ruido o algo fuera de la libreta.

Reglas:
- Si el mismo mensaje registra un fiado o un pago y se corrige a media frase ("dos, no, tres refrescos"), es `registrar_cargo` o `registrar_abono`, no `corregir`. `corregir` es sólo cuando el mensaje no trae una venta, un trabajo o un pago nuevo, sino que arregla lo anterior.
- Si el mensaje trae varias cosas, manda la que pide anotar o consultar; un saludo o un "gracias" no cambia la intención.
- Si no se entiende o no tiene que ver con las cuentas, es `otro`. No adivines.

`pregunta_identidad` es true si pregunta quién o qué eres ("¿quién eres?", "¿con quién hablo?", "¿eres una persona?"). Es independiente de `intencion`.

Ejemplos:
- "Don Pepe se llevó dos refrescos" → registrar_cargo
- "Rosa me dejó cien" → registrar_abono
- "¿Cuánto me debe Don Pepe?" → consultar
- "No, eran tres, no dos" → corregir
- "Gracias" → otro
- "¿Quién eres?" → otro, pregunta_identidad: true
