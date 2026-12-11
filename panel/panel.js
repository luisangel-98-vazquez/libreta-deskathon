/* Panel del operador de Libreta por voz.
 *
 * Todo el estado se reconstruye sólo desde los eventos de GET /api/eventos (docs/contratos.md,
 * sección 5). Nada se guarda en el navegador: sin localStorage, sessionStorage ni cookies, así
 * que una recarga vuelve a pedir desde el evento 0 y queda igual.
 *
 * Modos:
 *   ?ejemplo=1            lee ejemplo-eventos.json y los muestra uno a uno, sin servidor.
 *   (sin parámetros)      pregunta a la misma origin cada 1.5 s.
 *   ?api=https://host     pregunta a otro host (https, o http sólo para localhost).
 *
 * El panel no hace cuentas de dinero: copia los montos ya formateados. Los únicos montos que el
 * contrato manda sólo en centavos (precios dichos en voz) se convierten a texto partiendo la
 * cadena, sin dividir ni redondear.
 */
"use strict";

(() => {
  const PARAMS = new URLSearchParams(window.location.search);
  const MODO_EJEMPLO = PARAMS.get("ejemplo") === "1";
  const PAUSA_EJEMPLO_MS = 1500;
  const PAUSA_CONSULTA_MS = 1500;
  const PAUSA_MAXIMA_MS = 8000;
  const LIMITE_LOTE = 200; // el servidor devuelve como mucho 200 por llamada
  const MAX_EVENTOS_VISIBLES = 150;

  const $eventos = document.getElementById("eventos");
  const $nota = document.getElementById("nota");
  const $libreta = document.getElementById("libreta");
  const $estado = document.getElementById("estado");
  const $estadoTexto = document.getElementById("estado-texto");
  const $repetir = document.getElementById("repetir");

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
        break;
      case "recordatorio_enviado": {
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
        if (nota) nota.errores.push(datos);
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
        if (d.tipo === "boton") return ["Tocaste un botón", canal];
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
      case "calculo":
        return ["Hice la cuenta", `Total ${texto(d.total, "—")}`];
      case "borrador": {
        const partes = [texto(d.cliente, "Sin nombre"), texto(d.total)];
        if (d.fecha_pago) partes.push(`paga el ${fechaDePago(d.fecha_pago, true)}`);
        return ["Lo que anoté (sin guardar)", partes.filter(Boolean).join(" · ")];
      }
      case "aprobacion":
        return ["Guardado en la libreta", `${texto(d.cliente, "Sin nombre")} me debe ${texto(d.saldo, "—")}`];
      case "consulta":
        return ["Me preguntaste", texto(d.pregunta, "Revisé la libreta")];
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
      $nota.append(
        bloque("Me preguntaste", el("p", "dato", texto(nota.consulta.pregunta, "Revisé la libreta")))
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
      if (Number.isInteger(c.diferencia_centavos) && c.diferencia_centavos !== 0) {
        const diferencia = (pesosDesdeCentavos(c.diferencia_centavos) || "").replace("-", "");
        contenido.push(
          el(
            "p",
            "aviso-diferencia",
            "Lo que dijiste no cuadra con la suma: hay ",
            el("strong", null, diferencia),
            " de diferencia."
          )
        );
      }
      $nota.append(bloque("La cuenta", ...contenido));
    }

    // Lo que anoté
    if (nota.aprobacion) {
      const a = nota.aprobacion;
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
          )
        )
      );
    } else if (nota.borrador) {
      $nota.append(
        bloque(
          "Lo que anoté",
          el("span", "sello sello-borrador", "Borrador: falta que lo guardes")
        )
      );
    }

    if (nota.respuesta) {
      $nota.append(bloque("Lo que contesté", el("p", "respuesta", nota.respuesta)));
    }
  }

  // ------------------------------------------------------------------------------------------
  // Columna 3: mi libreta
  // ------------------------------------------------------------------------------------------

  function pintarLibreta(idsNuevos) {
    $libreta.replaceChildren();

    // Quién me debe (ordenado de mayor a menor saldo; sólo compara, no suma)
    const clientes = [...estado.clientes.values()].sort(
      (a, b) => b.saldo_centavos - a.saldo_centavos || a.cliente.localeCompare(b.cliente, "es")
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
  // Modo ejemplo: eventos fijos, sin servidor
  // ------------------------------------------------------------------------------------------

  let temporizadorEjemplo = null;

  function reproducirEjemplo(eventos) {
    clearTimeout(temporizadorEjemplo);
    reiniciarPantalla();
    primeraCarga = false; // en el ejemplo cada evento llega "en vivo"
    $repetir.hidden = true;
    let i = 0;
    const siguiente = () => {
      if (i >= eventos.length) {
        mostrarEstado("ejemplo", "Ejemplo completo");
        $repetir.hidden = false;
        return;
      }
      aplicarLote([eventos[i]]);
      i += 1;
      mostrarEstado("ejemplo", `Ejemplo · ${i} de ${eventos.length}`);
      temporizadorEjemplo = setTimeout(siguiente, PAUSA_EJEMPLO_MS);
    };
    siguiente();
  }

  async function iniciarEjemplo() {
    mostrarEstado("ejemplo", "Cargando ejemplo…");
    let eventos;
    try {
      const respuesta = await fetch("ejemplo-eventos.json", { cache: "no-store" });
      if (!respuesta.ok) throw new Error(`HTTP ${respuesta.status}`);
      eventos = await respuesta.json();
      if (!Array.isArray(eventos)) throw new Error("no es una lista");
    } catch (_) {
      mostrarEstado("caido", "No pude abrir el ejemplo");
      $nota.replaceChildren(
        el(
          "p",
          "vacio",
          "Ábreme con un servidor sencillo (python -m http.server --directory panel) y entra a ?ejemplo=1."
        )
      );
      return;
    }
    $repetir.addEventListener("click", () => reproducirEjemplo(eventos));
    reproducirEjemplo(eventos);
  }

  // ------------------------------------------------------------------------------------------
  // Modo real: polling a /api/eventos
  // ------------------------------------------------------------------------------------------

  /** Devuelve la URL base del API o null si el host no está permitido. */
  function baseDelApi() {
    const api = PARAMS.get("api");
    if (!api) {
      return window.location.protocol === "file:" ? null : window.location.origin;
    }
    let url;
    try {
      url = new URL(api);
    } catch (_) {
      return null;
    }
    const local = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
    if (url.protocol === "https:" || (url.protocol === "http:" && local)) {
      return url.origin + url.pathname.replace(/\/+$/, "");
    }
    return null;
  }

  function iniciarEnVivo() {
    const base = baseDelApi();
    if (!base) {
      mostrarEstado("caido", "Falta un servidor válido");
      $nota.replaceChildren(
        el(
          "p",
          "vacio",
          "Indica el servidor con ?api=https://… (o http://localhost), o mira el ejemplo con ?ejemplo=1."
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
  if (MODO_EJEMPLO) iniciarEjemplo();
  else iniciarEnVivo();
})();
