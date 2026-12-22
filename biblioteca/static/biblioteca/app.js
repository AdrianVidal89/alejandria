/* Alejandria — JavaScript de andar por casa: sin dependencias, sin compilar.
   Lo pinta todo Django; aquí solo se cambian trozos de página y se atiende al
   teclado. Casi todo va delegado en el documento, porque la barra, la lista y
   la ficha se sustituyen enteras y lo nuevo tiene que seguir funcionando. */
(function () {
  "use strict";

  const $ = (s, raiz = document) => raiz.querySelector(s);
  const $$ = (s, raiz = document) => Array.from(raiz.querySelectorAll(s));
  const csrf = () => (document.cookie.match(/csrftoken=([^;]+)/) || [])[1]
    || ($('[name="csrfmiddlewaretoken"]') || {}).value || "";
  const raiz = document.documentElement;
  const central = $("#central");
  const detalle = $("#detalle");
  const estrecho = window.matchMedia("(max-width: 900px)");
  const plural = (n, uno, varios) => `${n} ${n === 1 ? uno : varios}`;
  // Sin tildes ni mayúsculas: «nomina» encuentra «Nómina».
  const llano = (t) => t.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().trim();
  const icono = (nombre, n = 16) =>
    `<svg class="ico" width="${n}" height="${n}" aria-hidden="true"><use href="#i-${nombre}"/></svg>`;

  function crear(etiqueta, clase, texto) {
    const e = document.createElement(etiqueta);
    if (clase) e.className = clase;
    if (texto !== undefined) e.textContent = texto;
    return e;
  }

  async function enviarForm(url, datos) {
    const r = await fetch(url, {
      method: "POST", body: datos, headers: { "X-Parcial": "1", "X-CSRFToken": csrf() },
    });
    if (!r.ok) {
      // Los 400 traen el motivo en claro; de lo demás no hay nada que enseñar.
      throw new Error(r.status === 400 ? await r.text() : "No se ha podido hacer. Vuelve a intentarlo.");
    }
    return r;
  }

  /* --- Avisos flotantes ------------------------------------------------------ */
  const cajaAvisos = $("#avisos");
  function aviso(texto, { mal = false, boton = "", alPulsar = null, dura = 4500 } = {}) {
    if (!cajaAvisos) return;
    const a = crear("div", mal ? "aviso-flotante mal" : "aviso-flotante");
    a.append(crear("span", "", texto));
    const quitar = () => a.remove();
    if (boton) {
      const b = crear("button", "", boton);
      b.type = "button";
      b.addEventListener("click", () => { quitar(); alPulsar(); });
      a.append(b);
    }
    cajaAvisos.append(a);
    while (cajaAvisos.children.length > 3) cajaAvisos.firstChild.remove();
    setTimeout(quitar, mal || boton ? dura + 3000 : dura);
  }
  const fallo = (e) => aviso(
    e instanceof TypeError ? "Sin conexión con Alejandria." : e.message, { mal: true });

  /* --- Memoria del navegador ------------------------------------------------- */
  const leer = (clave, almacen = "localStorage") => {
    try { return window[almacen].getItem(clave); } catch (_) { return null; }
  };
  const apuntar = (clave, valor, almacen = "localStorage") => {
    try { window[almacen].setItem(clave, valor); } catch (_) { /* modo privado */ }
  };
  const alLlegar = leer("aviso", "sessionStorage");  // el que dejó la página anterior
  if (alLlegar) {
    aviso(alLlegar, { dura: 7000 });
    try { sessionStorage.removeItem("aviso"); } catch (_) { /* modo privado */ }
  }

  /* --- Tema ------------------------------------------------------------------ */
  function cambiarTema() {
    // En «auto» manda el sistema: se parte de lo que se está viendo.
    const ahora = raiz.dataset.tema;
    const oscuro = ahora === "oscuro" ||
      (ahora === "auto" && window.matchMedia("(prefers-color-scheme: dark)").matches);
    raiz.dataset.tema = oscuro ? "claro" : "oscuro";
    document.cookie = `tema=${raiz.dataset.tema};path=/;max-age=31536000;samesite=lax`;
    // La vista de Word/Markdown pinta su marco según el tema: se vuelve a pedir.
    $$('iframe[src*="/vista/"]').forEach((marco) => { marco.src = marco.src; });
  }

  /* --- Ancho de los paneles (se recuerda en el navegador) -------------------- */
  const claveAncho = (cual) => `alejandria-${cual}-v3`;
  const LIMITES = { detalle: [340, 0.68], arbol: [170, 0.34] };
  Object.keys(LIMITES).forEach((cual) => {
    const guardado = leer(claveAncho(cual));
    if (guardado) raiz.style.setProperty(`--${cual}`, guardado);
  });
  $$(".tirador").forEach((tirador) => {
    const cual = tirador.dataset.tira;
    const [minimo, proporcion] = LIMITES[cual];
    tirador.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      tirador.setPointerCapture(e.pointerId);
      const inicio = e.clientX;
      const ancho = parseInt(getComputedStyle(raiz).getPropertyValue(`--${cual}`), 10);
      // El árbol se ensancha hacia la derecha; la ficha, hacia la izquierda.
      const sentido = tirador.dataset.lado === "izquierda" ? 1 : -1;
      const mover = (ev) => {
        const tope = Math.max(minimo, Math.round(window.innerWidth * proporcion));
        const valor = Math.min(tope, Math.max(minimo, ancho + sentido * (ev.clientX - inicio)));
        raiz.style.setProperty(`--${cual}`, valor + "px");
      };
      tirador.addEventListener("pointermove", mover);
      tirador.addEventListener("lostpointercapture", () => {
        tirador.removeEventListener("pointermove", mover);
        apuntar(claveAncho(cual), getComputedStyle(raiz).getPropertyValue(`--${cual}`).trim());
      }, { once: true });
    });
    tirador.addEventListener("dblclick", () => {  // doble clic: el ancho de fábrica
      raiz.style.removeProperty(`--${cual}`);
      try { localStorage.removeItem(claveAncho(cual)); } catch (_) { /* modo privado */ }
    });
  });

  /* --- Desplegables de los filtros ------------------------------------------- */
  function filtrarLista(caja) {
    const lista = $(caja.dataset.filtra);
    if (!lista) return;
    const texto = llano(caja.value);
    $$("[data-nombre]", lista).forEach((fila) => {
      fila.hidden = !!texto && !llano(fila.dataset.nombre).includes(texto);
    });
  }
  document.addEventListener("input", (e) => {
    if (e.target.matches(".filtro-lista")) filtrarLista(e.target);
  });

  // Uno abierto a la vez. Elegir dentro no lo cierra (se marcan varias opciones
  // seguidas); se cierra al pulsar fuera o con Escape. «toggle» no burbujea: se
  // escucha en la fase de captura.
  const desplegables = () => $$("details.desplegable");
  document.addEventListener("toggle", (e) => {
    const d = e.target;
    if (!d.matches || !d.matches("details.desplegable") || !d.open) return;
    desplegables().forEach((otro) => { if (otro !== d) otro.open = false; });
    const caja = $(".filtro-lista", d);
    if (caja && !d.dataset.reabierto && !estrecho.matches) caja.focus();
    delete d.dataset.reabierto;
  }, true);
  document.addEventListener("click", (e) => {
    desplegables().forEach((d) => { if (d.open && !d.contains(e.target)) d.open = false; });
  });

  /* --- Filtrar sin recargar la página ---------------------------------------- */
  /* Se piden solo la barra y la lista, y se cambian en el sitio. El desplegable
     abierto se vuelve a abrir tal cual y la ficha de la derecha no se toca. */
  let filtroEnCurso = null;
  const idAbierto = () => {
    const ficha = $("#ficha-documento");
    const m = ficha && ficha.action.match(/doc\/(\d+)/);
    return m ? m[1] : null;
  };

  async function aplicarFiltro(href, historial = "push") {
    const destino = new URL(href, location.href);
    const docEnUrl = new URL(location.href).searchParams.get("doc");
    if (historial === "push" || historial === "replace") {
      if (docEnUrl) destino.searchParams.set("doc", docEnUrl);
      else destino.searchParams.delete("doc");
    }
    const pedido = new URL(destino);
    pedido.searchParams.set("parcial", "filtrado");
    if (idAbierto()) pedido.searchParams.set("doc", idAbierto());

    const barra = $("#barra-filtros");
    const arbol = $("#arbol-carpetas");
    const indice = desplegables().findIndex((d) => d.open);
    const menu = indice >= 0 ? desplegables()[indice] : null;
    const recuerdo = {
      scroll: menu ? $$(".lista-facetas", menu).map((l) => l.scrollTop) : [],
      texto: menu && $(".filtro-lista", menu) ? $(".filtro-lista", menu).value : "",
      arbol: arbol ? arbol.scrollTop : 0,
    };

    if (filtroEnCurso) filtroEnCurso.abort();
    const turno = filtroEnCurso = new AbortController();
    document.body.classList.add("cargando");
    try {
      const r = await fetch(pedido, { signal: turno.signal });
      if (!r.ok) throw new Error(r.status);
      const nuevo = new DOMParser().parseFromString(await r.text(), "text/html");
      if (!$("#barra-filtros", nuevo) || !$("#central", nuevo)) throw new Error("sin partes");
      barra.replaceChildren(...$("#barra-filtros", nuevo).childNodes);
      central.replaceChildren(...$("#central", nuevo).childNodes);
      central.scrollTop = 0;
      const arbolNuevo = $("#arbol-carpetas", nuevo);
      if (arbol && arbolNuevo) {
        arbol.replaceChildren(...arbolNuevo.childNodes);
        arbol.scrollTop = recuerdo.arbol;
      }
      document.title = nuevo.title;
      if (historial === "push") history.pushState(null, "", destino);
      else if (historial === "replace") history.replaceState(null, "", destino);
      const q = $("#q");
      if (q && (historial === "volver" || document.activeElement !== q)) q.value = destino.searchParams.get("q") || "";
      ultimaMarcada = null;
      refrescarSeleccion();

      const otraVez = indice >= 0 ? desplegables()[indice] : null;
      if (otraVez) {
        otraVez.dataset.reabierto = "1";
        otraVez.open = true;
        const caja = $(".filtro-lista", otraVez);
        if (caja && recuerdo.texto) {
          caja.value = recuerdo.texto;
          filtrarLista(caja);
        }
        $$(".lista-facetas", otraVez).forEach((l, i) => { l.scrollTop = recuerdo.scroll[i] || 0; });
      }
    } catch (err) {
      if (err.name !== "AbortError") location.href = destino;  // plan B: recargar
    } finally {
      if (filtroEnCurso === turno) document.body.classList.remove("cargando");
    }
  }
  const refrescarLista = () => (central ? aplicarFiltro(location.href, "no") : Promise.resolve());

  document.addEventListener("click", (e) => {
    const enlace = e.target.closest("#barra-filtros a, #arbol-carpetas a, #central a");
    if (!enlace || !central || e.ctrlKey || e.metaKey || e.shiftKey || e.button !== 0) return;
    const url = new URL(enlace.href, location.href);
    // Solo lo que se queda en la biblioteca: «Editar» lleva a Organizar.
    if (url.origin !== location.origin || url.pathname !== location.pathname) return;
    e.preventDefault();
    // Un enlace que cambia de modo de navegar (carpetas ⟷ filtros) necesita la
    // página entera, que los paneles no son los mismos.
    const conArbol = !!$("#arbol-carpetas");
    if (conArbol && ["vista", "etiqueta", "corresponsal", "tipo", "anio"].some((c) => url.searchParams.get(c))) {
      location.href = url;
      return;
    }
    aplicarFiltro(url);
  });
  document.addEventListener("change", (e) => {
    if (e.target.id !== "orden") return;
    const url = new URL(location.href);
    url.searchParams.set("orden", e.target.value);
    url.searchParams.delete("pagina");
    aplicarFiltro(url);
  });

  // Buscar mientras se escribe. Solo deja huella en el historial al empezar.
  const buscador = $(".buscador");
  if (buscador && central) {
    const q = $("#q");
    let reloj = null;
    const buscar = () => {
      clearTimeout(reloj);
      const url = new URL(location.href);
      const antes = url.searchParams.get("q") || "";
      const texto = q.value.trim();
      if (texto === antes) return;
      if (texto) url.searchParams.set("q", texto); else url.searchParams.delete("q");
      url.searchParams.delete("pagina");
      if (url.searchParams.get("orden") === "relevancia") url.searchParams.delete("orden");
      aplicarFiltro(url, antes ? "replace" : "push");
    };
    q.addEventListener("input", () => { clearTimeout(reloj); reloj = setTimeout(buscar, 220); });
    buscador.addEventListener("submit", (e) => { e.preventDefault(); buscar(); q.blur(); });
  }

  /* --- Abrir un documento ---------------------------------------------------- */
  const filas = () => $$("#documentos [data-id]");
  const filaDe = (id) => $(`#documentos [data-id="${id}"]`);
  const marcarActiva = (id) => filas().forEach((f) => f.classList.toggle("activa", f.dataset.id === String(id)));

  let panelEnCurso = null;
  let relojPanel = null;

  async function cargarPanel(id) {
    if (panelEnCurso) panelEnCurso.abort();
    panelEnCurso = new AbortController();
    try {
      const r = await fetch(`/doc/${id}/panel/`, { signal: panelEnCurso.signal });
      if (!r.ok) throw new Error("Ese documento ya no está.");
      const html = await r.text();
      if (window.Visor) window.Visor.soltar(detalle);
      detalle.innerHTML = html;
      detalle.scrollTop = 0;
      if (window.Visor) window.Visor.enganchar(detalle);
      engancharFicha();
      return true;
    } catch (e) {
      if (e.name !== "AbortError") fallo(e);
      return false;
    }
  }

  // `espera`: al bajar por la lista con la tecla apretada no se pide cada ficha,
  // solo la de la fila en la que se para.
  async function abrir(id, { espera = 0 } = {}) {
    if (!detalle) { location.href = `/doc/${id}/`; return; }
    clearTimeout(relojPanel);
    if (fichaSucia() && !(await guardarFicha())) return;  // no se pierde lo escrito
    marcarActiva(id);
    const url = new URL(location.href);
    const yaEnFicha = document.body.classList.contains("con-ficha");
    url.searchParams.set("doc", id);
    // En el móvil la ficha tapa la lista: el gesto de volver la cierra.
    if (estrecho.matches && !yaEnFicha) history.pushState({ ficha: true }, "", url);
    else history.replaceState(history.state, "", url);
    if (espera) {
      relojPanel = setTimeout(() => cargarPanel(id), espera);
      return;
    }
    if (String(id) !== idAbierto()) await cargarPanel(id);
    document.body.classList.add("con-ficha");
  }

  async function cerrarFicha() {
    if (fichaSucia() && !(await guardarFicha())) return;
    if (history.state && history.state.ficha) { history.back(); return; }
    document.body.classList.remove("con-ficha");
    const url = new URL(location.href);
    url.searchParams.delete("doc");
    history.replaceState(null, "", url);
  }

  let urlVista = new URL(location.href);
  const sinDoc = (u) => { const c = new URL(u); c.searchParams.delete("doc"); c.searchParams.sort(); return c.search; };
  if (central) {
    const recordar = (metodo) => {
      const de = history[metodo].bind(history);
      history[metodo] = (...a) => { de(...a); urlVista = new URL(location.href); };
    };
    recordar("pushState");
    recordar("replaceState");
    window.addEventListener("popstate", async () => {
      const ahora = new URL(location.href);
      const antes = urlVista;
      urlVista = ahora;
      const doc = ahora.searchParams.get("doc");
      if (!doc) document.body.classList.remove("con-ficha");
      if (sinDoc(ahora) !== sinDoc(antes)) await aplicarFiltro(ahora, "volver");
      if (doc && doc !== idAbierto()) {
        marcarActiva(doc);
        if (await cargarPanel(doc)) document.body.classList.add("con-ficha");
      }
    });

    central.addEventListener("click", (e) => {
      if (e.target.closest("input, button, a, label, select")) return;
      const fila = e.target.closest("#documentos [data-id]");
      if (!fila) return;
      if (e.ctrlKey || e.metaKey || e.shiftKey) { marcar(fila, e.shiftKey); return; }
      abrir(fila.dataset.id);
    });
    central.addEventListener("dblclick", (e) => {
      const fila = e.target.closest("#documentos [data-id]");
      if (fila && !e.target.closest("input, label")) verEntero(fila.dataset.id);
    });
  }
  const verEntero = (id) => { location.href = `/doc/${id}/ver/`; };

  /* --- La ficha -------------------------------------------------------------- */
  let cambios = 0;  // sube con cada tecla: dice si se tocó algo mientras se guardaba
  const fichaSucia = () => {
    const e = $("#estado-ficha");
    return !!e && e.dataset.estado === "sucio";
  };
  function marcarEstado(estado) {
    const e = $("#estado-ficha");
    if (e) e.dataset.estado = estado;
    if (detalle) detalle.classList.toggle("sucia", estado === "sucio");
  }
  const tocada = () => { cambios += 1; marcarEstado("sucio"); };

  async function guardarFicha() {
    const ficha = $("#ficha-documento");
    if (!ficha) return true;
    const id = idAbierto();
    const cuando = cambios;
    const pendiente = !!$("#aviso-pendiente");
    try {
      const html = await (await enviarForm(ficha.action, new FormData(ficha))).text();
      const nuevo = crear("div");
      nuevo.innerHTML = html;
      const filaNueva = $("#fila-nueva", nuevo);
      const fila = filaDe(id);
      // Su fila, al día: título, etiquetas, fecha… y no solo el título.
      if (fila && filaNueva) {
        const puesta = filaNueva.content.firstElementChild;
        puesta.classList.toggle("activa", fila.classList.contains("activa"));
        $(".chk", puesta).checked = $(".chk", fila).checked;
        fila.replaceWith(puesta);
      }
      // Si entre tanto se ha abierto otro o se ha seguido escribiendo, la ficha
      // no se toca: pisarla cambiaría un documento por otro.
      if (idAbierto() === id && cuando === cambios) {
        ["cabecera", "ficha"].forEach((parte) => {
          const vieja = $(`:scope > [data-parte="${parte}"]`, detalle);
          const otra = $(`:scope > [data-parte="${parte}"]`, nuevo);
          if (vieja && otra) vieja.replaceWith(otra);
        });
        engancharFicha();
        marcarEstado("guardado");
      }
      if (pendiente && !$("#aviso-pendiente", nuevo)) sacarDeRecien(id);
      return true;
    } catch (e) {
      fallo(e);
      return false;
    }
  }

  // Al catalogar uno desde «Recién llegados» su fila sobra y el contador baja.
  function sacarDeRecien(id) {
    $$("#barra-filtros .insignia").forEach((i) => {
      const n = Math.max(0, parseInt(i.textContent, 10) - 1);
      if (i.closest(".recien") || i.closest("summary")) { i.textContent = n; i.hidden = !n; }
    });
    if (new URL(location.href).searchParams.get("vista") === "por_revisar" && filaDe(id)) {
      filaDe(id).remove();
    }
  }

  function engancharFicha() {
    const ficha = $("#ficha-documento");
    if (!ficha) return;
    if (detalle) detalle.classList.remove("sucia");
    engancharCampos();
    engancharEtiquetas(ficha);
    ficha.addEventListener("input", (e) => { if (e.target.name) tocada(); });
    ficha.addEventListener("change", (e) => { if (e.target.name) tocada(); });
    ficha.addEventListener("submit", (e) => { e.preventDefault(); guardarFicha(); });
    traerAfines(idAbierto());
  }

  async function traerAfines(id) {
    try {
      const r = await fetch(`/doc/${id}/afines/`);
      if (!r.ok || idAbierto() !== id) return;
      const nuevo = crear("div");
      nuevo.innerHTML = await r.text();
      if (idAbierto() !== id) return;
      ["sugerencias", "parecidos"].forEach((cual) => {
        const hueco = $(`#${cual}`);
        const trozo = $(`[data-para="${cual}"]`, nuevo);
        if (hueco && trozo) hueco.replaceChildren(...trozo.children);
      });
    } catch (_) { /* es un extra: si no llega, no pasa nada */ }
  }

  document.addEventListener("click", async (e) => {
    const b = e.target.closest("button, a");
    if (!b) return;
    const ficha = $("#ficha-documento");
    if (b.id === "cerrar-ficha") cerrarFicha();
    else if (b.id === "boton-estrella" && ficha) {
      const casilla = $("#casilla-favorito");
      casilla.checked = !casilla.checked;
      cambios += 1;
      guardarFicha();
    } else if (b.id === "boton-catalogado" && ficha) {
      $("#marca-revisado").value = "1";
      guardarFicha();
    } else if (b.id === "descartar-ficha") {
      marcarEstado("limpio");
      cargarPanel(idAbierto());
    } else if (b.id === "boton-mover" || b.id === "boton-mover-cancelar") {
      const f = $("#formulario-mover");
      f.hidden = b.id !== "boton-mover" || !f.hidden;
      if (!f.hidden) $('[name="carpeta"]', f).select();
    } else if (b.dataset.nuevo) {
      const caja = $(`[name="${b.dataset.nuevo}"]`, ficha);
      caja.hidden = !caja.hidden;
      if (caja.hidden) caja.value = ""; else caja.focus();
    } else if (b.dataset.una) {
      accionEnBloque(b.dataset.una, [idAbierto()]);
    } else if (b.dataset.pon && ficha) {
      if (b.dataset.pon === "etiquetas") {
        const casilla = $(`[name="etiquetas"][value="${b.value}"]`, ficha);
        if (casilla) casilla.checked = true;
      } else {
        $(`[name="${b.dataset.pon}"]`, ficha).value = b.value;
      }
      b.remove();
      if (!$("#sugerencias button")) $("#sugerencias").replaceChildren();
      tocada();
    } else if (b.dataset.doc && detalle && !(e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      abrir(b.dataset.doc);
    } else if (b.hasAttribute("data-cierra")) {
      b.closest("dialog").close();
    }
  });
  document.addEventListener("submit", async (e) => {
    if (e.target.id !== "formulario-mover") return;
    e.preventDefault();
    if (fichaSucia() && !(await guardarFicha())) return;
    const id = idAbierto();
    try {
      const { ruta } = await (await enviarForm(e.target.action, new FormData(e.target))).json();
      aviso(`Movido a ${ruta.includes("/") ? ruta.replace(/\/[^/]*$/, "") : "la raíz"}`);
      await refrescarLista();
      cargarPanel(id);
    } catch (err) { fallo(err); }
  });
  window.addEventListener("beforeunload", (e) => { if (fichaSucia()) e.preventDefault(); });

  /* --- Etiquetas de la ficha: escribir y elegir ------------------------------- */
  function engancharEtiquetas(ficha) {
    const caja = $("#buscar-etiqueta", ficha);
    const menu = $("#menu-etiquetas", ficha);
    const nuevas = $("#etiquetas-nuevas", ficha);
    if (!caja || !menu) return;
    const opciones = $$(".etq-check", ficha);
    let puesto = 0;

    const cerrar = () => { menu.hidden = true; };
    const apuntarNuevas = () => {
      nuevas.value = $$(".etq-check.nueva", ficha).map((n) => n.dataset.nombre).join(",");
      tocada();
    };
    function anadirNueva(nombre) {
      const chip = crear("label", "etq-check nueva");
      chip.dataset.nombre = nombre;
      const span = crear("span", "", nombre);
      span.insertAdjacentHTML("beforeend", icono("aspa", 12));
      chip.append(span);
      chip.addEventListener("click", (e) => { e.preventDefault(); chip.remove(); apuntarNuevas(); });
      caja.before(chip);
      apuntarNuevas();
    }
    function pintar() {
      const texto = llano(caja.value);
      const casan = opciones.filter((o) => !$("input", o).checked && llano(o.dataset.nombre).includes(texto));
      const igual = opciones.some((o) => llano($("span", o).textContent) === texto);
      menu.replaceChildren(...casan.slice(0, 40).map((o) => {
        const b = crear("button");
        b.type = "button";
        const punto = crear("i", "punto");
        punto.style.background = $("span", o).style.getPropertyValue("--c");
        b.append(punto, o.dataset.nombre);
        b.addEventListener("click", () => {
          $("input", o).checked = true;
          tocada();
          caja.value = "";
          caja.focus();
          pintar();
        });
        return b;
      }));
      if (texto && !igual) {
        const nombre = caja.value.replace(/,/g, " ").trim();
        const b = crear("button", "crear", `Crear «${nombre}»`);
        b.type = "button";
        b.insertAdjacentHTML("afterbegin", icono("mas", 14));
        b.addEventListener("click", () => { anadirNueva(nombre); caja.value = ""; caja.focus(); pintar(); });
        menu.append(b);
      }
      puesto = 0;
      resaltar();
      menu.hidden = !menu.children.length;
      if (!menu.hidden) menu.scrollIntoView({ block: "nearest" });
    }
    function resaltar() {
      Array.from(menu.children).forEach((b, i) => b.classList.toggle("puesta", i === puesto));
      if (menu.children[puesto]) menu.children[puesto].scrollIntoView({ block: "nearest" });
    }
    caja.addEventListener("focus", pintar);
    caja.addEventListener("input", pintar);
    menu.addEventListener("mousedown", (e) => e.preventDefault());  // que no se pierda el foco
    caja.addEventListener("blur", cerrar);
    caja.addEventListener("keydown", (e) => {
      const n = menu.children.length;
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (n) puesto = (puesto + (e.key === "ArrowDown" ? 1 : n - 1)) % n;
        resaltar();
      } else if (e.key === "Enter" || e.key === ",") {
        e.preventDefault();
        if (caja.value.trim() && menu.children[puesto]) menu.children[puesto].click();
      } else if (e.key === "Escape") {
        e.stopPropagation();
        if (menu.hidden) caja.blur(); else cerrar();
      }
    });
    $("#caja-etiquetas", ficha).addEventListener("click", (e) => {
      if (e.target.id === "caja-etiquetas") caja.focus();
    });
  }

  /* --- Campos personalizados de la ficha ------------------------------------- */
  /* Se eligen uno o varios de la lista y aparecen en el acto, listos para
     escribir. Lo que se guarda al enviar la ficha es su valor. */
  const CONTROL = { fecha: "date", numero: "number", moneda: "number", url: "url" };

  function filaDeCampo(pk, nombre, tipo, opciones) {
    const fila = crear("div", "campo-fila nueva");
    fila.dataset.campo = pk;
    const etiqueta = crear("label", "campo", nombre);
    let control;
    if (tipo === "booleano" || tipo === "seleccion") {
      control = crear("select");
      control.append(new Option("—", ""));
      const valores = tipo === "booleano" ? [["1", "Sí"], ["0", "No"]] : opciones.map((o) => [o, o]);
      valores.forEach(([valor, texto]) => control.append(new Option(texto, valor)));
    } else {
      control = crear("input");
      control.type = CONTROL[tipo] || "text";
      if (tipo === "moneda") control.step = "0.01";
      if (tipo === "numero") control.step = "any";
    }
    control.name = `campo_${pk}`;
    etiqueta.append(control);
    // Marca para que el servidor lo conserve aunque se guarde vacío.
    const mantener = crear("input");
    mantener.type = "hidden";
    mantener.name = "campo_mantener";
    mantener.value = pk;
    const quitar = crear("button", "quitar-campo");
    quitar.type = "button";
    quitar.title = "Quitar este campo del documento";
    quitar.innerHTML = icono("aspa", 14);
    fila.append(etiqueta, mantener, quitar);
    return { fila, control };
  }

  function engancharCampos() {
    const lista = $("#campos-lista");
    const bloque = $("#anadir-campo");
    const boton = $("#boton-anadir-campo");
    const elegibles = $("#campos-elegibles");
    const filtro = $("#filtro-campos");
    const botonNuevo = $("#boton-campo-nuevo");
    const campoNuevo = $("#campo-nuevo");
    if (!lista) return;

    const abrirBloque = (si) => {
      bloque.hidden = !si;
      boton.textContent = si ? "Cerrar" : "+ Añadir campo";
      if (si && filtro) filtro.focus();
    };
    boton.addEventListener("click", () => abrirBloque(bloque.hidden));
    if (botonNuevo) {
      botonNuevo.addEventListener("click", () => {
        campoNuevo.hidden = !campoNuevo.hidden;
        if (!campoNuevo.hidden) $("input", campoNuevo).focus();
      });
    }
    if (filtro) {
      filtro.addEventListener("input", () => {
        const texto = llano(filtro.value);
        $$(".campo-elegible", elegibles).forEach((f) => {
          if (f.dataset.puesto !== "1") f.hidden = !!texto && !llano(f.dataset.nombre).includes(texto);
        });
      });
      filtro.addEventListener("keydown", (e) => { if (e.key === "Enter") e.preventDefault(); });
    }

    function anadirElegidos() {
      let primero = null;
      $$(".chk-campo:checked", elegibles).forEach((caja) => {
        const nuevo = filaDeCampo(caja.value, caja.dataset.nombre, caja.dataset.tipo,
          JSON.parse(caja.dataset.opciones || "[]"));
        lista.append(nuevo.fila);
        primero = primero || nuevo.control;
        caja.checked = false;
        const casilla = caja.closest(".campo-elegible");
        casilla.hidden = true;
        casilla.dataset.puesto = "1";
      });
      if (!primero) return;
      tocada();
      abrirBloque(false);
      primero.focus();
    }
    const confirmar = $("#boton-confirmar-campos");
    if (confirmar) confirmar.addEventListener("click", anadirElegidos);
    if (elegibles) {
      elegibles.addEventListener("dblclick", (e) => {
        const casilla = e.target.closest(".campo-elegible");
        if (!casilla) return;
        $(".chk-campo", casilla).checked = true;
        anadirElegidos();
      });
    }

    lista.addEventListener("click", (e) => {
      const aspa = e.target.closest(".quitar-campo");
      if (!aspa) return;
      const fila = aspa.closest(".campo-fila");
      const pk = fila.dataset.campo;
      if (fila.classList.contains("nueva")) {
        fila.remove();  // todavía no estaba guardado: fuera y ya está
      } else {
        // Uno que sí estaba guardado: se manda vacío y sin la marca de
        // conservarlo, que es lo que le dice al servidor que lo borre.
        $(`[name="campo_${pk}"]`, fila).value = "";
        $('[name="campo_mantener"]', fila).remove();
        fila.hidden = true;
      }
      const devuelto = elegibles && $(`.chk-campo[value="${pk}"]`, elegibles);
      if (devuelto) {
        const casilla = devuelto.closest(".campo-elegible");
        casilla.hidden = false;
        delete casilla.dataset.puesto;
      }
      tocada();
    });
  }

  /* --- Selección múltiple ---------------------------------------------------- */
  const barraSel = $("#barra-seleccion");
  let ultimaMarcada = null;
  const seleccionados = () => $$("#documentos .chk:checked").map((c) => c.value);

  function refrescarSeleccion() {
    if (!barraSel) return;
    const n = seleccionados().length;
    const total = filas().length;
    barraSel.hidden = n === 0;
    document.body.classList.toggle("seleccionando", n > 0);
    $("#contador-seleccion").textContent = plural(n, "seleccionado", "seleccionados");
    const vista = new URL(location.href).searchParams.get("vista") || "";
    $$("[data-vista]", barraSel).forEach((b) => {
      const v = b.dataset.vista;
      b.hidden = v[0] === "!" ? vista === v.slice(1) : vista !== v;
    });
    const todos = $("#chk-todos");
    if (todos) {
      todos.checked = n > 0 && n === total;
      todos.indeterminate = n > 0 && n < total;
    }
    filas().forEach((f) => f.classList.toggle("marcada", $(".chk", f).checked));
  }

  // Con Mayúsculas, todo lo que hay entre la última marcada y esta.
  function marcar(fila, rango, valor) {
    const casilla = $(".chk", fila);
    casilla.checked = valor === undefined ? !casilla.checked : valor;
    const lista = filas();
    const a = lista.indexOf(ultimaMarcada);
    const b = lista.indexOf(fila);
    if (rango && a >= 0) {
      lista.slice(Math.min(a, b), Math.max(a, b) + 1)
        .forEach((f) => { $(".chk", f).checked = casilla.checked; });
    }
    ultimaMarcada = fila;
    refrescarSeleccion();
  }
  document.addEventListener("click", (e) => {
    if (e.target.matches("#documentos .chk")) {
      marcar(e.target.closest("[data-id]"), e.shiftKey, e.target.checked);
    } else if (e.target.id === "chk-todos") {
      $$("#documentos .chk").forEach((c) => { c.checked = e.target.checked; });
      refrescarSeleccion();
    } else if (e.target.closest("#soltar-seleccion")) soltarSeleccion();
  });
  function soltarSeleccion() {
    $$("#documentos .chk:checked").forEach((c) => { c.checked = false; });
    refrescarSeleccion();
  }

  const HECHO = {
    etiquetar: "etiquetado", desetiquetar: "sin esa etiqueta", corresponsal: "actualizado",
    tipo: "actualizado", mover: "movido", favorito: "en favoritos", no_favorito: "fuera de favoritos",
    papelera: "a la papelera", restaurar: "restaurado", revisado: "catalogado", borrar_definitivo: "quitado",
  };
  async function accionEnBloque(accion, ids, extra = {}, { callado = false } = {}) {
    if (!ids.length || !barraSel) return;
    const abierto = idAbierto();
    if (ids.includes(abierto) && fichaSucia() && !(await guardarFicha())) return;
    const datos = new FormData();
    datos.append("accion", accion);
    ids.forEach((id) => datos.append("ids", id));
    Object.entries(extra).forEach(([k, v]) => datos.append(k, v));
    try {
      const r = await (await enviarForm(barraSel.action, datos)).json();
      const n = r.afectados;
      const palabra = HECHO[accion];
      const varios = /[ao]do$/.test(palabra) ? palabra + "s" : palabra;
      if (accion === "mover" && n < r.pedidos) {
        aviso(`Movidos ${n} de ${r.pedidos}. Del resto falta el fichero o no hay permiso.`, { mal: true });
      } else if (!callado) {
        aviso(`${plural(n, "documento", "documentos")} ${n === 1 ? palabra : varios}`,
          accion === "papelera" ? {
            boton: "Deshacer",
            alPulsar: () => accionEnBloque("restaurar", ids, {}, { callado: true }),
          } : {});
      }
      await refrescarLista();
      if (ids.includes(abierto)) {
        // El que se estaba viendo se ha ido de la lista: se pasa al primero.
        if (["papelera", "borrar_definitivo", "restaurar"].includes(accion) && !filaDe(abierto)) {
          if (estrecho.matches) await cerrarFicha();
          else if (filas()[0]) abrir(filas()[0].dataset.id);
          else if (accion !== "borrar_definitivo") cargarPanel(abierto);
          else location.reload();
        } else cargarPanel(abierto);
      }
    } catch (e) { fallo(e); }
  }

  if (barraSel) {
    barraSel.addEventListener("submit", (e) => e.preventDefault());
    barraSel.addEventListener("change", (e) => {
      const { accion, clave } = e.target.dataset;
      if (!accion || !e.target.value) return;
      const valor = e.target.value;
      e.target.value = "";
      accionEnBloque(accion, seleccionados(), { [clave]: valor });
    });
    barraSel.addEventListener("click", (e) => {
      const b = e.target.closest("button[data-accion]");
      if (!b) return;
      const accion = b.dataset.accion;
      if (accion === "zip") descargarZip();
      else if (accion === "mover") {
        const d = $("#dialogo-mover");
        d.returnValue = "";
        d.showModal();
        $("input", d).select();
      } else if (!b.dataset.confirma || confirm(b.dataset.confirma)) accionEnBloque(accion, seleccionados());
    });
    $("#dialogo-mover").addEventListener("close", (e) => {
      if (e.target.returnValue === "mover") {
        accionEnBloque("mover", seleccionados(), { carpeta: $("input", e.target).value });
      }
    });
  }
  function descargarZip() {  // un formulario de verdad: es el navegador quien baja el zip
    const envio = crear("form");
    envio.method = "post";
    envio.action = barraSel.dataset.zip;
    envio.hidden = true;
    const campo = (n, v) => { const i = crear("input"); i.type = "hidden"; i.name = n; i.value = v; envio.append(i); };
    campo("csrfmiddlewaretoken", $('[name="csrfmiddlewaretoken"]', barraSel).value);
    seleccionados().forEach((id) => campo("ids", id));
    document.body.append(envio);
    envio.submit();
    envio.remove();
    aviso("Preparando el zip…");
  }

  /* --- Guardar la búsqueda de ahora ------------------------------------------ */
  document.addEventListener("click", (e) => {
    if (!e.target.closest("#boton-guardar-busqueda")) return;
    const d = $("#dialogo-guardar-busqueda");
    const p = new URL(location.href).searchParams;
    ["doc", "pagina", "nav", "modo", "parcial"].forEach((c) => p.delete(c));
    $('[name="consulta"]', d).value = p.toString();
    $('[name="nombre"]', d).value = $$("#barra-filtros .pastilla span").map((s) => s.textContent).join(", ").slice(0, 120);
    d.showModal();
    $('[name="nombre"]', d).select();
  });
  document.addEventListener("submit", async (e) => {
    const f = e.target;
    if (!f.closest("#dialogo-guardar-busqueda")) return;
    e.preventDefault();
    try {
      await enviarForm(f.action, new FormData(f));
      f.closest("dialog").close();
      aviso("Guardada en «Colección»");
      refrescarLista();
    } catch (err) { fallo(err); }
  });

  /* --- Organizar -------------------------------------------------------------- */
  const organizar = $("#organizar");
  if (organizar) {
    const d = $("#dialogo-editar");
    organizar.addEventListener("click", (e) => {
      const b = e.target.closest("[data-editar]");
      if (!b) return;
      const f = $("form", d);
      f.reset();
      const { editar, id, valor, ...resto } = b.dataset;
      f.elements.que.value = editar;
      f.elements.id.value = id;
      f.elements.nombre.value = valor;
      Object.entries(resto).forEach(([k, v]) => {
        if (k === "inbox") f.elements.inbox.checked = !!v;
        else if (f.elements[k]) f.elements[k].value = v;
      });
      $$("[data-solo]", f).forEach((p) => { p.hidden = p.dataset.solo !== editar; });
      d.showModal();
      f.elements.nombre.select();
    });
    document.addEventListener("submit", async (e) => {
      const f = e.target;
      if (!f.action.endsWith("/organizar/guardar/")) return;
      e.preventDefault();
      if (f.dataset.confirma && !confirm(f.dataset.confirma)) return;
      try {
        await enviarForm(f.action, new FormData(f));
        apuntar("organizar-scroll", String(window.scrollY), "sessionStorage");
        location.reload();
      } catch (err) { fallo(err); }
    });
    const alto = leer("organizar-scroll", "sessionStorage");
    if (alto) {
      window.scrollTo(0, Number(alto));
      sessionStorage.removeItem("organizar-scroll");
    }
  }

  /* --- La paleta (Ctrl+K) ----------------------------------------------------- */
  const paleta = $("#paleta");
  const paletaQ = $("#paleta-q");
  const paletaLista = $("#paleta-lista");
  const ACCIONES = [
    { texto: "Subir documentos", icono: "subir", hacer: () => abrirSubida() },
    { texto: "Recién llegados", icono: "buzon", url: "/?vista=por_revisar" },
    { texto: "Favoritos", icono: "estrella", url: "/?vista=favoritos" },
    { texto: "Navegar por carpetas", icono: "carpeta", url: "/?nav=clasico" },
    { texto: "Navegar con filtros", icono: "etiqueta", url: "/?nav=alejandria" },
    { texto: "Organizar etiquetas y campos", icono: "ajustes", url: "/organizar/" },
    { texto: "Estado y escaneo", icono: "estado", url: "/estado/" },
    { texto: "Cambiar entre claro y oscuro", icono: "luna", hacer: cambiarTema },
    { texto: "Atajos de teclado", icono: "aviso", hacer: () => $("#atajos").showModal() },
  ];
  let paletaPuesta = 0;
  let paletaTurno = 0;
  const filasPaleta = () => $$("[role=option]", paletaLista);
  function resaltarPaleta() {
    filasPaleta().forEach((f, i) => f.setAttribute("aria-selected", i === paletaPuesta));
    const f = filasPaleta()[paletaPuesta];
    if (f) f.scrollIntoView({ block: "nearest" });
  }
  function pintarPaleta(grupos) {
    paletaLista.replaceChildren();
    grupos.filter((g) => g.filas.length).forEach((g) => {
      paletaLista.append(crear("p", "titulo-menu", g.nombre));
      g.filas.forEach((x) => {
        const f = crear("div", "opcion");
        f.setAttribute("role", "option");
        if (x.formato) f.append(crear("span", `formato f-${x.familia}`, x.formato));
        else f.insertAdjacentHTML("beforeend", icono(x.icono, 17));
        f.append(crear("span", "", x.texto));
        if (x.detalle) f.append(crear("em", "", x.detalle));
        f.addEventListener("click", () => {
          paleta.close();
          if (x.hacer) x.hacer();
          else if (x.id) abrir(x.id);
          else location.href = x.url;
        });
        paletaLista.append(f);
      });
    });
    if (!paletaLista.children.length) paletaLista.append(crear("p", "nada", "Nada con ese nombre."));
    paletaPuesta = 0;
    resaltarPaleta();
  }
  async function buscarPaleta() {
    const turno = ++paletaTurno;
    const texto = llano(paletaQ.value);
    const acciones = { nombre: "Acciones", filas: ACCIONES.filter((a) => llano(a.texto).includes(texto)) };
    try {
      const r = await fetch(`${paletaLista.dataset.url}?q=${encodeURIComponent(paletaQ.value)}`);
      const { grupos } = await r.json();
      if (turno === paletaTurno) pintarPaleta([...grupos, acciones]);
    } catch (_) {
      if (turno === paletaTurno) pintarPaleta([acciones]);
    }
  }
  function abrirPaleta() {
    if (paleta.open) return;
    paletaQ.value = "";
    paleta.showModal();
    buscarPaleta();
  }
  if (paleta) {
    let reloj = null;
    paletaQ.addEventListener("input", () => { clearTimeout(reloj); reloj = setTimeout(buscarPaleta, 90); });
    paletaQ.addEventListener("keydown", (e) => {
      const n = filasPaleta().length;
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (n) paletaPuesta = (paletaPuesta + (e.key === "ArrowDown" ? 1 : n - 1)) % n;
        resaltarPaleta();
      } else if (e.key === "Enter") {
        e.preventDefault();
        if (filasPaleta()[paletaPuesta]) filasPaleta()[paletaPuesta].click();
      }
    });
    $("#boton-paleta").addEventListener("click", abrirPaleta);
  }
  // Pulsar fuera de una ventana la cierra (la de subir no: se perdería la lista).
  $$("dialog.modal:not(#dialogo-subida)").forEach((d) => d.addEventListener("mousedown", (e) => {
    if (e.target === d) d.close();
  }));

  /* --- Teclado ---------------------------------------------------------------- */
  document.addEventListener("keydown", (e) => {
    const mando = e.ctrlKey || e.metaKey;
    const tecla = e.key.toLowerCase();
    if (mando && tecla === "k") {
      e.preventDefault();
      if (!$("dialog[open]")) abrirPaleta();
      return;
    }
    if ($("dialog[open]")) return;  // la ventana abierta manda
    if (mando && tecla === "s" && $("#ficha-documento") && detalle) {
      e.preventDefault();
      guardarFicha();
      return;
    }
    const foco = document.activeElement;
    const escribiendo = foco.matches("textarea, select, input:not([type=checkbox])");
    if (e.key === "Escape") {
      const abierto = desplegables().find((d) => d.open);
      if (abierto) {
        abierto.open = false;
        $("summary", abierto).focus();
      } else if (escribiendo) foco.blur();
      else if (seleccionados().length) soltarSeleccion();
      else if (document.body.classList.contains("con-ficha") && estrecho.matches) cerrarFicha();
      return;
    }
    if (escribiendo || mando || e.altKey) return;
    if (e.key === "/") { e.preventDefault(); $("#q").focus(); $("#q").select(); return; }
    if (e.key === "?") { $("#atajos").showModal(); return; }

    // De aquí en adelante, la lista. Si el foco está en un botón, un enlace o
    // el visor, las teclas son suyas: Intro sobre «Subir» no abre un documento.
    if (!central || foco.closest(".visor-lienzo, dialog, details[open]")) return;
    const lista = filas();
    if (!lista.length) return;
    const i = lista.findIndex((f) => f.classList.contains("activa"));
    const salto = { j: 1, arrowdown: 1, k: -1, arrowup: -1 }[tecla];
    if (salto) {
      e.preventDefault();
      const otra = lista[Math.min(lista.length - 1, Math.max(0, i + salto))];
      otra.scrollIntoView({ block: "nearest" });
      if (foco.matches("#documentos [data-id]")) otra.focus({ preventScroll: true });
      if (!otra.classList.contains("activa")) abrir(otra.dataset.id, { espera: 110 });
      return;
    }
    if (i < 0) return;
    const id = lista[i].dataset.id;
    if (tecla === "enter" && !foco.closest("a, button, summary")) {
      verEntero(foco.matches("#documentos [data-id]") ? foco.dataset.id : id);
    } else if (tecla === "x") marcar(lista[i], false);
    else if (tecla === "f") { const b = $("#boton-estrella"); if (b) b.click(); }
    else if (e.key === "Delete" && new URL(location.href).searchParams.get("vista") !== "papelera") {
      accionEnBloque("papelera", seleccionados().length ? seleccionados() : [id]);
    }
  });

  /* --- Miniaturas: si hay cola, se vuelven a pedir ----------------------------- */
  document.addEventListener("error", (e) => {
    const img = e.target;
    if (!(img instanceof HTMLImageElement) || !img.src.includes("/miniatura/")) return;
    const veces = Number(img.dataset.veces || 0) + 1;
    img.classList.add("esperando");
    if (veces > 60) return;
    img.dataset.veces = veces;
    setTimeout(() => {
      const url = new URL(img.src);
      url.searchParams.set("r", veces);
      img.src = url;
    }, 500 + Math.random() * 900);
  }, true);
  document.addEventListener("load", (e) => {
    if (e.target instanceof HTMLImageElement) e.target.classList.remove("esperando");
  }, true);

  /* --- Subir documentos ------------------------------------------------------- */
  /* Ventana con zona de soltar. También se puede soltar en cualquier parte de la
     aplicación: la ventana se abre sola. Se acumulan varios antes de mandarlos. */
  const dialogoSubida = $("#dialogo-subida");
  const entradaFicheros = $("#ficheros");
  const zona = $("#zona-soltar");
  const listaSubida = $("#lista-subida");
  const estadoSubida = $("#estado-subida");
  const botonEnviar = $("#boton-enviar-subida");
  const botonVaciar = $("#boton-vaciar-subida");
  let pendientes = [];
  let subiendo = false;

  function pesoLegible(n) {
    const unidades = ["B", "KB", "MB", "GB"];
    let i = 0;
    while (n >= 1024 && i < unidades.length - 1) { n /= 1024; i += 1; }
    return `${i ? n.toFixed(1).replace(".", ",") : n} ${unidades[i]}`;
  }
  function pintarPendientes() {
    listaSubida.replaceChildren(...pendientes.map((fichero, i) => {
      const linea = crear("li");
      const quitar = crear("button", "quitar-fichero");
      quitar.type = "button";
      quitar.title = "Quitar de la lista";
      quitar.innerHTML = icono("aspa", 13);
      quitar.addEventListener("click", () => { pendientes.splice(i, 1); pintarPendientes(); });
      linea.append(crear("span", "nombre", fichero.name), crear("em", "", pesoLegible(fichero.size)), quitar);
      return linea;
    }));
    const n = pendientes.length;
    botonEnviar.disabled = n === 0 || subiendo;
    botonEnviar.textContent = n ? `Subir ${plural(n, "documento", "documentos")}` : "Subir";
    botonVaciar.hidden = n === 0;
    estadoSubida.textContent = "";
  }
  function anadirFicheros(ficheros) {
    Array.from(ficheros || []).forEach((f) => {
      if (!pendientes.some((p) => p.name === f.name && p.size === f.size)) pendientes.push(f);
    });
    pintarPendientes();
  }
  function abrirSubida() {
    if (dialogoSubida.open) return;
    pintarPendientes();
    dialogoSubida.showModal();
  }
  $("#boton-tema").addEventListener("click", cambiarTema);
  $("#boton-subir").addEventListener("click", abrirSubida);
  $("#boton-cerrar-subida").addEventListener("click", () => dialogoSubida.close());
  botonVaciar.addEventListener("click", () => { pendientes = []; pintarPendientes(); });
  $("#boton-buscar-fichero").addEventListener("click", () => entradaFicheros.click());
  entradaFicheros.addEventListener("change", () => {
    anadirFicheros(entradaFicheros.files);
    entradaFicheros.value = "";  // para poder volver a elegir el mismo
  });
  const traeFicheros = (e) => e.dataTransfer && Array.from(e.dataTransfer.types).includes("Files");
  document.addEventListener("dragover", (e) => {
    if (!traeFicheros(e)) return;
    e.preventDefault();  // que el navegador no se vaya a abrir el PDF
    if (!$("dialog[open]:not(#dialogo-subida)")) abrirSubida();
    zona.classList.add("encima");
  });
  document.addEventListener("dragleave", (e) => { if (!e.relatedTarget) zona.classList.remove("encima"); });
  document.addEventListener("drop", (e) => {
    if (!traeFicheros(e)) return;
    e.preventDefault();
    zona.classList.remove("encima");
    if (!subiendo) anadirFicheros(e.dataTransfer.files);
  });

  botonEnviar.addEventListener("click", () => {
    if (!pendientes.length || subiendo) return;
    const datos = new FormData();
    pendientes.forEach((f) => datos.append("ficheros", f));
    subiendo = true;
    botonEnviar.disabled = true;
    estadoSubida.textContent = "Subiendo…";
    const mal = (motivo) => {
      subiendo = false;
      botonEnviar.disabled = false;
      estadoSubida.textContent = motivo;
    };
    const peticion = new XMLHttpRequest();  // fetch no dice por dónde va la subida
    peticion.open("POST", $("#formulario-subida").action);
    peticion.setRequestHeader("X-Parcial", "1");
    peticion.setRequestHeader("X-CSRFToken", csrf());
    peticion.upload.addEventListener("progress", (e) => {
      if (!e.lengthComputable) return;
      const tanto = Math.round((e.loaded / e.total) * 100);
      estadoSubida.textContent = tanto < 100 ? `Subiendo… ${tanto}%` : "Archivando…";
    });
    peticion.addEventListener("load", () => {
      let r = {};
      try { r = JSON.parse(peticion.responseText); } catch (_) { /* un error del servidor */ }
      if (peticion.status >= 400 || !r.ok) {
        mal(peticion.status === 413 ? "Es demasiado grande." : "No se han podido subir. Míralo en Estado.");
        return;
      }
      if (!r.creados.length) { mal(r.fallidos.join(" · ") || "No se ha subido nada."); return; }
      const partes = [plural(r.creados.length, "documento subido", "documentos subidos")];
      if (r.repetidos.length) partes.push(`${plural(r.repetidos.length, "ya estaba", "ya estaban")} en la biblioteca`);
      partes.push(...r.fallidos);
      apuntar("aviso", partes.join(" · "), "sessionStorage");
      // Y directos a «Recién llegados», con el primero abierto para catalogar.
      marcarEstado("limpio");
      location.href = `/?vista=por_revisar&doc=${r.creados[0]}`;
    });
    peticion.addEventListener("error", () => mal("Se ha cortado la conexión."));
    peticion.send(datos);
  });

  engancharFicha();
  refrescarSeleccion();
})();
