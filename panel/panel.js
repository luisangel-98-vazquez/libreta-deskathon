/* Panel del operador de Libreta por voz.
 *
 * Todo el estado se reconstruye sólo desde los eventos de GET /api/eventos (docs/contratos.md,
 * sección 5). Nada se guarda en el navegador: sin localStorage, sessionStorage ni cookies, así
 * que una recarga vuelve a pedir desde el evento 0 y queda igual.
 *
 * Modos:
 *   ?demo=1               guion fijo de Doña Lupe (demo-eventos.json), sin servidor. Avanza con
 *                         Siguiente, la barra espaciadora o →; &auto=1 lo reproduce solo.
 *   ?ejemplo=1            alias de ?demo=1&auto=1 (el modo ejemplo de PAN-01).
 *   (sin parámetros)      pregunta a la misma origin cada 1.5 s.
 *   ?api=<host>           pregunta a otro host, sólo si está en la lista fija (ver baseDelApi).
 *
 * El panel no hace cuentas de dinero: copia los montos ya formateados y sólo compara centavos.
 * Los únicos montos que el contrato manda sólo en centavos (precios dichos en voz, diferencia de
 * la cuenta) se convierten a texto partiendo la cadena, sin dividir ni redondear.
 */
"use strict";

(() => {
  /**
   * Hosts https (sólo el nombre, p. ej. "libreta.ejemplo.dev") con los que el panel puede hablar
   * además de la misma origin y localhost. Aquí va el host del túnel. Quien agregue uno debe
   * agregarlo también a connect-src en el Content-Security-Policy de index.html.
   */
  const HOSTS_PERMITIDOS = Object.freeze([]);
  const HOSTS_LOCALES = Object.freeze(["localhost", "127.0.0.1"]);

  const PARAMS = new URLSearchParams(window.location.search);
  const MODO_DEMO = PARAMS.get("demo") === "1" || PARAMS.get("ejemplo") === "1";
  const DEMO_AUTOMATICA = PARAMS.get("ejemplo") === "1" || PARAMS.get("auto") === "1";
  const ARCHIVO_DEMO = "demo-eventos.json";
  const PAUSA_EVENTO_MS = 650; // entre eventos de un paso, al avanzar a mano
  const PAUSA_EVENTO_AUTO_MS = 1300; // entre eventos, en reproducción automática
  const PAUSA_ENTRE_PASOS_MS = 3500; // entre pasos, en reproducción automática
  const PAUSA_CONSULTA_MS = 1500;
  const PAUSA_MAXIMA_MS = 8000;
  const LIMITE_LOTE = 200; // el servidor devuelve como mucho 200 por llamada
  const MAX_EVENTOS_VISIBLES = 150;

  const $eventos = document.getElementById("eventos");
  const $nota = document.getElementById("nota");
  const $libreta = document.getElementById("libreta");
  const $estado = document.getElementById("estado");
  const $estadoTexto = document.getElementById("estado-texto");

  // ------------------------------------------------------------------------------------------
  // Utilidades
  // ------------------------------------------------------------------------------------------

  /** Crea un nodo con clase e hijos (texto o nodos). Nunca usa innerHTML con datos. */
  function el(tag, clase, ...hijos) {
    const nodo = document.createElement(tag);
    if (clase) nodo.className = clase;
    for (const hijo of hijos) {
      if (hijo === null || hijo === undefined || hijo === false) continue;
      nodo.append(hijo instanceof Node ? hijo : String(hijo));
    }
    return nodo;
  }

  function texto(valor, porDefecto = "") {
    return typeof valor === "string" && valor.trim() ? valor.trim() : porDefecto;
  }

  /** Centavos (int) → "$1,240" o "$44.50", igual que contador.formato_pesos, sólo con cadenas. */
  function pesosDesdeCentavos(centavos) {
    if (!Number.isInteger(centavos)) return null;
    let cifras = String(centavos);
    const signo = cifras.startsWith("-") ? "-" : "";
    if (signo) cifras = cifras.slice(1);
    cifras = cifras.padStart(3, "0");
    const pesos = cifras.slice(0, -2).replace(/^0+(?=\d)/, "");
    const resto = cifras.slice(-2);
    const conComas = pesos.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
    return `${signo}$${conComas}${resto === "00" ? "" : "." + resto}`;
  }

  /** creado_en viene en UTC; si llega sin zona (SQLite la pierde) se le pone Z. */
  function fechaDeEvento(valor) {
    if (typeof valor !== "string") return null;
    const conZona = /(?:[zZ]|[+-]\d\d:?\d\d)$/.test(valor) ? valor : `${valor}Z`;
    const fecha = new Date(conZona);
    return Number.isNaN(fecha.getTime()) ? null : fecha;
  }

  function horaLocal(valor) {
    const fecha = fechaDeEvento(valor);
    if (!fecha) return "";
    return fecha.toLocaleTimeString("es-MX", {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  }

  /** "2026-12-18" → "viernes 18 de diciembre" (o "vie 18 dic" en corto). */
  function fechaDePago(iso, corta = false) {
    const partes = /^(\d{4})-(\d{2})-(\d{2})/.exec(typeof iso === "string" ? iso : "");
    if (!partes) return texto(iso);
    const fecha = new Date(Date.UTC(+partes[1], +partes[2] - 1, +partes[3], 12));
    const opciones = corta
      ? { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" }
      : { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" };
    return fecha.toLocaleDateString("es-MX", opciones).replace(/\./g, "").replace(",", "");
  }

  function normalizar(descripcion) {
    return texto(descripcion).toLocaleLowerCase("es-MX");
  }

  const INTENCIONES = {
    registrar_cargo: "Es un fiado",
    registrar_abono: "Es un pago",
    consultar: "Es una pregunta",
    corregir: "Es una corrección",
    otro: "No es para la libreta",
  };

  const TIPO_MOVIMIENTO = { cargo: "fiado", abono: "pago" };

  const HERRAMIENTAS = {
    saldo_cliente: "cuánto debe el cliente",
    deudores: "quién me debe",
    movimientos_cliente: "lo que se ha llevado el cliente",
    total_por_cobrar: "cuánto me deben en total",
  };

  function herramientasLegibles(lista) {
    const nombres = Array.isArray(lista) ? lista : [];
    return nombres.map((h) => HERRAMIENTAS[h] || texto(h)).filter(Boolean).join(", ");
  }

  /** Compara centavos sin restarlos (el panel no hace aritmética de dinero). */
  function compararCentavos(a, b) {
    if (a > b) return 1;
    if (a < b) return -1;
    return 0;
  }

  /**
   * diferencia_centavos = lo dicho − lo que suma la nota (contador.diferencia). Devuelve
   * "dijiste $1 de más" o "dijiste $1 de menos", o "" si no hay diferencia. El signo se lee
   * comparando y se quita de la cadena; no se calcula nada.
   */
  function textoDiferencia(centavos) {
    if (!Number.isInteger(centavos)) return "";
    const lado = compararCentavos(centavos, 0);
    if (lado === 0) return "";
    const monto = (pesosDesdeCentavos(centavos) || "").replace(/^-/, "");
    return `dijiste ${monto} de ${lado > 0 ? "más" : "menos"}`;
  }

  // ------------------------------------------------------------------------------------------
  // Estado: se deriva sólo de los eventos
  // ------------------------------------------------------------------------------------------

  function estadoVacio() {
    return {
      vistos: new Set(),
      ultimoId: 0,
      nota: null, // la última nota que entendí
      clientes: new Map(), // clave negocio|cliente → {cliente, saldo, saldo_centavos, eventoId}
      borradores: new Map(), // movimiento_id → datos del borrador sin aprobar
      recordatorios: new Map(), // clave → {cliente, fecha, estado, saldo, mensaje}
    };
  }

  let estado = estadoVacio();

  function notaNueva(evento) {
    return { inicio: evento.creado_en, sugeridos: [], errores: [] };
  }

  function asegurarNota(evento) {
    if (!estado.nota) estado.nota = notaNueva(evento);
    return estado.nota;
  }

  function claveCliente(evento, cliente) {
    return `${evento.negocio_id ?? ""}|${texto(cliente, "Sin nombre")}`;
  }

  /** Aplica un evento al estado. Devuelve false si ya lo había visto o no sirve. */
  function aplicar(evento) {
    if (!evento || !Number.isInteger(evento.id) || estado.vistos.has(evento.id)) return false;
    estado.vistos.add(evento.id);
    if (evento.id > estado.ultimoId) estado.ultimoId = evento.id;

    const datos = evento.datos && typeof evento.datos === "object" ? evento.datos : {};
    let nota = estado.nota;

    switch (evento.tipo) {
      case "mensaje_recibido":
        // Un botón (Guardar, Corregir…) sigue con la nota actual; texto o audio abre una nueva.
        if (datos.tipo === "boton") break;
        estado.nota = notaNueva(evento);
        estado.nota.mensaje = datos;
        break;
      case "transcripcion":
        if (!nota || nota.transcripcion || nota.extraccion) estado.nota = notaNueva(evento);
        estado.nota.transcripcion = datos;
        break;
      case "intencion":
        asegurarNota(evento).intencion = datos.intencion;
        break;
      case "extraccion":
        if (!nota || nota.extraccion) estado.nota = notaNueva(evento);
        estado.nota.extraccion =
          datos.extraccion && typeof datos.extraccion === "object" ? datos.extraccion : {};
        break;
      case "completado_con_historial":
        asegurarNota(evento).sugeridos = Array.isArray(datos.sugeridos) ? datos.sugeridos : [];
        break;
      case "calculo":
        asegurarNota(evento).calculo = datos;
        break;
      case "borrador":
        estado.borradores.set(datos.movimiento_id, datos);
        asegurarNota(evento).borrador = datos;
        break;
      case "aprobacion": {
        estado.borradores.delete(datos.movimiento_id);
        estado.clientes.set(claveCliente(evento, datos.cliente), {
          cliente: texto(datos.cliente, "Sin nombre"),
          saldo: texto(datos.saldo, "—"),
          saldo_centavos: Number.isInteger(datos.saldo_centavos) ? datos.saldo_centavos : 0,
          eventoId: evento.id,
        });
        if (nota && nota.borrador && nota.borrador.movimiento_id === datos.movimiento_id) {
          nota.aprobacion = datos;
        }
        break;
      }
      case "consulta":
        asegurarNota(evento).consulta = datos;
        break;
      case "respuesta":
        asegurarNota(evento).respuesta = texto(datos.texto);
        break;
      case "recordatorio_programado":
        estado.recordatorios.set(claveCliente(evento, datos.cliente) + "|" + texto(datos.fecha), {
          cliente: texto(datos.cliente, "Sin nombre"),
          fecha: texto(datos.fecha),
          estado: "pendiente",
        });
        // Si es de la nota que acabo de guardar, también lo digo en la nota.
        if (nota && nota.aprobacion && texto(nota.aprobacion.cliente) === texto(datos.cliente)) {
          nota.recordatorio = datos;
        }
        break;
      case "recordatorio_enviado": {
        // El aviso llega solo (no es parte de una conversación): es una nota nueva.
        estado.nota = notaNueva(evento);
        estado.nota.aviso = datos;
        const prefijo = claveCliente(evento, datos.cliente) + "|";
        let marcado = false;
        for (const [clave, recordatorio] of estado.recordatorios) {
          if (clave.startsWith(prefijo) && recordatorio.estado === "pendiente") {
            Object.assign(recordatorio, {
              estado: "enviado",
              saldo: texto(datos.saldo),
              mensaje: texto(datos.mensaje_para_cliente),
            });
            marcado = true;
            break;
          }
        }
        if (!marcado) {
          estado.recordatorios.set(`${prefijo}enviado|${evento.id}`, {
            cliente: texto(datos.cliente, "Sin nombre"),
            fecha: "",
            estado: "enviado",
            saldo: texto(datos.saldo),
            mensaje: texto(datos.mensaje_para_cliente),
          });
        }
        break;
      }
      case "error":
        asegurarNota(evento).errores.push(datos);
        break;
      default:
        break;
    }
    return true;
  }

  // ------------------------------------------------------------------------------------------
  // Columna 1: lo que va pasando
  // ------------------------------------------------------------------------------------------

  function describirEvento(evento) {
    const d = evento.datos && typeof evento.datos === "object" ? evento.datos : {};
    switch (evento.tipo) {
      case "mensaje_recibido": {
        const canal = d.canal === "telegram" ? "por Telegram" : "por WhatsApp";
        if (d.tipo === "audio") return ["Me llegó un audio", canal];
        if (d.tipo === "boton") {
          return [texto(d.texto) ? `Tocaste “${texto(d.texto)}”` : "Tocaste un botón", canal];
        }
        return ["Me llegó un mensaje", texto(d.texto, canal)];
      }
      case "transcripcion":
        return ["Lo que escuché", `“${texto(d.texto, "…")}”`];
      case "intencion":
        return ["Entendí qué es", INTENCIONES[d.intencion] || "No me quedó claro"];
      case "extraccion": {
        const x = d.extraccion || {};
        const cliente = texto(x.cliente && (x.cliente.nombre || x.cliente.referencia), "sin nombre");
        const n = Array.isArray(x.conceptos) ? x.conceptos.length : 0;
        const monto = pesosDesdeCentavos(x.monto_mencionado_centavos);
        if (!n && monto) return ["Lo que entendí", `${cliente} · ${monto}`];
        return ["Lo que entendí", `${cliente} · ${n} ${n === 1 ? "cosa" : "cosas"}`];
      }
      case "completado_con_historial": {
        const s = Array.isArray(d.sugeridos) ? d.sugeridos : [];
        if (!s.length) return ["Busqué precios de siempre", "No hizo falta"];
        return [
          "Busqué precios de siempre",
          s.map((x) => `${texto(x.descripcion)} a ${texto(x.precio, "?")}`).join(" · "),
        ];
      }
      case "calculo": {
        const diferencia = textoDiferencia(d.diferencia_centavos);
        return ["Hice la cuenta", `Total ${texto(d.total, "—")}${diferencia ? ` · ${diferencia}` : ""}`];
      }
      case "borrador": {
        const partes = [texto(d.cliente, "Sin nombre"), texto(d.total)];
        if (d.fecha_pago) partes.push(`paga el ${fechaDePago(d.fecha_pago, true)}`);
        return ["Lo que anoté (sin guardar)", partes.filter(Boolean).join(" · ")];
      }
      case "aprobacion":
        return ["Guardado en la libreta", `${texto(d.cliente, "Sin nombre")} me debe ${texto(d.saldo, "—")}`];
      case "consulta":
        return ["Busqué en la libreta", herramientasLegibles(d.herramientas) || texto(d.pregunta)];
      case "respuesta":
        return ["Te contesté", texto(d.texto)];
      case "recordatorio_programado":
        return ["Te aviso ese día", `${texto(d.cliente, "Sin nombre")} · ${fechaDePago(d.fecha, true)}`];
      case "recordatorio_enviado":
        return ["Te dejé un aviso listo", `${texto(d.cliente, "Sin nombre")} debe ${texto(d.saldo, "—")}`];
      case "error":
        return ["Algo no me salió", [texto(d.paso), texto(d.detalle)].filter(Boolean).join(": ")];
      default:
        return [texto(evento.tipo, "Evento"), ""];
    }
  }

  function agregarALineaDeTiempo(evento, animar) {
    const [titulo, detalle] = describirEvento(evento);
    const clases = ["evento"];
    if (evento.tipo === "error") clases.push("evento-error");
    if (animar) clases.push("evento-nuevo");
    const item = el(
      "li",
      clases.join(" "),
      el("time", "evento-hora", horaLocal(evento.creado_en)),
      el("span", "evento-titulo", titulo),
      detalle ? el("span", "evento-detalle", detalle) : null
    );
    $eventos.prepend(item); // lo más nuevo arriba, que se vea desde el fondo de la sala
    while ($eventos.children.length > MAX_EVENTOS_VISIBLES) $eventos.lastElementChild.remove();
  }

  // ------------------------------------------------------------------------------------------
  // Columna 2: lo que entendí
  // ------------------------------------------------------------------------------------------

  function bloque(titulo, ...contenido) {
    return el("div", "bloque", el("h3", "bloque-titulo", titulo), ...contenido);
  }

  function celdaPrecio(concepto, sugeridos) {
    const cantidad = Number.isInteger(concepto.cantidad) ? concepto.cantidad : 1;
    const cadaUno = cantidad > 1 ? " c/u" : "";
    const sugerido = sugeridos.get(normalizar(concepto.descripcion));

    if (concepto.precio_unitario_centavos != null && !concepto.precio_sugerido) {
      const precio = pesosDesdeCentavos(concepto.precio_unitario_centavos);
      if (precio) return [el("span", "dinero", precio), cadaUno];
    }
    const precioSugerido =
      (sugerido && texto(sugerido.precio)) ||
      (concepto.precio_sugerido ? pesosDesdeCentavos(concepto.precio_unitario_centavos) : null);
    if (precioSugerido) {
      return [
        el("span", "sugerido", precioSugerido),
        cadaUno,
        el("span", "etiqueta-sugerido", "de siempre"),
      ];
    }
    return [el("span", "sin-precio", "sin precio")];
  }

  function tablaConceptos(conceptos, sugeridosLista) {
    const sugeridos = new Map();
    for (const s of sugeridosLista) sugeridos.set(normalizar(s && s.descripcion), s);

    const tabla = el("table", "conceptos");
    const cuerpo = el("tbody");
    for (const c of conceptos) {
      if (!c || typeof c !== "object") continue;
      const cantidad = Number.isInteger(c.cantidad) ? c.cantidad : 1;
      cuerpo.append(
        el(
          "tr",
          null,
          el("td", "c-cantidad", `${cantidad}×`),
          el("td", "c-descripcion", texto(c.descripcion, "—")),
          el("td", "c-precio", ...celdaPrecio(c, sugeridos))
        )
      );
    }
    tabla.append(cuerpo);
    return tabla;
  }

  function pintarNota() {
    $nota.replaceChildren();
    const nota = estado.nota;
    if (!nota) {
      $nota.append(
        el("p", "vacio", "Mándame un audio por WhatsApp y aquí te enseño lo que entendí.")
      );
      return;
    }

    // Lo que escuché
    if (nota.transcripcion) {
      const t = nota.transcripcion;
      const segundos = typeof t.duracion_s === "number" ? Math.max(1, Math.round(t.duracion_s)) : null;
      $nota.append(
        bloque(
          "Lo que escuché",
          el("blockquote", "escuche", `“${texto(t.texto, "…")}”`),
          segundos ? el("div", "escuche-meta", `Audio de ${segundos} s`) : null
        )
      );
    } else if (nota.mensaje && nota.mensaje.tipo === "audio") {
      $nota.append(bloque("Lo que escuché", el("p", "escuche-meta", "Estoy oyendo tu audio…")));
    } else if (nota.mensaje && texto(nota.mensaje.texto)) {
      $nota.append(
        bloque("Lo que me escribiste", el("blockquote", "escuche", texto(nota.mensaje.texto)))
      );
    }

    // Lo que entendí
    const x = nota.extraccion;
    if (x) {
      const cliente = x.cliente || {};
      const nombre = texto(cliente.nombre) || texto(cliente.referencia) || "Sin nombre";
      const intencion = INTENCIONES[x.intencion || nota.intencion];
      const contenido = [
        el(
          "div",
          "encabezado-nota",
          el("span", "cliente", nombre),
          intencion ? el("span", "intencion", intencion) : null
        ),
      ];
      const conceptos = Array.isArray(x.conceptos) ? x.conceptos : [];
      if (conceptos.length) contenido.push(tablaConceptos(conceptos, nota.sugeridos));

      const monto = pesosDesdeCentavos(x.monto_mencionado_centavos);
      if (monto) {
        contenido.push(el("p", "dato", "Monto que dijiste: ", el("span", "dinero", monto)));
      }
      if (x.fecha_pago) {
        contenido.push(el("p", "dato", "Paga el ", el("span", "fecha", fechaDePago(x.fecha_pago))));
      }
      const dudas = Array.isArray(x.dudas) ? x.dudas.filter((d) => texto(d)) : [];
      if (dudas.length) {
        contenido.push(
          el("p", "dato", "No me quedó claro:"),
          el("ul", "dudas", ...dudas.map((d) => el("li", null, d)))
        );
      }
      $nota.append(bloque("Lo que entendí", ...contenido));
    } else if (nota.intencion && INTENCIONES[nota.intencion]) {
      $nota.append(bloque("Lo que entendí", el("p", "dato", INTENCIONES[nota.intencion])));
    }

    if (nota.consulta) {
      const buscado = herramientasLegibles(nota.consulta.herramientas);
      $nota.append(
        bloque(
          "Busqué en la libreta",
          el("p", "dato", buscado ? `Revisé ${buscado}.` : "Revisé la libreta.")
        )
      );
    }

    // La cuenta
    if (nota.calculo) {
      const c = nota.calculo;
      const contenido = [
        el(
          "div",
          "cuenta",
          el("span", "cuenta-etiqueta", "Total"),
          el("span", "dinero", texto(c.total, "—"))
        ),
      ];
      const diferencia = textoDiferencia(c.diferencia_centavos);
      if (diferencia) {
        contenido.push(
          el(
            "p",
            "aviso-diferencia",
            "No cuadra: ",
            el("strong", null, diferencia),
            " de lo que suma la nota. Anoté la suma."
          )
        );
      }
      $nota.append(bloque("La cuenta", ...contenido));
    }

    // Lo que anoté
    if (nota.aprobacion) {
      const a = nota.aprobacion;
      const recordatorio = nota.recordatorio;
      $nota.append(
        bloque(
          "Lo que anoté",
          el(
            "span",
            "sello sello-guardado",
            "Guardado. ",
            el("span", "cliente", texto(a.cliente, "Sin nombre")),
            " me debe ",
            el("span", "dinero", texto(a.saldo, "—"))
          ),
          recordatorio && recordatorio.fecha
            ? el("p", "dato", "Te aviso el ", el("span", "fecha", fechaDePago(recordatorio.fecha)), ".")
            : null
        )
      );
    } else if (nota.borrador) {
      const b = nota.borrador;
      const tipo = TIPO_MOVIMIENTO[b.tipo];
      $nota.append(
        bloque(
          "Lo que anoté",
          el(
            "span",
            "sello sello-borrador",
            tipo && texto(b.total) ? `Borrador: ${tipo} de ` : "Borrador",
            tipo && texto(b.total) ? el("span", "dinero", texto(b.total)) : null,
            " · falta que lo guardes"
          )
        )
      );
    }

    if (nota.respuesta) {
      $nota.append(bloque("Lo que contesté", el("p", "respuesta", nota.respuesta)));
    }

    // Aviso del día de pago (llega solo, sin que nadie escriba)
    if (nota.aviso) {
      const a = nota.aviso;
      $nota.append(
        bloque(
          "Te dejé un aviso",
          el(
            "div",
            "encabezado-nota",
            el("span", "cliente", texto(a.cliente, "Sin nombre")),
            el("span", "intencion", "Hoy le toca pagar")
          ),
          el("div", "cuenta", el("span", "cuenta-etiqueta", "Me debe"), el("span", "dinero", texto(a.saldo, "—")))
        )
      );
      if (texto(a.mensaje_para_cliente)) {
        $nota.append(
          bloque(
            "Para que se lo reenvíes",
            el("p", "mensaje-listo mensaje-grande", texto(a.mensaje_para_cliente))
          )
        );
      }
    }

    // Lo que no me salió
    const errores = nota.errores.filter((e) => e && (texto(e.paso) || texto(e.detalle)));
    if (errores.length) {
      $nota.append(
        bloque(
          "Algo no me salió",
          el(
            "ul",
            "errores",
            ...errores.map((e) =>
              el("li", null, [texto(e.paso), texto(e.detalle)].filter(Boolean).join(": "))
            )
          )
        )
      );
    }
  }

  // ------------------------------------------------------------------------------------------
  // Columna 3: mi libreta
  // ------------------------------------------------------------------------------------------

  function pintarLibreta(idsNuevos) {
    $libreta.replaceChildren();

    // Quién me debe (ordenado de mayor a menor saldo; sólo compara, no resta)
    const clientes = [...estado.clientes.values()].sort(
      (a, b) =>
        compararCentavos(b.saldo_centavos, a.saldo_centavos) ||
        a.cliente.localeCompare(b.cliente, "es")
    );
    const saldos = clientes.length
      ? el(
          "ul",
          "saldos",
          ...clientes.map((c) =>
            el(
              "li",
              idsNuevos.has(c.eventoId) ? "saldo saldo-reciente" : "saldo",
              el("span", "cliente", c.cliente),
              el("span", "dinero", c.saldo)
            )
          )
        )
      : el("p", "vacio", "Todavía no guardo ningún saldo.");
    $libreta.append(bloque("Quién me debe", saldos));

    // Por guardar
    const borradores = [...estado.borradores.values()];
    const pendientes = borradores.length
      ? el(
          "ul",
          "pendientes",
          ...borradores.map((b) =>
            el(
              "li",
              "pendiente",
              el(
                "div",
                "renglon",
                el("span", "cliente", texto(b.cliente, "Sin nombre")),
                el("span", "dinero", texto(b.total, "—"))
              ),
              el(
                "div",
                "sub",
                [
                  TIPO_MOVIMIENTO[b.tipo] || "movimiento",
                  b.fecha_pago ? `paga el ${fechaDePago(b.fecha_pago, true)}` : "",
                ]
                  .filter(Boolean)
                  .join(" · ")
              )
            )
          )
        )
      : el("p", "vacio", "Nada pendiente de guardar.");
    $libreta.append(bloque("Por guardar", pendientes));

    // Avisos
    const recordatorios = [...estado.recordatorios.values()];
    const avisos = recordatorios.length
      ? el(
          "ul",
          "recordatorios",
          ...recordatorios.map((r) =>
            r.estado === "enviado"
              ? el(
                  "li",
                  "recordatorio",
                  el(
                    "div",
                    "renglon",
                    el("span", "cliente", r.cliente),
                    r.saldo ? el("span", "dinero", r.saldo) : null
                  ),
                  el("div", "sub", "Te dejé el mensaje listo para reenviar"),
                  r.mensaje ? el("p", "mensaje-listo", r.mensaje) : null
                )
              : el(
                  "li",
                  "recordatorio",
                  el("div", "renglon", el("span", "cliente", r.cliente)),
                  el("div", "sub", r.fecha ? `Te aviso el ${fechaDePago(r.fecha)}` : "Te aviso ese día")
                )
          )
        )
      : el("p", "vacio", "Sin avisos por ahora.");
    $libreta.append(bloque("Avisos", avisos));
  }

  // ------------------------------------------------------------------------------------------
  // Aplicar lotes y pintar
  // ------------------------------------------------------------------------------------------

  let primeraCarga = true;

  function aplicarLote(lote) {
    const nuevos = lote
      .filter((e) => e && Number.isInteger(e.id))
      .sort((a, b) => a.id - b.id)
      .filter(aplicar);
    if (!nuevos.length && !primeraCarga) return;
    const animar = !primeraCarga;
    for (const evento of nuevos) agregarALineaDeTiempo(evento, animar);
    pintarNota();
    pintarLibreta(animar ? new Set(nuevos.map((e) => e.id)) : new Set());
    // Lo más nuevo a la vista: arriba en la línea de tiempo, abajo en la nota.
    const comportamiento = animar ? "smooth" : "auto";
    $eventos.scrollTo({ top: 0, behavior: comportamiento });
    $nota.scrollTo({ top: $nota.scrollHeight, behavior: comportamiento });
    primeraCarga = false;
  }

  function reiniciarPantalla() {
    estado = estadoVacio();
    primeraCarga = true;
    $eventos.replaceChildren();
    pintarNota();
    pintarLibreta(new Set());
  }

  function mostrarEstado(clase, mensaje) {
    $estado.className = `estado estado-${clase}`;
    $estadoTexto.textContent = mensaje;
  }

  // ------------------------------------------------------------------------------------------
  // Modo demo: el guion fijo de Doña Lupe, sin servidor
  // ------------------------------------------------------------------------------------------
  //
  // demo-eventos.json = {pasos: [{paso, titulo, guion, eventos: [EventoPublico…]}]}. El estado
  // de la demo vive sólo en memoria: una recarga vuelve al inicio. Para regresar un paso se
  // reconstruye la pantalla desde cero con los eventos de los pasos anteriores, igual que hace
  // el modo real al recargar.

  const demo = {
    pasos: [],
    hechos: 0, // pasos ya mostrados completos
    enCurso: null, // {i} mientras se reproducen los eventos del paso `hechos`
    auto: false,
    temporizador: null,
  };

  const $demo = document.getElementById("demo");
  const $demoPasos = document.getElementById("demo-pasos");
  const $demoGuion = document.getElementById("demo-guion");
  const $demoAnterior = document.getElementById("demo-anterior");
  const $demoSiguiente = document.getElementById("demo-siguiente");
  const $demoAuto = document.getElementById("demo-auto");
  const $demoInicio = document.getElementById("demo-inicio");

  function esperar(funcion, ms) {
    clearTimeout(demo.temporizador);
    demo.temporizador = setTimeout(funcion, ms);
  }

  function detener() {
    clearTimeout(demo.temporizador);
    demo.temporizador = null;
  }

  /** Deja la pantalla como queda al terminar los primeros `n` pasos, sin animar. */
  function reconstruirHasta(n) {
    detener();
    demo.enCurso = null;
    demo.hechos = Math.max(0, Math.min(n, demo.pasos.length));
    reiniciarPantalla();
    aplicarLote(demo.pasos.slice(0, demo.hechos).flatMap((p) => p.eventos));
    pintarControles();
  }

  function reproducirPaso() {
    if (demo.enCurso || demo.hechos >= demo.pasos.length) return;
    detener();
    demo.enCurso = { i: 0 };
    pintarControles();
    const eventos = demo.pasos[demo.hechos].eventos;
    const tic = () => {
      if (!demo.enCurso) return;
      aplicarLote([eventos[demo.enCurso.i]]);
      demo.enCurso.i += 1;
      if (demo.enCurso.i < eventos.length) {
        esperar(tic, demo.auto ? PAUSA_EVENTO_AUTO_MS : PAUSA_EVENTO_MS);
      } else {
        terminarPaso();
      }
    };
    tic();
  }

  function terminarPaso() {
    demo.enCurso = null;
    demo.hechos += 1;
    if (demo.hechos >= demo.pasos.length) demo.auto = false;
    pintarControles();
    if (demo.auto) esperar(reproducirPaso, PAUSA_ENTRE_PASOS_MS);
  }

  function siguiente() {
    if (demo.enCurso) {
      // A media reproducción: muestro de golpe lo que falta del paso.
      detener();
      aplicarLote(demo.pasos[demo.hechos].eventos.slice(demo.enCurso.i));
      terminarPaso();
      return;
    }
    reproducirPaso();
  }

  function anterior() {
    demo.auto = false;
    reconstruirHasta(demo.enCurso ? demo.hechos : demo.hechos - 1);
  }

  function desdeElInicio() {
    demo.auto = false;
    reconstruirHasta(0);
  }

  function alternarAutomatico() {
    demo.auto = !demo.auto;
    if (!demo.auto) {
      if (!demo.enCurso) detener(); // cancela la espera entre pasos
      pintarControles();
      return;
    }
    if (demo.hechos >= demo.pasos.length) reconstruirHasta(0);
    if (!demo.enCurso) reproducirPaso();
    pintarControles();
  }

  function irAPaso(k) {
    demo.auto = false;
    reconstruirHasta(k);
    reproducirPaso();
  }

  function pintarControles() {
    const total = demo.pasos.length;
    const foco = demo.enCurso ? demo.hechos : demo.hechos - 1; // el paso que está en pantalla
    $demoPasos.replaceChildren(
      ...demo.pasos.map((p, k) => {
        const clases = ["demo-paso"];
        if (k === foco) clases.push("demo-paso-actual");
        else if (k < demo.hechos) clases.push("demo-paso-hecho");
        else if (k === demo.hechos) clases.push("demo-paso-proximo");
        const boton = el(
          "button",
          clases.join(" "),
          el("span", "demo-letra", texto(p.paso, String(k + 1))),
          el("span", "demo-titulo", texto(p.titulo))
        );
        boton.type = "button";
        if (k === foco) boton.setAttribute("aria-current", "step");
        boton.addEventListener("click", (e) => {
          soltarFoco(e);
          irAPaso(k);
        });
        return el("li", null, boton);
      })
    );

    if (foco >= 0) {
      const p = demo.pasos[foco];
      $demoGuion.replaceChildren(
        el("strong", null, `${texto(p.paso, String(foco + 1))}) `),
        texto(p.guion, texto(p.titulo))
      );
    } else {
      $demoGuion.textContent = "Lista para empezar. Pulsa Siguiente o la barra espaciadora.";
    }

    $demoAnterior.disabled = demo.hechos === 0 && !demo.enCurso;
    $demoSiguiente.disabled = demo.hechos >= total && !demo.enCurso;
    $demoAuto.textContent = demo.auto ? "Pausa" : "Automático";
    $demoAuto.setAttribute("aria-pressed", String(demo.auto));

    if (demo.hechos >= total && !demo.enCurso) mostrarEstado("demo", "Demo completa");
    else if (foco < 0) mostrarEstado("demo", "Demo lista");
    else mostrarEstado("demo", `Demo · paso ${texto(demo.pasos[foco].paso)} de ${total}`);
  }

  /** Tras un clic con el ratón suelto el foco, para que la barra espaciadora siga avanzando. */
  function soltarFoco(evento) {
    if (evento.detail > 0 && evento.currentTarget instanceof HTMLElement) evento.currentTarget.blur();
  }

  function atajosDeTeclado(evento) {
    if (evento.ctrlKey || evento.metaKey || evento.altKey || evento.repeat) return;
    const enBoton = evento.target instanceof HTMLElement && evento.target.closest("button");
    // Sobre un botón, Espacio y Enter lo activan como siempre.
    if (enBoton && (evento.key === " " || evento.key === "Enter")) return;
    const acciones = {
      " ": siguiente,
      ArrowRight: siguiente,
      PageDown: siguiente, // los presentadores inalámbricos mandan PageDown / PageUp
      ArrowLeft: anterior,
      PageUp: anterior,
      Home: desdeElInicio,
      a: alternarAutomatico,
      A: alternarAutomatico,
    };
    const accion = acciones[evento.key];
    if (!accion) return;
    evento.preventDefault();
    accion();
  }

  /** Valida lo mínimo del guion: pasos con eventos que tengan id entero. */
  function leerGuion(datos) {
    const pasos = datos && Array.isArray(datos.pasos) ? datos.pasos : null;
    if (!pasos || !pasos.length) throw new Error("sin pasos");
    return pasos.map((p) => {
      if (!p || !Array.isArray(p.eventos)) throw new Error("paso sin eventos");
      return {
        paso: texto(p.paso),
        titulo: texto(p.titulo),
        guion: texto(p.guion),
        eventos: p.eventos.filter((e) => e && Number.isInteger(e.id)),
      };
    });
  }

  async function iniciarDemo() {
    mostrarEstado("demo", "Cargando demo…");
    try {
      const respuesta = await fetch(ARCHIVO_DEMO, { cache: "no-store", credentials: "omit" });
      if (!respuesta.ok) throw new Error(`HTTP ${respuesta.status}`);
      demo.pasos = leerGuion(await respuesta.json());
    } catch (_) {
      mostrarEstado("caido", "No pude abrir la demo");
      $nota.replaceChildren(
        el(
          "p",
          "vacio",
          "Ábreme con un servidor sencillo (python -m http.server --directory panel) y entra a ?demo=1."
        )
      );
      return;
    }

    $demo.hidden = false;
    const botones = [
      [$demoAnterior, anterior],
      [$demoSiguiente, siguiente],
      [$demoAuto, alternarAutomatico],
      [$demoInicio, desdeElInicio],
    ];
    for (const [boton, accion] of botones) {
      boton.addEventListener("click", (e) => {
        soltarFoco(e);
        accion();
      });
    }
    document.addEventListener("keydown", atajosDeTeclado);

    reconstruirHasta(0);
    if (DEMO_AUTOMATICA) alternarAutomatico();
  }

  // ------------------------------------------------------------------------------------------
  // Modo real: polling a /api/eventos
  // ------------------------------------------------------------------------------------------

  /**
   * Devuelve la URL base del API o null si el host no está permitido. Sólo acepta la misma
   * origin, localhost / 127.0.0.1 (http o https) y los hosts https de HOSTS_PERMITIDOS.
   */
  function baseDelApi() {
    const mismaOrigin = window.location.protocol === "file:" ? null : window.location.origin;
    const api = PARAMS.get("api");
    if (!api) return mismaOrigin;
    let url;
    try {
      url = new URL(api);
    } catch (_) {
      return null;
    }
    if (url.username || url.password || url.search || url.hash) return null;
    const permitido =
      url.origin === mismaOrigin ||
      (HOSTS_LOCALES.includes(url.hostname) && ["http:", "https:"].includes(url.protocol)) ||
      (url.protocol === "https:" && HOSTS_PERMITIDOS.includes(url.hostname));
    return permitido ? url.origin + url.pathname.replace(/\/+$/, "") : null;
  }

  function iniciarEnVivo() {
    const base = baseDelApi();
    if (!base) {
      mostrarEstado("caido", "Falta un servidor válido");
      $nota.replaceChildren(
        el(
          "p",
          "vacio",
          "No puedo hablar con ese servidor. Usa la misma origin, http://localhost o un host de la lista; o mira la demo con ?demo=1."
        )
      );
      return;
    }

    let fallos = 0;
    mostrarEstado("esperando", "Conectando…");

    const consultar = async () => {
      let pausa = PAUSA_CONSULTA_MS;
      try {
        const url = `${base}/api/eventos?desde=${encodeURIComponent(estado.ultimoId)}`;
        const respuesta = await fetch(url, {
          cache: "no-store",
          credentials: "omit",
          headers: { Accept: "application/json" },
        });
        if (!respuesta.ok) throw new Error(`HTTP ${respuesta.status}`);
        const lote = await respuesta.json();
        if (!Array.isArray(lote)) throw new Error("respuesta inesperada");
        aplicarLote(lote);
        fallos = 0;
        mostrarEstado("vivo", "En vivo");
        if (lote.length >= LIMITE_LOTE) pausa = 0; // hay más: sigo de inmediato
      } catch (_) {
        fallos += 1;
        mostrarEstado("caido", "Sin conexión, reintento…");
        pausa = Math.min(PAUSA_CONSULTA_MS * 2 ** fallos, PAUSA_MAXIMA_MS);
      }
      setTimeout(consultar, pausa);
    };

    consultar();
  }

  // ------------------------------------------------------------------------------------------

  pintarNota();
  pintarLibreta(new Set());
  if (MODO_DEMO) iniciarDemo();
  else iniciarEnVivo();
})();
