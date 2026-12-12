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
RESUMEN_SEMANAL_UNO = "Esta semana te deben {total} entre 1 persona. Los que más: {top}."
NEGOCIO_SIN_NOMBRE = "mi negocio"  # el cliente lo lee en el mensaje que el dueño reenvía

# --- Pedidos por ORQ-01 (orquestador); panel-ux los revisa en PAN-04 -------------------------
# Borrador que espera Guardar o Corregir. {fecha} y {diferencia} son las frases de abajo o "".
BORRADOR_CARGO = "Anoto a {cliente}: {detalle}. Total {total}.{diferencia}{fecha}"
BORRADOR_CARGO_MONTO = "Anoto que {cliente} te queda a deber {total}.{fecha}"
BORRADOR_ABONO = "Anoto que {cliente} te dio {monto}."
BORRADOR_FECHA = " Paga el {fecha}."
BORRADOR_DIFERENCIA = " Me dijiste {dicho}; la suma me da {total}."
DE_SIEMPRE = "de siempre"  # marca el precio que salió de tu libreta y no de la nota
CLIENTE_AMBIGUO = "¿Cuál de ellos? {nombres}"
CLIENTE_FALTANTE = "¿De quién es esta cuenta?"
MONTO_FALTANTE = "¿De cuánto fue?"
PEDIR_CORRECCION = "Dime qué cambio y lo vuelvo a anotar."
NOTA_NO_VIGENTE = "Esa nota ya no está pendiente. Si hace falta, mándamela otra vez."
NO_TE_ESCUCHE = "No alcancé a escuchar tu nota. ¿Me la mandas otra vez?"
INTENTA_EN_UN_MOMENTO = "Ahorita no pude con tu nota. Intenta en un momento, por favor."
NOTA_INCOMPLETA = "Todavía no me alcanza para anotarla. ¿Me mandas la nota completa otra vez?"
NADA_QUE_CORREGIR = "No tengo ninguna nota por guardar que corregir. Mándame la nota otra vez."
YA_GUARDADA = "Esa nota ya está guardada, así que no la puedo cambiar. Mándame la nota correcta."

BOTON_GUARDAR = "Guardar"
BOTON_CORREGIR = "Corregir"
BOTON_VER_DETALLE = "Ver detalle"
BOTON_YA_PAGO = "Ya me pagó"
BOTON_RECORDAR_LUNES = "Recordar el lunes"
