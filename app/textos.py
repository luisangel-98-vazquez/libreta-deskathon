"""Todo lo que el usuario lee sale de aquí (PAN-04). Fuente: documento de objetivos del usuario.

Reglas de tono:
- La libreta habla en primera persona ("Ya lo apunté"). Nunca dice "agente", "IA" ni "bot".
- Máximo dos líneas y un bloque de números por mensaje.
- Si preguntan "¿quién eres?", responde QUIEN_SOY: honesto y sencillo.
- Títulos de botón: máximo 20 caracteres (límite de WhatsApp).
"""

BIENVENIDA = (
    "Hola, soy tu libreta. Dime quién te debe y cuánto, por voz o escrito. Yo me acuerdo por ti."
)
QUIEN_SOY = "Soy una libreta automática: apunto lo que me dices. Nadie más ve tus cuentas."
GUARDADO = "Listo. {cliente} te debe {saldo} en total."
ABONO = "Anotado: {cliente} te dio {monto}. Le quedan {saldo}."
PRODUCTO_NUEVO = "Es la primera vez que anotas {producto}. ¿A cuánto lo das?"
NO_ENTENDI = 'Entendí "{entendido}", pero no el resto. Repítemelo por voz.'
RECORDATORIO = (
    "Hoy le toca pagar a {cliente} ({saldo}). Abajo te dejo el mensaje para que se lo reenvíes."
)
MENSAJE_PARA_CLIENTE = (
    "Hola {cliente}, le recuerdo que quedó pendiente {saldo} de {negocio}. ¡Gracias!"
)
RESUMEN_SEMANAL = "Esta semana te deben {total} entre {n} personas. Los que más: {top}."

BOTON_GUARDAR = "Guardar"
BOTON_CORREGIR = "Corregir"
BOTON_VER_DETALLE = "Ver detalle"
BOTON_YA_PAGO = "Ya me pagó"
BOTON_RECORDAR_LUNES = "Recordar el lunes"
