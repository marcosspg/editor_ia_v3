/* Interfaz del editor de gameplays.
 * - Modo «Fuentes»: los vídeos de la sesión (seguidos: el final de uno continúa en el siguiente) y sus pistas.
 * - Modo «Edición»: el proyecto (trabajo/proyecto.json): regiones incluidas (=) y excluidas (X) que se pueden
 *   ampliar, recortar, quitar, reordenar y cortar. Vídeo y audio de una región van siempre juntos.
 * Los tiempos «globales» son los de la sesión completa; los de la línea de tiempo dependen del modo.
 */
const App = (() => {
  const $ = (s) => document.querySelector(s);
  const el = (tag, attrs = {}, ...hijos) => {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
      else if (k === "class") e.className = v;
      else if (v !== undefined && v !== null && v !== false) e.setAttribute(k, v === true ? "" : v);
    }
    for (const h of hijos.flat()) if (h !== null && h !== undefined) e.append(h.nodeType ? h : String(h));
    return e;
  };

  const add = (padre, ...hijos) => padre.append(...hijos.flat().filter((h) => h !== null && h !== undefined && h !== false));

  const ALTO = { regla: 24, c: 30, v: 60, a: 46, d: 52 };  // alturas de la regla y las pistas (deben coincidir con el CSS)
  const Y_PISTAS = ALTO.regla + ALTO.c;  // donde empiezan las pistas de vídeo y audio (encima van los capítulos)

  const st = {
    datos: {}, videos: [], externos: {}, pasos: [], zoom: 0, pxs: 1,
    pestana: "prompt", marcando: false, sucio: false, sel: null, lineaReg: 0, ejDesde: "", ejHasta: "",
    modo: "fuentes", t: 0, tModo: { fuentes: 0, edicion: 0 },
    ed: { datos: null, regiones: [], vista: "completo", sel: null, hist: [], fut: [], sucio: false, cache: null, total: 0, arrastre: false },
    dir: { estado: null, disp: null, temp: null, ultimoT: null },
    // Capítulos (YouTube): inicio de cada uno en tiempo ORIGINAL; base = "montaje" | "sesion" (a qué vídeo se refieren)
    cap: { lista: [], base: null, sel: null, sucio: false, anterior: false, generado: "", clic: null },
  };

  // ------------------------------------------------------------ utilidades
  const hms = (s) => {
    s = Math.max(0, Math.floor(s));
    return [Math.floor(s / 3600), Math.floor(s % 3600 / 60), s % 60].map((n) => String(n).padStart(2, "0")).join(":");
  };
  const hmsd = (s) => `${hms(s)}.${Math.floor((Math.max(0, s) % 1) * 10)}`;
  const aSeg = (txt) => String(txt).trim().split(":").reduce((a, p) => a * 60 + (parseFloat(p) || 0), 0);
  const tam = (b) => b > 1e9 ? (b / 1e9).toFixed(1) + " GB" : (b / 1e6).toFixed(0) + " MB";
  const nombre = (r) => r.split(/[\\/]/).pop();
  const totalFuentes = () => st.videos.reduce((a, v) => a + v.info.duracion, 0);
  const sec = (s) => (st.datos[s] ??= {});
  const r4 = (x) => Math.round(x * 10000) / 10000;
  const limitar = (x, a, b) => Math.max(a, Math.min(b, x));
  const enEdicion = () => st.modo === "edicion";
  // Hay algo que ver en el modo Edición: un proyecto o, al menos, el análisis (diario) sin prompt todavía
  const hayProyecto = () => !!st.ed.datos?.proyecto;
  const hayAnalisis = () => hayProyecto() || !!st.ed.datos?.diario?.length;

  function tostada(msg, error = false, ms = 3500) {
    const t = $("#tostada");
    t.textContent = msg;
    t.className = "tostada" + (error ? " error" : "");
    clearTimeout(t._h);
    t._h = setTimeout(() => t.classList.add("oculto"), ms);
  }

  async function api(url, cuerpo) {
    const op = cuerpo === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(cuerpo) };
    const r = await fetch(url, op);
    const d = await r.json().catch(() => ({ error: `Error ${r.status}` }));
    if (!r.ok || d.error) throw new Error(d.error || `Error ${r.status}`);
    return d;
  }

  function actualizarAviso() {
    $("#aviso-cambios").classList.toggle("oculto", !hayCambios());
  }
  const hayCambios = () => st.sucio || st.ed.sucio || st.cap.sucio;
  function marcarCapSucio(v = true) { st.cap.sucio = v; actualizarAviso(); }
  function marcarSucio(v = true) { st.sucio = v; actualizarAviso(); }
  function marcarEdSucio(v = true) { st.ed.sucio = v; actualizarAviso(); }

  // Tiempo global de la sesión -> archivo y tiempo dentro de él
  function localizarGlobal(g) {
    let acc = 0;
    for (const v of st.videos) {
      if (g < acc + v.info.duracion || v === st.videos.at(-1)) return { v, t: limitar(g - acc, 0, Math.max(0, v.info.duracion - 0.05)), ini: acc };
      acc += v.info.duracion;
    }
    return null;
  }

  // ------------------------------------------------------------ carga
  async function cargar(comprobar = true) {
    const d = await api("/api/config");
    st.datos = d.datos;
    st.pasos = d.estado;
    st.proyecto = d.proyecto;
    $("#ruta-config").textContent = d.ruta;
    $("#nombre-proyecto").textContent = d.proyecto.nombre;
    const tipo = $("#tipo-proyecto");
    tipo.textContent = d.proyecto.tipo === "directo" ? "en directo" : "diferido";
    tipo.className = "chip-tipo " + d.proyecto.tipo;
    document.title = `${d.proyecto.nombre} · Editor de gameplays`;
    if (comprobar) {  // rutas de otro PC o archivos movidos: se preguntan antes de cargar los vídeos
      const r = await api("/api/proyectos/rutas").catch(() => null);
      const faltan = r?.rutas.filter((x) => !x.existe) || [];
      if (faltan.length && (await pedirRutas(faltan))) return cargar(false);
    }
    st.videos = [];
    for (const ruta of d.videos) {
      try { st.videos.push({ ruta, info: await api(`/api/info?ruta=${encodeURIComponent(ruta)}`) }); }
      catch (e) { tostada(`No se pudo abrir ${nombre(ruta)}: ${e.message}`, true, 6000); }
    }
    for (const k of ["micro", "juego"]) await infoExterno(sec("entrada")[k]);
    marcarSucio(false);
    await cargarProyecto(true);
  }

  async function cargarProyecto(elegirModo = false) {
    try {
      const d = await api("/api/proyecto");
      st.ed.datos = d;
      st.ed.regiones = d.proyecto ? structuredClone(d.proyecto.regiones) : [];
      st.ed.hist = []; st.ed.fut = []; st.ed.cache = null;
      const c = d.capitulos;
      Object.assign(st.cap, { lista: c ? structuredClone(c.capitulos) : [], base: c?.base || null, generado: c?.generado || "",
        anterior: !!d.hay_capitulos_anterior });
      if (!st.cap.lista.some((x) => x.id === st.cap.sel)) st.cap.sel = null;
      marcarEdSucio(false);
      marcarCapSucio(false);
      if (elegirModo && hayAnalisis()) { if (enEdicion()) pintarTodo(); else cambiarModo("edicion"); return; }
    } catch (e) {
      st.ed.datos = null;
    }
    pintarTodo();
  }

  async function infoExterno(fuente) {
    if (!fuente || String(fuente).startsWith("pista:") || st.externos[fuente]) return;
    try { st.externos[fuente] = await api(`/api/info?ruta=${encodeURIComponent(fuente)}`); } catch { /* se avisa en el inspector */ }
  }

  function pintarTodo() {
    $("#vacio").classList.toggle("oculto", st.videos.length > 0);
    $("#lienzo").classList.toggle("oculto", st.videos.length === 0);
    document.querySelectorAll("#modos button").forEach((b) => {
      b.classList.toggle("sel", b.dataset.modo === st.modo);
      if (b.dataset.modo === "edicion") b.disabled = !hayAnalisis();
    });
    $("#herr-fuentes").classList.toggle("oculto", enEdicion());
    $("#herr-edicion").classList.toggle("oculto", !enEdicion());
    $("#vista-fuentes").classList.toggle("oculto", enEdicion());
    $("#vista-edicion").classList.toggle("oculto", !enEdicion());
    st.t = Math.min(st.t, Math.max(0, tiempoTotal() - 0.05));
    ajustarLienzo();
    pintarLinea();
    pintarInspector();
    pintarFacecam();
    irA(st.t, true);
  }

  function cambiarModo(modo) {
    if (modo === st.modo) return;
    if (modo === "edicion" && !hayAnalisis()) return tostada("Todavía no hay análisis: pulsa ▶ Analizar.", true);
    pausar();
    st.tModo[st.modo] = st.t;
    st.modo = modo;
    st.t = st.tModo[modo] || 0;
    if (modo === "edicion" && ["entrada"].includes(st.pestana)) st.pestana = hayProyecto() ? "region" : "momento";
    if (modo === "fuentes" && ["region", "momento"].includes(st.pestana)) st.pestana = "entrada";
    pintarTodo();
  }

  // ------------------------------------------------------------ tiempo de la línea de tiempo
  function tiempoTotal() { return enEdicion() ? (bloques(), st.ed.total) : totalFuentes(); }

  // Bloques de la línea de tiempo de edición: regiones (tipo "r") y tramos excluidos (tipo "x")
  function bloques() {
    if (st.ed.cache) return st.ed.cache;
    const R = st.ed.regiones, T = st.ed.datos?.duracion || totalFuentes(), res = [];
    let x = 0;
    const meter = (tipo, ini, fin, extra) => {
      if (fin - ini <= 0.01) return;
      res.push({ tipo, ini, fin, x0: x, dur: fin - ini, ...extra });
      x += fin - ini;
    };
    if (!hayProyecto()) {
      meter("a", 0, T, {});  // solo el análisis: toda la sesión, sin regiones
    } else if (st.ed.vista === "completo") {
      let hasta = 0;
      R.forEach((r, i) => {
        if (r.inicio > hasta + 0.05) meter("x", hasta, r.inicio, { sig: i });
        meter("r", r.inicio, r.fin, { r, i });
        hasta = Math.max(hasta, r.fin);
      });
      if (T > hasta + 0.05) meter("x", hasta, T, { sig: R.length });
    } else {
      R.forEach((r, i) => meter("r", r.inicio, r.fin, { r, i }));
    }
    st.ed.total = x;
    return (st.ed.cache = res);
  }
  function invalidar() { st.ed.cache = null; }

  function bloqueEn(t) {
    const bs = bloques();
    let a = 0, b = bs.length - 1;
    while (a < b) {
      const m = (a + b + 1) >> 1;
      if (bs[m].x0 <= t) a = m; else b = m - 1;
    }
    return bs[a] || null;
  }

  // Tiempo de la línea de tiempo -> tiempo global de la sesión
  function globalEn(t) {
    if (!enEdicion()) return t;
    const b = bloqueEn(t);
    return b ? limitar(b.ini + (t - b.x0), b.ini, b.fin) : 0;
  }

  // ------------------------------------------------------------ visor
  function ajustarLienzo() {
    const v = st.videos[0];
    if (!v) return;
    const esc = $("#escenario"), lz = $("#lienzo");
    const aw = esc.clientWidth - 24, ah = esc.clientHeight - 24;
    const ar = (v.info.ancho || 16) / (v.info.alto || 9);
    let w = aw, h = aw / ar;
    if (h > ah) { h = ah; w = ah * ar; }
    lz.style.width = `${Math.max(50, w)}px`;
    lz.style.height = `${Math.max(30, h)}px`;
  }

  let temporFoto = null, ultimaFoto = "";
  function pedirFotograma(inmediato = false) {
    clearTimeout(temporFoto);
    const hacer = () => {
      const loc = localizarGlobal(globalEn(st.t));
      if (!loc) return;
      const ancho = Math.min(1920, Math.ceil($("#lienzo").clientWidth * devicePixelRatio / 320) * 320);
      const url = `/api/fotograma?ruta=${encodeURIComponent(loc.v.ruta)}&t=${loc.t.toFixed(1)}&ancho=${ancho}`;
      if (url === ultimaFoto) return;
      ultimaFoto = url;
      $("#cargando").classList.remove("oculto");
      const img = new Image();
      img.onload = () => { if (ultimaFoto === url) { $("#fotograma").src = url; $("#cargando").classList.add("oculto"); } };
      img.onerror = () => { if (ultimaFoto === url) $("#cargando").textContent = "sin fotograma"; };
      $("#cargando").textContent = "cargando…";
      img.src = url;
    };
    inmediato ? hacer() : (temporFoto = setTimeout(hacer, 90));
  }

  function etiquetaVisor() {
    const et = $("#etiqueta-visor");
    if (!enEdicion() || !st.ed.datos) { et.classList.add("oculto"); return; }
    const b = bloqueEn(st.t);
    et.classList.remove("oculto");
    et.classList.toggle("excluido", b?.tipo === "x");
    const mo = momentoEn(globalEn(st.t));
    et.textContent = !b ? "" : b.tipo === "a" ? `${hms(globalEn(st.t))}${mo ? " · " + (mo[5] || mo[2] || "") : ""}`.slice(0, 140)
      : b.tipo === "x" ? `EXCLUIDO · original ${hms(globalEn(st.t))}`
      : `Región ${b.i + 1}/${st.ed.regiones.length} · original ${hms(globalEn(st.t))}`;
    const cx = b && capsVista().find((x) => st.t >= x.t0 && st.t < x.t1);
    if (cx) et.textContent += ` · 📑 ${cx.n + 1}. ${cx.c.titulo}`;
  }

  // Mueve el cabezal. Si se está reproduciendo y lo mueve el usuario, la reproducción sigue desde ahí.
  function irA(t, inmediato = false, porUsuario = false) {
    st.t = limitar(t, 0, Math.max(0, tiempoTotal() - 0.05));
    $("#tc").value = hms(st.t);
    $("#cabezal").style.left = `${st.t * st.pxs}px`;
    etiquetaVisor();
    refrescarMomento();
    if (rep.activo) {
      if (porUsuario) reproducir();
    } else {
      pedirFotograma(inmediato);
    }
    const cuerpo = $("#cuerpo"), x = st.t * st.pxs;
    if (x < cuerpo.scrollLeft || x > cuerpo.scrollLeft + cuerpo.clientWidth - 20) cuerpo.scrollLeft = x - cuerpo.clientWidth / 3;
  }

  // ------------------------------------------------------------ reproducción (vista previa con ffmpeg)
  const rep = { activo: false, plan: [], idx: 0, act: 0 };
  const vids = () => [$("#vid-a"), $("#vid-b")];

  // Trozos a reproducir desde el instante t de la línea de tiempo: cada uno dentro de un solo archivo
  function planDesde(t) {
    const bs = enEdicion() ? bloques() : [{ ini: 0, fin: totalFuentes(), x0: 0, dur: totalFuentes() }];
    const plan = [];
    for (const b of bs) {
      if (b.x0 + b.dur <= t + 0.05) continue;
      const desde = Math.max(t, b.x0);
      let g = b.ini + (desde - b.x0);
      let acc = 0;
      for (const v of st.videos) {
        const vi = acc, vf = acc + v.info.duracion;
        acc = vf;
        let a = Math.max(g, vi);
        const fin = Math.min(b.fin, vf);
        while (fin - a > 0.05) {  // trozos de 5 min como mucho
          const d = Math.min(fin - a, 300);
          plan.push({ ruta: v.ruta, ini: a - vi, dur: d, tg: a, x0: desde + (a - g) });
          a += d;
        }
      }
    }
    return plan;
  }

  function urlTrozo(p) {
    return `/api/previa?ruta=${encodeURIComponent(p.ruta)}&ini=${p.ini.toFixed(3)}&dur=${p.dur.toFixed(3)}&tg=${p.tg.toFixed(3)}`;
  }

  function prepararSiguiente() {
    const sig = rep.plan[rep.idx + 1], v = vids()[1 - rep.act];
    if (sig) { v.src = urlTrozo(sig); v.load(); } else { v.removeAttribute("src"); v.load(); }
  }

  function reproducir() {
    if (!st.videos.length) return;
    pararVideos();
    rep.plan = planDesde(st.t);
    if (!rep.plan.length) return tostada("No hay nada que reproducir desde aquí");
    rep.activo = true; rep.idx = 0; rep.act = 0;
    const v = vids()[0];
    v.src = urlTrozo(rep.plan[0]);
    v.classList.remove("oculto");
    v.play().catch((e) => { tostada("No se pudo reproducir: " + e.message, true); pausar(); });
    prepararSiguiente();
    $("#btn-play").textContent = "⏸";
  }

  function pararVideos() {
    for (const v of vids()) { v.pause(); v.removeAttribute("src"); v.load(); v.classList.add("oculto"); }
  }

  function pausar() {
    if (!rep.activo) return;
    rep.activo = false;
    pararVideos();
    $("#btn-play").textContent = "▶";
    ultimaFoto = "";
    pedirFotograma(true);
  }

  function iniciarReproductor() {
    vids().forEach((v, i) => {
      v.addEventListener("timeupdate", () => {
        if (!rep.activo || rep.act !== i) return;
        const p = rep.plan[rep.idx];
        st.t = limitar(p.x0 + v.currentTime, 0, tiempoTotal());
        $("#tc").value = hms(st.t);
        $("#cabezal").style.left = `${st.t * st.pxs}px`;
        etiquetaVisor();
        refrescarMomento();
        const cuerpo = $("#cuerpo"), x = st.t * st.pxs;
        if (x > cuerpo.scrollLeft + cuerpo.clientWidth - 30) cuerpo.scrollLeft = x - 60;
      });
      v.addEventListener("ended", () => {
        if (!rep.activo || rep.act !== i) return;
        rep.idx++;
        if (rep.idx >= rep.plan.length) { pausar(); return; }
        rep.act = 1 - i;
        const sig = vids()[rep.act];
        v.classList.add("oculto");
        sig.classList.remove("oculto");
        sig.play().catch(() => pausar());
        prepararSiguiente();
      });
      v.addEventListener("error", () => { if (rep.activo && rep.act === i) { tostada("Error al reproducir este trozo", true); pausar(); } });
    });
  }

  // ------------------------------------------------------------ facecam
  const facecam = () => {
    const f = sec("fotogramas").facecam;
    return Array.isArray(f) && f.length === 4 ? f : null;
  };

  function ponerFacecam(f) {
    sec("fotogramas").facecam = f ? f.map(r4) : [];
    marcarSucio();
    pintarFacecam();
    actualizarCamposFacecam();
  }

  function pintarFacecam() {
    const caja = $("#caja-facecam"), f = facecam();
    $("#btn-facecam").classList.toggle("activo", st.marcando);
    $("#lienzo").classList.toggle("marcando", st.marcando);
    caja.classList.toggle("oculto", !f || rep.activo);
    caja.classList.toggle("inactiva", !st.marcando);
    const v = st.videos[0]?.info;
    $("#info-facecam").textContent = st.marcando ? "Arrastra para dibujar la zona · Esc para terminar"
      : f ? `facecam [${f.join(", ")}]` + (v ? ` · ${Math.round(f[2] * v.ancho)}×${Math.round(f[3] * v.alto)} px` : "")
      : "sin facecam";
    if (!f) return;
    Object.assign(caja.style, { left: `${f[0] * 100}%`, top: `${f[1] * 100}%`, width: `${f[2] * 100}%`, height: `${f[3] * 100}%` });
  }

  function modoFacecam(on = !st.marcando) {
    if (!st.videos.length) return tostada("Añade primero un vídeo", true);
    pausar();
    st.marcando = on;
    pintarFacecam();
  }

  function iniciarArrastreFacecam() {
    const lz = $("#lienzo");
    lz.addEventListener("pointerdown", (ev) => {
      if (!st.marcando || ev.button !== 0) return;
      ev.preventDefault();
      const r = lz.getBoundingClientRect();
      const pos = (e) => [limitar((e.clientX - r.left) / r.width, 0, 1), limitar((e.clientY - r.top) / r.height, 0, 1)];
      const [px, py] = pos(ev);
      const f0 = facecam();
      const asa = ev.target.dataset?.h;
      const mover = !asa && ev.target.closest("#caja-facecam") && f0;
      const modo = asa ? "asa" : mover ? "mover" : "nuevo";
      let fijo = null;  // para un asa, la esquina opuesta queda fija
      if (asa) fijo = [asa.includes("w") ? f0[0] + f0[2] : f0[0], asa.includes("n") ? f0[1] + f0[3] : f0[1]];
      if (modo === "nuevo") fijo = [px, py];
      lz.setPointerCapture(ev.pointerId);

      const alMover = (e) => {
        const [x, y] = pos(e);
        if (modo === "mover") {
          sec("fotogramas").facecam = [limitar(f0[0] + x - px, 0, 1 - f0[2]), limitar(f0[1] + y - py, 0, 1 - f0[3]), f0[2], f0[3]].map(r4);
        } else {
          sec("fotogramas").facecam = [Math.min(x, fijo[0]), Math.min(y, fijo[1]), Math.abs(x - fijo[0]), Math.abs(y - fijo[1])].map(r4);
        }
        marcarSucio();
        pintarFacecam();
        actualizarCamposFacecam();
      };
      const alSoltar = () => {
        lz.removeEventListener("pointermove", alMover);
        lz.removeEventListener("pointerup", alSoltar);
        const f = facecam();
        if (f && (f[2] < 0.01 || f[3] < 0.01)) {
          ponerFacecam(f0);  // clic sin arrastrar: no cambia nada
          if (modo === "nuevo" && !f0) tostada("Arrastra para dibujar un rectángulo");
        }
      };
      lz.addEventListener("pointermove", alMover);
      lz.addEventListener("pointerup", alSoltar);
    });
  }

  // ------------------------------------------------------------ línea de tiempo (común)
  function calcularEscala() {
    const ancho = $("#cuerpo").clientWidth - 10, T = Math.max(tiempoTotal(), 1);
    const min = ancho / T, max = 60;  // 60 px por segundo como máximo
    st.pxs = min >= max ? min : min * Math.pow(max / min, st.zoom / 100);
  }

  function pasoRegla() {
    return [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600].find((p) => p * st.pxs >= 80) || 7200;
  }

  function pintarLinea() {
    calcularEscala();
    if (enEdicion()) pintarEdicion(); else pintarFuentes();
    $("#cabezal").style.left = `${st.t * st.pxs}px`;
    $("#tc").value = hms(st.t);
    const T = tiempoTotal();
    $("#duracion-total").textContent = !st.videos.length ? ""
      : enEdicion() && !hayProyecto() ? `Análisis de ${hms(T)} · sin cortes todavía: escribe el prompt y pulsa ▶ Analizar`
      : enEdicion() ? `Montaje ${hms(duracionMontaje())} de ${hms(st.ed.datos?.duracion || totalFuentes())} · ${st.ed.regiones.length} regiones`
      : `Sesión ${hms(T)} · ${st.videos.length} vídeo(s)`;
  }

  // ------------------------------------------------------------ modo Fuentes
  function pintarFuentes() {
    const T = totalFuentes(), ancho = Math.max($("#cuerpo").clientWidth - 10, T * st.pxs);
    const cab = $("#cabeceras"), filas = $("#filas"), regla = $("#regla");
    cab.innerHTML = ""; filas.innerHTML = ""; regla.innerHTML = "";
    regla.style.width = filas.style.width = `${ancho}px`;

    const paso = pasoRegla();
    for (let s = 0; s <= T; s += paso) regla.append(el("div", { class: "marca-t", style: `left:${s * st.pxs}px` }, hms(s)));

    cab.append(el("div", { class: "cabecera v" }, el("b", {}, "V1 · Vídeo"),
      el("span", { class: "tenue" }, st.videos.length > 1 ? "sesión continua" : "gameplay + facecam")));
    const filaV = el("div", { class: "fila v" });
    let acc = 0;
    st.videos.forEach((v, i) => {
      const w = v.info.duracion * st.pxs;
      const minis = el("div", { class: "miniaturas" });
      const n = Math.max(1, Math.min(16, Math.round(w / 110)));
      for (let k = 0; k < n; k++) {
        const t = ((k + 0.5) / n) * v.info.duracion;
        minis.append(el("img", { loading: "lazy", src: `/api/fotograma?ruta=${encodeURIComponent(v.ruta)}&t=${t.toFixed(1)}&ancho=160` }));
      }
      const ops = el("div", { class: "ops" },
        i > 0 ? el("button", { title: "Mover antes", onclick: (e) => { e.stopPropagation(); moverVideo(i, -1); } }, "◀") : null,
        i < st.videos.length - 1 ? el("button", { title: "Mover después", onclick: (e) => { e.stopPropagation(); moverVideo(i, 1); } }, "▶") : null,
        el("button", { title: "Quitar", onclick: (e) => { e.stopPropagation(); quitarVideo(i); } }, "✕"));
      filaV.append(el("div", {
        class: "clip video" + (st.sel === i ? " sel" : ""), style: `left:${acc * st.pxs}px;width:${Math.max(4, w - 2)}px`,
        title: `${v.ruta}\n${hms(v.info.duracion)} · ${v.info.ancho}×${v.info.alto}`,
        onclick: () => { st.sel = i; st.pestana = "entrada"; pintarLinea(); pintarInspector(); },
      }, minis, el("span", { class: "nombre" }, `${i + 1}. ${v.info.nombre}`), ops));
      acc += v.info.duracion;
    });
    filas.append(filaV);

    const ent = sec("entrada");
    const audios = st.videos[0]?.info.audios ?? [];
    audios.forEach((a) => {
      const fuente = `pista:${a.n}`;
      const esMic = ent.micro === fuente, esJue = ent.juego === fuente;
      cab.append(el("div", { class: "cabecera" },
        el("b", { title: a.titulo }, `A${a.n + 1} · ${a.titulo || "pista " + a.n}`),
        el("div", { class: "botones" },
          el("span", { class: "chip micro" + (esMic ? " on" : ""), title: "Usar como micro", onclick: () => asignar("micro", fuente) }, "MICRO"),
          el("span", { class: "chip juego" + (esJue ? " on" : ""), title: "Usar como audio del juego", onclick: () => asignar("juego", fuente) }, "JUEGO"),
          el("button", { title: "Escuchar 8 s desde el cabezal", onclick: (e) => escuchar(e.target, null, a.n) }, "🔊"))));
      const fila = el("div", { class: "fila" });
      let acc2 = 0;
      for (const v of st.videos) {
        fila.append(el("div", { class: "clip audio" + (esMic ? " micro" : esJue ? " juego" : ""), style: `left:${acc2 * st.pxs}px;width:${Math.max(4, v.info.duracion * st.pxs - 2)}px` },
          el("span", { class: "nombre" }, `${a.codec} · ${a.canales ?? "?"} can.${esMic ? " · MICRO" : esJue ? " · JUEGO" : ""}`)));
        acc2 += v.info.duracion;
      }
      filas.append(fila);
    });

    for (const k of ["micro", "juego"]) {
      const fuente = ent[k];
      if (!fuente || String(fuente).startsWith("pista:")) continue;
      const info = st.externos[fuente];
      cab.append(el("div", { class: "cabecera" }, el("b", { title: fuente }, `${k.toUpperCase()} · ${nombre(fuente)}`),
        el("div", { class: "botones" },
          el("button", { onclick: (e) => escuchar(e.target, fuente, 0) }, "🔊"),
          el("button", { title: "Volver a una pista del vídeo", onclick: () => asignar(k, "pista:0") }, "✕"))));
      const dur = info?.duracion ?? T;
      filas.append(el("div", { class: "fila" }, el("div", { class: "clip audio externo", style: `left:0;width:${Math.max(4, dur * st.pxs - 2)}px` },
        el("span", { class: "nombre" }, info ? `${k} · archivo externo · ${hms(dur)}` : "⚠ no se puede leer el archivo"))));
    }
  }

  // ------------------------------------------------------------ modo Edición: dibujo
  const altoEdicion = () => Y_PISTAS + ALTO.v + 2 * ALTO.a + ALTO.d;
  const duracionMontaje = () => st.ed.regiones.reduce((a, r) => a + (r.fin - r.inicio), 0);
  const colorGrupo = (g) => g == null ? "hsl(200 35% 38%)" : `hsl(${(g * 47) % 360} 42% 36%)`;

  function pintarEdicion() {
    const bs = bloques();
    const ancho = Math.max($("#cuerpo").clientWidth - 2, st.ed.total * st.pxs);
    const alto = altoEdicion();
    const caja = $("#ed-ancho");
    caja.style.width = `${ancho}px`;
    caja.style.height = `${alto}px`;

    const ent = sec("entrada");
    const cab = $("#cabeceras");
    cab.innerHTML = "";
    const infoCap = !st.cap.lista.length || !capVisibles() ? "C = nuevo" : capBase() === "montaje" ? "del montaje" : "del vídeo completo";
    cab.append(
      el("div", { class: "cabecera c" }, el("b", {}, "📑 Capítulos"), el("span", { class: "tenue" }, infoCap)),
      el("div", { class: "cabecera v" }, el("b", {}, "V1 · Vídeo"), el("span", { class: "tenue" }, "arrastra bordes y regiones")),
      el("div", { class: "cabecera" }, el("b", {}, "🎙 Micro"), el("span", { class: "tenue" }, `${ent.micro ?? ""} · barras = frases`)),
      el("div", { class: "cabecera" }, el("b", {}, "🎮 Juego"), el("span", { class: "tenue" }, `${ent.juego ?? ""} · naranja = acción`)),
      el("div", { class: "cabecera d" }, el("b", {}, "📝 Qué pasa"), el("span", { class: "tenue" }, `análisis cada ${sec("diario").bloque_s ?? 30} s`)));
    if (!hayProyecto()) $("#cabeceras .cabecera.v .tenue").textContent = "análisis (sin cortes)";

    const capa = $("#ed-bloques");
    capa.innerHTML = "";
    let grupoAnterior = Symbol();
    for (const b of bs) {
      const left = b.x0 * st.pxs, w = Math.max(2, b.dur * st.pxs);
      if (b.tipo === "a") {  // solo análisis: miniaturas de la sesión, sin regiones que editar
        const minis = el("div", { class: "miniaturas" });
        const nm = Math.max(1, Math.min(80, Math.round(w / 110)));
        for (let k = 0; k < nm; k++) {
          const loc = localizarGlobal(b.ini + ((k + 0.5) / nm) * b.dur);
          if (loc) minis.append(el("img", { loading: "lazy", src: `/api/fotograma?ruta=${encodeURIComponent(loc.v.ruta)}&t=${loc.t.toFixed(1)}&ancho=160` }));
        }
        capa.append(el("div", { class: "fondo-a", style: `left:${left}px;top:${Y_PISTAS}px;width:${w}px;height:${ALTO.v}px` }, minis));
        continue;
      }
      if (b.tipo === "x") {
        capa.append(el("div", {
          class: "hueco-x", style: `left:${left}px;top:${Y_PISTAS}px;width:${w}px;height:${alto - Y_PISTAS}px`,
          title: `Excluido: ${hms(b.dur)} (original ${hms(b.ini)} – ${hms(b.fin)})`,
        }, w > 60 ? el("button", { class: "incluir", "data-incluir": "1" }, "+ incluir") : null));
        continue;
      }
      const r = b.r;
      const titulo = r.grupo !== grupoAnterior && r.descripcion ? r.descripcion : "";
      grupoAnterior = r.grupo;
      const v = el("div", { class: "reg-v", style: `--c:${colorGrupo(r.grupo)}` });
      if (!st.ed.arrastre && w >= 90) {
        const minis = el("div", { class: "miniaturas" });
        const n = Math.min(6, Math.floor(w / 110)) || 1;
        for (let k = 0; k < n; k++) {
          const loc = localizarGlobal(r.inicio + ((k + 0.5) / n) * (r.fin - r.inicio));
          if (loc) minis.append(el("img", { loading: "lazy", src: `/api/fotograma?ruta=${encodeURIComponent(loc.v.ruta)}&t=${loc.t.toFixed(1)}&ancho=160` }));
        }
        v.append(minis);
      }
      v.append(el("div", { class: "nombre" }, el("b", {}, String(b.i + 1)), titulo));
      const asaI = el("i", { class: "asa asa-i" + (cortaFrase(r.inicio) ? " corta" : ""), "data-lado": "i" });
      const asaF = el("i", { class: "asa asa-f" + (cortaFrase(r.fin) ? " corta" : ""), "data-lado": "f" });
      capa.append(el("div", {
        class: "reg" + (st.ed.sel === r.id ? " sel" : ""), "data-id": r.id,
        style: `left:${left}px;top:${Y_PISTAS}px;width:${w}px;height:${alto - Y_PISTAS}px`,
        title: `${b.i + 1}. ${r.descripcion || "Región"}\nOriginal ${hmsd(r.inicio)} – ${hmsd(r.fin)} (${(r.fin - r.inicio).toFixed(1)} s)` +
          (r.motivo ? `\n↳ ${r.motivo}` : ""),
      }, v, asaI, asaF));
    }
    const T = totalBase();
    for (const x of capsVista()) {
      const left = x.t0 * st.pxs, w = Math.max(2, (x.t1 - x.t0) * st.pxs);
      capa.append(el("div", {
        class: "cap" + (st.cap.sel === x.c.id ? " sel" : ""), "data-cap": x.c.id,
        style: `left:${left}px;width:${w}px;top:${ALTO.regla}px;height:${ALTO.c}px;--c:${colorCapitulo(x.n)}`,
        title: `${x.n + 1}. ${marcaYT(x.b0, T)} – ${marcaYT(x.b1, T)}  ${x.c.titulo}${x.c.resumen ? "\n" + x.c.resumen : ""}` +
          "\nClic: ir al capítulo · doble clic: cambiar el título" + (x.n ? " · arrastra el borde izquierdo para mover su inicio" : ""),
      }, el("span", { class: "cap-txt" }, el("b", {}, marcaYT(x.b0, T)), " ", x.c.titulo || "Sin título"),
      x.n > 0 ? el("i", { class: "asa-cap" }) : null));
    }
    dibujarCanvas();
  }

  // Patrón rayado para lo excluido
  let rayado = null;
  function patronRayado(ctx) {
    if (rayado) return rayado;
    const c = document.createElement("canvas");
    c.width = c.height = 10;
    const x = c.getContext("2d");
    x.fillStyle = "#2a1517"; x.fillRect(0, 0, 10, 10);
    x.strokeStyle = "#6b2a2e"; x.lineWidth = 2;
    x.beginPath(); x.moveTo(0, 10); x.lineTo(10, 0); x.moveTo(-5, 5); x.lineTo(5, -5); x.moveTo(5, 15); x.lineTo(15, 5); x.stroke();
    return (rayado = ctx.createPattern(c, "repeat"));
  }

  let pendienteCanvas = false;
  function dibujarCanvasLuego() {
    if (pendienteCanvas) return;
    pendienteCanvas = true;
    requestAnimationFrame(() => { pendienteCanvas = false; if (enEdicion()) dibujarCanvas(); });
  }

  function dibujarCanvas() {
    const cv = $("#ed-canvas"), cuerpo = $("#cuerpo");
    const W = cuerpo.clientWidth, H = altoEdicion(), dpr = devicePixelRatio || 1;
    if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) {
      cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
      cv.style.width = `${W}px`; cv.style.height = `${H}px`;
    }
    const ctx = cv.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const sl = cuerpo.scrollLeft, pxs = st.pxs, t0 = sl / pxs, t1 = (sl + W) / pxs;
    const yV = Y_PISTAS, yM = yV + ALTO.v, yJ = yM + ALTO.a, yD = yJ + ALTO.a;

    // Regla (tiempo del montaje)
    ctx.fillStyle = "#1f2026"; ctx.fillRect(0, 0, W, ALTO.regla);
    ctx.fillStyle = "#8b8e9a"; ctx.font = "10px Segoe UI, sans-serif"; ctx.strokeStyle = "#444";
    const paso = pasoRegla();
    for (let s = Math.floor(t0 / paso) * paso; s <= t1; s += paso) {
      const x = s * pxs - sl + 0.5;
      ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, ALTO.regla); ctx.stroke();
      ctx.fillText(hms(s), x + 3, 14);
    }
    // Carril de los capítulos (los capítulos son elementos encima del canvas)
    ctx.fillStyle = "#1b1c22"; ctx.fillRect(0, ALTO.regla, W, ALTO.c);
    if (!capsVista().length) {
      ctx.fillStyle = "#6b6e7a"; ctx.font = "11px Segoe UI, sans-serif";
      ctx.fillText(st.cap.lista.length ? "Estos capítulos son de un montaje: crea el proyecto de edición para verlos"
        : "Sin capítulos · pestaña Capítulos → ✨ Generar, o C para añadir uno en el cabezal", 8, ALTO.regla + 19);
    }
    // Separadores de pistas
    ctx.fillStyle = "#2a2c34";
    [yV, yM, yJ, yD, H - 1].forEach((y) => ctx.fillRect(0, y - 1, W, 1));

    const au = st.ed.datos?.audio || {};
    const mic = au.micro_db || [], jue = au.juego_db || [], exc = au.juego_exceso_db || [];
    const umbral = st.ed.datos?.umbral_accion ?? 20;
    const frases = st.ed.datos?.frases || [];
    const norm = (db) => limitar((db + 60) / 55, 0, 1);

    for (const b of bloques()) {
      if (b.x0 + b.dur < t0 || b.x0 > t1) continue;
      const xa = Math.max(0, b.x0 * pxs - sl), xb = Math.min(W, (b.x0 + b.dur) * pxs - sl);
      if (xb - xa < 0.5) continue;
      const excluido = b.tipo === "x";
      // Fondos
      if (excluido) {
        ctx.fillStyle = patronRayado(ctx);
        ctx.fillRect(xa, yV, xb - xa, H - yV);
      } else {
        ctx.fillStyle = "rgba(46,158,107,.10)"; ctx.fillRect(xa, yM, xb - xa, ALTO.a - 1);
        ctx.fillStyle = "rgba(184,134,46,.10)"; ctx.fillRect(xa, yJ, xb - xa, ALTO.a - 1);
      }
      ctx.globalAlpha = excluido ? 0.45 : 1;
      // Barras de volumen (agrupando los segundos que caen en cada píxel)
      for (let x = Math.floor(xa); x < xb; x += 1) {
        const s0 = b.ini + ((x + sl) / pxs - b.x0), s1 = s0 + 1 / pxs;
        let vm = -100, vj = -100, ac = false;
        for (let s = Math.floor(s0); s <= Math.floor(s1) && s < mic.length; s++) {
          if (s < 0) continue;
          vm = Math.max(vm, mic[s]); vj = Math.max(vj, jue[s] ?? -100);
          if ((exc[s] ?? 0) >= umbral) ac = true;
        }
        const hm = norm(vm) * (ALTO.a - 8), hj = norm(vj) * (ALTO.a - 8);
        if (hm > 0.5) { ctx.fillStyle = "#3fbf85"; ctx.fillRect(x, yM + ALTO.a - 3 - hm, 1, hm); }
        if (ac) { ctx.fillStyle = "rgba(255,140,40,.55)"; ctx.fillRect(x, yJ + 2, 1, ALTO.a - 5); }
        if (hj > 0.5) { ctx.fillStyle = ac ? "#ffb15c" : "#c99a45"; ctx.fillRect(x, yJ + ALTO.a - 3 - hj, 1, hj); }
      }
      // Frases del jugador: barras arriba de la pista del micro
      ctx.fillStyle = "#cfe9ff";
      for (const f of frases) {
        if (f[1] < b.ini || f[0] > b.fin) continue;
        const fa = Math.max(f[0], b.ini), fb = Math.min(f[1], b.fin);
        const xa2 = (b.x0 + fa - b.ini) * pxs - sl, xb2 = (b.x0 + fb - b.ini) * pxs - sl;
        if (xb2 < 0 || xa2 > W) continue;
        ctx.fillRect(xa2, yM + 3, Math.max(1, xb2 - xa2), 4);
      }
      dibujarDiario(ctx, b, yD, sl, pxs, W, excluido);
      ctx.globalAlpha = 1;
      if (excluido && xb - xa > 26) {
        ctx.fillStyle = "#ff8a8a"; ctx.font = "bold 11px Segoe UI, sans-serif";
        ctx.fillText("X", (xa + xb) / 2 - 3, yV + ALTO.v / 2 + 4);
      }
    }
  }

  // ------------------------------------------------------------ análisis: «qué pasa» en cada momento (diario)
  // Cada entrada del diario: [ini, fin, situacion, interes, accion_s, visto, dicho, texto_pantalla]
  const COLOR_SIT = { combate: "#b5452f", jefe: "#b5452f", muerte: "#8e2f4f", victoria: "#2f8e5a", exploracion: "#2f5f8e",
    menu: "#4a4d57", carga: "#4a4d57", inventario: "#6b5a2f", construccion: "#5a6b2f", dialogo: "#5a3f8e", cinematica: "#5a3f8e" };

  function dibujarDiario(ctx, b, y, sl, pxs, W, excluido) {
    const di = st.ed.datos?.diario || [];
    ctx.save();
    ctx.globalAlpha = excluido ? 0.4 : 1;
    ctx.font = "10px Segoe UI, sans-serif";
    for (const d of di) {
      if (d[1] <= b.ini || d[0] >= b.fin) continue;
      const xa = (b.x0 + Math.max(d[0], b.ini) - b.ini) * pxs - sl, xb = (b.x0 + Math.min(d[1], b.fin) - b.ini) * pxs - sl;
      if (xb < 0 || xa > W) continue;
      const w = Math.max(1, xb - xa - 1);
      ctx.fillStyle = COLOR_SIT[d[2]] || "#3a3d48";
      ctx.fillRect(xa, y + 2, w, ALTO.d - 5);
      // barra naranja = proporción del bloque con acción en el audio del juego; puntos = interés (1-5)
      const acc = Math.min(1, ((d[4] || 0) / Math.max(1, d[1] - d[0])) * 3);
      if (acc > 0) { ctx.fillStyle = "rgba(255,140,40,.9)"; ctx.fillRect(xa, y + ALTO.d - 7, w * acc, 3); }
      if (w > 30) {
        ctx.fillStyle = "rgba(255,255,255,.75)";
        for (let k = 0; k < (d[3] || 1); k++) ctx.fillRect(xa + 3 + k * 5, y + 5, 3, 3);
      }
      if (w > 40) {
        ctx.save();
        ctx.beginPath(); ctx.rect(xa, y, w - 2, ALTO.d); ctx.clip();
        ctx.fillStyle = "#e8e8ee";
        ctx.fillText(d[5] || d[2] || "", xa + 3, y + 21);
        if (d[6]) { ctx.fillStyle = "#bfe3ff"; ctx.fillText(`«${d[6]}»`, xa + 3, y + 34); }
        ctx.restore();
      }
    }
    ctx.restore();
  }

  function momentoEn(g) {
    const di = st.ed.datos?.diario || [];
    let a = 0, b = di.length - 1;
    while (a <= b) {
      const m = (a + b) >> 1;
      if (di[m][1] <= g) a = m + 1; else if (di[m][0] > g) b = m - 1; else return di[m];
    }
    return null;
  }

  // La pestaña «Momento» sigue al cabezal
  function refrescarMomento() {
    if (st.pestana !== "momento" || !enEdicion()) return;
    if (momentoEn(globalEn(st.t)) !== st.momentoPintado) pintarInspector();
  }

  function panelMomento(p) {
    const m = momentoEn(globalEn(st.t));
    st.momentoPintado = m;
    if (!hayProyecto()) add(p, el("div", { class: "tarjeta" }, el("b", {}, "Análisis listo, sin cortes todavía"),
      el("div", { class: "tenue", style: "margin-top:4px" }, "Escribe en la pestaña Prompt lo que quieres sacar de la partida y pulsa ▶ Analizar: " +
        "la IA elige los momentos a partir de este análisis, sin volver a mirar los vídeos.")));
    if (!m) { add(p, el("p", { class: "tenue" }, "Sin análisis en este punto.")); return; }
    const dur = m[1] - m[0], interes = Math.max(1, Math.min(5, m[3] || 1));
    add(p, el("h3", {}, `Momento ${hms(m[0])} – ${hms(m[1])}`),
      el("div", { class: "dato" }, el("span", {}, "Situación"), el("span", {}, m[2] || "?")),
      el("div", { class: "dato" }, el("span", {}, "Interés (visión)"), el("span", {}, "●".repeat(interes) + "○".repeat(5 - interes))),
      el("div", { class: "dato" }, el("span", {}, "Acción en el audio del juego"), el("span", {}, `${m[4]} s de ${Math.round(dur)} s`)),
      m[8] ? el("div", { class: "dato" }, el("span", {}, "Se oye"), el("span", {}, m[8])) : null,
      el("h3", {}, "Lo que se ve"), el("div", { class: "ayuda" }, m[5] || "—"),
      m[7] ? el("div", { class: "ayuda" }, "En pantalla: " + m[7]) : null,
      el("h3", {}, "Lo que dices"), el("div", { class: "ayuda" }, m[6] ? `«${m[6]}»` : "—"));
  }


  // ------------------------------------------------------------ modo Edición: frases
  function fraseEn(g) {
    const fr = st.ed.datos?.frases || [];
    let a = 0, b = fr.length - 1, i = -1;
    while (a <= b) {
      const m = (a + b) >> 1;
      if (fr[m][0] <= g) { i = m; a = m + 1; } else b = m - 1;
    }
    return i >= 0 && fr[i][1] >= g ? fr[i] : null;
  }
  // ¿Un corte en g partiría una frase? (con un pequeño margen)
  const cortaFrase = (g) => { const f = fraseEn(g); return !!f && g > f[0] + 0.05 && g < f[1] - 0.05; };

  // ------------------------------------------------------------ capítulos (los de YouTube: no cortan nada)
  // Cada capítulo guarda su INICIO en tiempo original de la sesión y se muestra en el tiempo de su «base»: el montaje
  // (lo que se sube) o el vídeo completo. Si se retoca el montaje, siguen a su contenido. Igual que editor/capitulos.py.
  const capBase = () => st.cap.base || (hayProyecto() ? "montaje" : "sesion");
  const capVisibles = () => !!st.ed.datos && (capBase() === "sesion" || hayProyecto());
  const colorCapitulo = (n) => `hsl(${(n * 67 + 215) % 360} 42% 33%)`;
  function montajeDeGlobal(g) {
    let acc = 0, sig = null;
    for (const r of st.ed.regiones) {
      if (g >= r.inicio - 1e-3 && g < r.fin) return acc + Math.max(0, g - r.inicio);
      if (r.inicio >= g && (!sig || r.inicio < sig[0])) sig = [r.inicio, acc];
      acc += r.fin - r.inicio;
    }
    return sig ? sig[1] : acc;
  }
  function globalDeMontaje(m) {
    let acc = 0;
    for (const r of st.ed.regiones) {
      const d = r.fin - r.inicio;
      if (m < acc + d) return r.inicio + Math.max(0, m - acc);
      acc += d;
    }
    return st.ed.regiones.at(-1)?.fin ?? 0;
  }
  const baseDeGlobal = (g) => (capBase() === "montaje" ? montajeDeGlobal(g) : g);
  const globalDeBase = (b) => (capBase() === "montaje" ? globalDeMontaje(b) : b);
  const totalBase = () => (capBase() === "montaje" ? duracionMontaje() : st.ed.datos?.duracion || totalFuentes());

  // Tiempo original -> tiempo de la línea de tiempo (si no se ve en la vista actual, lo siguiente que se ve)
  function tDeGlobal(g) {
    let sig = null;
    for (const b of bloques()) {
      if (g >= b.ini && g < b.fin) return b.x0 + (g - b.ini);
      if (b.ini >= g && (!sig || b.ini < sig.ini)) sig = b;
    }
    return sig ? sig.x0 : st.ed.total;
  }
  const tDeBase = (b) => (capBase() === "montaje" && st.ed.vista === "edicion" ? b : tDeGlobal(globalDeBase(b)));

  // Los capítulos en orden, con su inicio/fin en su base (b0, b1) y en la línea de tiempo (t0, t1)
  function capsVista() {
    if (!capVisibles() || !st.cap.lista.length) return [];
    bloques();
    const L = st.cap.lista.map((c) => ({ c, b0: baseDeGlobal(c.inicio) })).sort((a, b) => a.b0 - b.b0);
    L[0].b0 = 0;  // YouTube: el primero empieza en 00:00
    const T = totalBase(), fin = capBase() === "montaje" ? tDeBase(T) : st.ed.total;
    L.forEach((x, i) => { x.n = i; x.b1 = i + 1 < L.length ? L[i + 1].b0 : T; x.t0 = tDeBase(x.b0); });
    L.forEach((x, i) => { x.t1 = i + 1 < L.length ? L[i + 1].t0 : fin; });
    return L;
  }

  // Formato de YouTube: MM:SS si el vídeo dura menos de una hora; si no, H:MM:SS
  function marcaYT(s, total) {
    s = Math.max(0, Math.floor(s));
    const p2 = (n) => String(n).padStart(2, "0");
    return total >= 3600 ? `${Math.floor(s / 3600)}:${p2(Math.floor(s % 3600 / 60))}:${p2(s % 60)}` : `${p2(Math.floor(s / 60))}:${p2(s % 60)}`;
  }
  const textoCapitulos = () => { const T = totalBase(); return capsVista().map((x) => `${marcaYT(x.b0, T)} - ${x.c.titulo.trim() || "Sin título"}`).join("\n"); };
  const durTxt = (d) => d >= 60 ? `${Math.floor(d / 60)} min ${Math.round(d % 60)} s` : `${Math.round(d)} s`;

  function trasCambioCap(repintarInspector = true) {
    marcarCapSucio();
    pintarLinea();
    if (repintarInspector) pintarInspector();
    etiquetaVisor();
  }

  function enfocarTituloCapitulo(id) {
    const inp = document.querySelector(`.cap-fila[data-id="${id}"] .cap-titulo`);
    if (inp) { inp.focus(); inp.select(); inp.scrollIntoView({ block: "nearest" }); }
  }

  function seleccionarCapitulo(id, irAlInicio = false) {
    const doble = st.cap.clic?.id === id && Date.now() - st.cap.clic.t < 450;
    st.cap.clic = { id, t: Date.now() };
    if (!enEdicion()) cambiarModo("edicion");
    st.cap.sel = id;
    st.pestana = "capitulos";
    pintarLinea();
    pintarInspector();
    const x = capsVista().find((v) => v.c.id === id);
    if (x && irAlInicio) irA(x.t0, true, true);
    if (doble) enfocarTituloCapitulo(id);
    else document.querySelector(`.cap-fila[data-id="${id}"]`)?.scrollIntoView({ block: "nearest" });
  }

  function anadirCapitulo() {
    if (!enEdicion() || !capVisibles()) return tostada("Los capítulos se añaden en el modo Edición", true);
    if (!st.cap.base) st.cap.base = capBase();
    const g = globalEn(st.t), b = baseDeGlobal(g);
    if (capsVista().some((x) => Math.abs(x.b0 - b) < 1)) return tostada("Ya empieza un capítulo aquí");
    guardarHistoria();
    const c = { id: nuevoId(), inicio: st.cap.lista.length ? g : globalDeBase(0), titulo: "Nuevo capítulo", resumen: "" };
    st.cap.lista.push(c);
    st.cap.sel = c.id;
    st.pestana = "capitulos";
    trasCambioCap();
    enfocarTituloCapitulo(c.id);
  }

  function quitarCapitulo(id = st.cap.sel) {
    const i = st.cap.lista.findIndex((c) => c.id === id);
    if (i < 0) return tostada("Selecciona primero un capítulo");
    guardarHistoria();
    st.cap.lista.splice(i, 1);
    st.cap.sel = null;
    trasCambioCap();
    tostada("Capítulo quitado: su tramo pasa al capítulo anterior");
  }

  // Mueve el inicio de un capítulo (tiempo de su base): el final del anterior se mueve con él
  function moverInicioCapitulo(id, b) {
    const L = capsVista(), k = L.findIndex((x) => x.c.id === id);
    if (k < 0) return;
    if (k === 0) { pintarInspector(); return tostada("El primer capítulo empieza siempre en 00:00 (YouTube lo exige)"); }
    guardarHistoria();
    L[k].c.inicio = globalDeBase(limitar(b, L[k - 1].b0 + 1, L[k].b1 - 1));
    trasCambioCap();
  }
  function moverFinCapitulo(id, b) {  // el final de un capítulo es el inicio del siguiente
    const L = capsVista(), k = L.findIndex((x) => x.c.id === id);
    if (k < 0 || k === L.length - 1) { pintarInspector(); return tostada("El último capítulo acaba con el vídeo"); }
    moverInicioCapitulo(L[k + 1].c.id, b);
  }

  // Arrastrar el borde izquierdo de un capítulo: se pega a los cortes entre regiones y a los silencios entre frases
  function arrastrarCapitulo(ev, id) {
    const L = capsVista(), k = L.findIndex((x) => x.c.id === id);
    if (k <= 0) return;
    const c = L[k].c, x0 = ev.clientX, t0 = L[k].t0, ini0 = c.inicio, T = totalBase();
    const bMin = L[k - 1].b0 + 1, bMax = L[k].b1 - 1;
    const puntos = bloques().filter((b) => b.tipo === "r").map((b) => b.x0);
    for (const f of st.ed.datos.frases || []) puntos.push(tDeGlobal(f[2]));
    guardarHistoria();
    st.cap.sel = id;
    let cambiado = false;
    const mover = (e) => {
      let t = t0 + (e.clientX - x0) / st.pxs;
      if (!e.altKey) {
        const radio = 8 / st.pxs;
        let mejor = null;
        for (const p of puntos) if (Math.abs(p - t) <= radio && (mejor === null || Math.abs(p - t) < Math.abs(mejor - t))) mejor = p;
        if (mejor !== null) t = mejor;
      }
      const b = limitar(baseDeGlobal(globalEn(t)), bMin, bMax);
      c.inicio = globalDeBase(b);
      cambiado = cambiado || c.inicio !== ini0;
      pintarLinea();
      tip(e, `Capítulo ${k + 1} empieza en ${marcaYT(b, T)} · ${c.titulo}\nAlt: sin pegar a cortes ni frases`);
    };
    const soltar = () => {
      removeEventListener("pointermove", mover);
      removeEventListener("pointerup", soltar);
      tip(null);
      if (!cambiado) { st.ed.hist.pop(); pintarLinea(); pintarInspector(); return; }
      trasCambioCap();
    };
    addEventListener("pointermove", mover);
    addEventListener("pointerup", soltar);
  }

  // ------------------------------------------------------------ modo Edición: cambios
  // La historia (deshacer/rehacer) guarda a la vez las regiones del montaje y los capítulos
  const instantanea = () => JSON.stringify({ r: st.ed.regiones, c: st.cap.lista });
  function guardarHistoria() {
    st.ed.hist.push(instantanea());
    if (st.ed.hist.length > 200) st.ed.hist.shift();
    st.ed.fut = [];
  }
  function restaurarInstantanea(txt) {
    const a = JSON.parse(instantanea()), d = JSON.parse(txt);
    st.ed.regiones = d.r;
    st.cap.lista = d.c;
    if (JSON.stringify(a.r) !== JSON.stringify(d.r)) marcarEdSucio();
    if (JSON.stringify(a.c) !== JSON.stringify(d.c)) marcarCapSucio();
  }
  function deshacer() {
    if (!st.ed.hist.length) return tostada("Nada que deshacer");
    st.ed.fut.push(instantanea());
    restaurarInstantanea(st.ed.hist.pop());
    trasCambio(true, false);
  }
  function rehacer() {
    if (!st.ed.fut.length) return tostada("Nada que rehacer");
    st.ed.hist.push(instantanea());
    restaurarInstantanea(st.ed.fut.pop());
    trasCambio(true, false);
  }
  function trasCambio(repintarInspector = true, marcar = true) {
    invalidar();
    if (marcar) marcarEdSucio();
    if (rep.activo) pausar();
    pintarLinea();
    if (repintarInspector) pintarInspector();
    irA(st.t);
  }

  const regionSel = () => st.ed.regiones.find((r) => r.id === st.ed.sel) || null;
  const nuevoId = () => "U" + Date.now().toString(36) + Math.floor(Math.random() * 1e4);

  function seleccionar(id) {
    st.ed.sel = id;
    document.querySelectorAll(".reg").forEach((d) => d.classList.toggle("sel", d.dataset.id === id));
    if (st.pestana !== "region") st.pestana = "region";
    pintarInspector();
  }

  function quitarRegion(id = st.ed.sel) {
    const i = st.ed.regiones.findIndex((r) => r.id === id);
    if (i < 0) return tostada("Selecciona primero una región");
    guardarHistoria();
    st.ed.regiones.splice(i, 1);
    st.ed.sel = st.ed.regiones[Math.min(i, st.ed.regiones.length - 1)]?.id ?? null;
    trasCambio();
  }

  function cortarEnCabezal() {
    const b = bloqueEn(st.t);
    if (!b || b.tipo !== "r") return tostada("Pon el cabezal dentro de una región para cortarla");
    const g = globalEn(st.t), r = b.r;
    if (g - r.inicio < 0.3 || r.fin - g < 0.3) return tostada("Demasiado cerca del borde de la región");
    guardarHistoria();
    const segunda = { ...structuredClone(r), id: nuevoId(), inicio: g };
    r.fin = g;
    st.ed.regiones.splice(b.i + 1, 0, segunda);
    st.ed.sel = segunda.id;
    trasCambio();
    tostada(cortaFrase(g) ? "Cortada. Ojo: el corte cae a mitad de una frase." : "Región cortada en dos", cortaFrase(g));
  }

  function moverRegion(id, d) {
    const i = st.ed.regiones.findIndex((r) => r.id === id), j = i + d;
    if (i < 0 || j < 0 || j >= st.ed.regiones.length) return;
    guardarHistoria();
    const [r] = st.ed.regiones.splice(i, 1);
    st.ed.regiones.splice(j, 0, r);
    trasCambio();
  }

  function incluirHueco(b) {
    guardarHistoria();
    const r = { id: nuevoId(), inicio: b.ini, fin: b.fin, grupo: null, descripcion: "Añadido a mano", motivo: "" };
    st.ed.regiones.splice(b.sig, 0, r);
    st.ed.sel = r.id;
    trasCambio();
  }

  // Ajusta el borde de la región seleccionada al cabezal ([ = inicio, ] = fin)
  function bordeAlCabezal(lado) {
    const r = regionSel();
    if (!r) return tostada("Selecciona primero una región");
    const b = bloqueEn(st.t), g = globalEn(st.t);
    if (!b || (b.tipo === "r" && b.r !== r)) return tostada("El cabezal está en otra región");
    const { minIni, maxFin } = limitesRegion(r);
    if (lado === "i") {
      if (g >= r.fin - 0.3) return tostada("El inicio tiene que quedar antes del final");
      if (g < minIni) return tostada("Se solaparía con la región anterior", true);
      guardarHistoria(); r.inicio = g;
    } else {
      if (g <= r.inicio + 0.3) return tostada("El final tiene que quedar después del inicio");
      if (g > maxFin) return tostada("Se solaparía con la región siguiente", true);
      guardarHistoria(); r.fin = g;
    }
    trasCambio();
  }

  // Hasta dónde puede crecer una región sin pisar el material de otra (en tiempo original)
  function limitesRegion(r) {
    const otros = st.ed.regiones.filter((o) => o !== r), T = st.ed.datos.duracion;
    return {
      minIni: Math.max(0, ...otros.filter((o) => o.fin <= r.inicio + 0.01).map((o) => o.fin)),
      maxFin: Math.min(T, ...otros.filter((o) => o.inicio >= r.fin - 0.01).map((o) => o.inicio)),
    };
  }

  function editarTiempo(id, lado, texto) {
    const r = st.ed.regiones.find((x) => x.id === id);
    if (!r) return;
    const g = aSeg(texto), { minIni, maxFin } = limitesRegion(r);
    guardarHistoria();
    if (lado === "i") r.inicio = limitar(g, minIni, r.fin - 0.3); else r.fin = limitar(g, r.inicio + 0.3, maxFin);
    trasCambio();
  }

  // ------------------------------------------------------------ modo Edición: ratón
  const tip = (e, html) => {
    const t = $("#ed-tip");
    if (!html) { t.classList.add("oculto"); return; }
    t.innerHTML = html;
    t.classList.remove("oculto");
    t.style.left = `${e.clientX + 14}px`;
    t.style.top = `${e.clientY - 44}px`;
  };

  function arrastrarBorde(ev, r, lado) {
    const x0 = ev.clientX, orig = { inicio: r.inicio, fin: r.fin }, { minIni, maxFin } = limitesRegion(r);
    // Puntos a los que se «pega» el borde: silencios entre frases y bordes de las regiones vecinas
    const fr = st.ed.datos.frases || [];
    const puntos = [...fr.map((f) => (lado === "i" ? f[2] : f[3])), minIni, maxFin];
    guardarHistoria();
    st.ed.arrastre = true;
    let cambiado = false;
    const mover = (e) => {
      const d = (e.clientX - x0) / st.pxs;
      let v = (lado === "i" ? orig.inicio : orig.fin) + d;
      if (!e.altKey) {
        const radio = 8 / st.pxs;
        let mejor = null;
        for (const p of puntos) if (Math.abs(p - v) <= radio && (mejor === null || Math.abs(p - v) < Math.abs(mejor - v))) mejor = p;
        if (mejor !== null) v = mejor;
      }
      if (lado === "i") r.inicio = limitar(v, minIni, r.fin - 0.3); else r.fin = limitar(v, r.inicio + 0.3, maxFin);
      cambiado = cambiado || r.inicio !== orig.inicio || r.fin !== orig.fin;
      invalidar();
      pintarLinea();
      const g = lado === "i" ? r.inicio : r.fin;
      tip(e, `${lado === "i" ? "Inicio" : "Final"} ${hmsd(g)} · ${(r.fin - r.inicio).toFixed(1)} s` +
        (cortaFrase(g) ? `\n<span class="mal">⚠ corta una frase (suelta en otro sitio o usa Alt para no pegar)</span>` : "\nAlt: sin pegar a las frases"));
    };
    const soltar = () => {
      removeEventListener("pointermove", mover);
      removeEventListener("pointerup", soltar);
      st.ed.arrastre = false;
      tip(null);
      if (!cambiado) { st.ed.hist.pop(); pintarLinea(); return; }
      trasCambio();
    };
    addEventListener("pointermove", mover);
    addEventListener("pointerup", soltar);
  }

  function arrastrarRegion(ev, r, divRegion) {
    const x0 = ev.clientX, cuerpo = $("#cuerpo"), rc = cuerpo.getBoundingClientRect();
    const tDe = (e) => (e.clientX - rc.left + cuerpo.scrollLeft) / st.pxs;
    let moviendo = false, destino = null;
    const marca = $("#ed-marca");
    const mover = (e) => {
      if (!moviendo && Math.abs(e.clientX - x0) < 6) return;
      if (!moviendo) { moviendo = true; divRegion.classList.add("arrastrando"); if (rep.activo) pausar(); }
      const tp = tDe(e);
      const otras = bloques().filter((b) => b.tipo === "r" && b.r !== r);
      let idx = otras.filter((b) => b.x0 + b.dur / 2 < tp).length;
      const x = idx < otras.length ? otras[idx].x0 : (otras.at(-1) ? otras.at(-1).x0 + otras.at(-1).dur : 0);
      destino = idx;
      marca.style.left = `${x * st.pxs}px`;
      marca.classList.remove("oculto");
      tip(e, `Mover la región ${st.ed.regiones.indexOf(r) + 1} a la posición ${idx + 1}`);
      // Desplaza la vista al acercarse a los bordes
      if (e.clientX > rc.right - 30) cuerpo.scrollLeft += 20; else if (e.clientX < rc.left + 30) cuerpo.scrollLeft -= 20;
    };
    const soltar = (e) => {
      removeEventListener("pointermove", mover);
      removeEventListener("pointerup", soltar);
      marca.classList.add("oculto");
      tip(null);
      divRegion.classList.remove("arrastrando");
      if (!moviendo) {  // clic: seleccionar y llevar el cabezal ahí
        seleccionar(r.id);
        irA(tDe(e), true, true);
        return;
      }
      const sinR = st.ed.regiones.filter((o) => o !== r);
      const antes = st.ed.regiones.indexOf(r);
      sinR.splice(destino, 0, r);
      if (sinR.indexOf(r) === antes) return;
      guardarHistoria();
      st.ed.regiones = sinR;
      st.ed.sel = r.id;
      trasCambio();
      if (st.ed.vista === "completo") tostada("Región reordenada. En «Vídeo completo» lo excluido se muestra respecto al orden nuevo.");
    };
    addEventListener("pointermove", mover);
    addEventListener("pointerup", soltar);
  }

  function iniciarArrastreLinea() {
    const cuerpo = $("#cuerpo");
    cuerpo.addEventListener("pointerdown", (ev) => {
      if (ev.button !== 0 || !st.videos.length) return;
      if (enEdicion()) {
        const cap = ev.target.closest(".cap");
        if (cap) {
          ev.preventDefault();
          if (ev.target.closest(".asa-cap")) arrastrarCapitulo(ev, cap.dataset.cap); else seleccionarCapitulo(cap.dataset.cap, true);
          return;
        }
        const asa = ev.target.closest(".asa"), reg = ev.target.closest(".reg");
        if (ev.target.dataset?.incluir) {
          const rc = cuerpo.getBoundingClientRect();
          const b = bloqueEn((ev.clientX - rc.left + cuerpo.scrollLeft) / st.pxs);
          if (b?.tipo === "x") incluirHueco(b);
          return;
        }
        if (reg) {
          ev.preventDefault();
          const r = st.ed.regiones.find((x) => x.id === reg.dataset.id);
          if (!r) return;
          if (asa) { seleccionar(r.id); arrastrarBorde(ev, r, asa.dataset.lado); } else arrastrarRegion(ev, r, reg);
          return;
        }
      }
      if (ev.target.closest("button")) return;
      const r = cuerpo.getBoundingClientRect();
      const tDe = (e) => (e.clientX - r.left + cuerpo.scrollLeft) / st.pxs;
      const estabaReproduciendo = rep.activo;
      if (estabaReproduciendo) pausar();
      irA(tDe(ev));
      const mover = (e) => irA(tDe(e));
      const soltar = () => {
        removeEventListener("pointermove", mover); removeEventListener("pointerup", soltar);
        if (estabaReproduciendo) reproducir(); else pedirFotograma(true);
      };
      addEventListener("pointermove", mover);
      addEventListener("pointerup", soltar);
    });
    cuerpo.addEventListener("scroll", () => { if (enEdicion()) dibujarCanvasLuego(); });
    // Rueda = zoom alrededor del ratón. Mayús+rueda (o el desplazamiento lateral de un touchpad) = desplazar.
    cuerpo.addEventListener("wheel", (ev) => {
      ev.preventDefault();
      const lateral = ev.shiftKey ? ev.deltaY || ev.deltaX : Math.abs(ev.deltaX) > Math.abs(ev.deltaY) ? ev.deltaX : 0;
      if (lateral) { cuerpo.scrollLeft += lateral; return; }
      if (!ev.deltaY) return;
      const r = cuerpo.getBoundingClientRect(), x = ev.clientX - r.left;
      const tRaton = (x + cuerpo.scrollLeft) / st.pxs;
      // pasos proporcionales al giro: un «clic» de rueda ≈ 6 puntos de zoom, un touchpad va más fino
      const paso = limitar(Math.abs(ev.deltaY) / (ev.deltaMode ? 1 : 100), 0.1, 3) * 6;
      const nuevo = limitar(st.zoom - Math.sign(ev.deltaY) * paso, 0, 100);
      if (nuevo === st.zoom) return;
      st.zoom = nuevo;
      pintarLinea();
      cuerpo.scrollLeft = tRaton * st.pxs - x;
      dibujarCanvasLuego();
    }, { passive: false });

    // Botón central arrastrado = mover la vista (no toca regiones ni el cabezal)
    cuerpo.addEventListener("mousedown", (ev) => { if (ev.button === 1) ev.preventDefault(); });  // sin autoscroll del navegador
    cuerpo.addEventListener("auxclick", (ev) => { if (ev.button === 1) ev.preventDefault(); });
    cuerpo.addEventListener("pointerdown", (ev) => {
      if (ev.button !== 1) return;
      ev.preventDefault();
      ev.stopPropagation();
      const x0 = ev.clientX, y0 = ev.clientY, sl0 = cuerpo.scrollLeft, pistas = $("#pistas"), st0 = pistas.scrollTop;
      cuerpo.classList.add("paneando");
      const mover = (e) => {
        cuerpo.scrollLeft = sl0 - (e.clientX - x0);
        pistas.scrollTop = st0 - (e.clientY - y0);
      };
      const soltar = (e) => {
        if (e.button !== 1) return;
        cuerpo.classList.remove("paneando");
        removeEventListener("pointermove", mover); removeEventListener("pointerup", soltar);
      };
      addEventListener("pointermove", mover);
      addEventListener("pointerup", soltar);
    });
  }

  // ------------------------------------------------------------ audio (modo Fuentes)
  const reproductor = new Audio();
  let botonSonando = null;
  function escuchar(boton, archivo, pista) {
    if (botonSonando === boton && !reproductor.paused) { reproductor.pause(); boton.textContent = "🔊"; botonSonando = null; return; }
    if (botonSonando) botonSonando.textContent = "🔊";
    let ruta = archivo, t = globalEn(st.t);
    if (!archivo) { const loc = localizarGlobal(t); if (!loc) return; ruta = loc.v.ruta; t = loc.t; }
    reproductor.src = `/api/audio?ruta=${encodeURIComponent(ruta)}&pista=${pista}&t=${t.toFixed(2)}&dur=8`;
    reproductor.play().catch((e) => tostada("No se pudo reproducir: " + e.message, true));
    boton.textContent = "⏸";
    botonSonando = boton;
    reproductor.onended = reproductor.onerror = () => { boton.textContent = "🔊"; botonSonando = null; };
  }

  async function asignar(clave, fuente) {
    const ent = sec("entrada");
    const otra = clave === "micro" ? "juego" : "micro";
    if (fuente.startsWith("pista:") && ent[otra] === fuente) tostada(`Ojo: micro y juego apuntan a la misma pista (${fuente})`, true);
    ent[clave] = fuente;
    await infoExterno(fuente);
    marcarSucio();
    pintarLinea();
    pintarInspector();
  }

  // ------------------------------------------------------------ vídeos
  async function anadirVideo() {
    const rutas = await explorar("video", st.videos.length ? "Añadir la continuación de la sesión" : "Añadir vídeos de la sesión", true);
    if (!rutas?.length) return;
    const habia = st.videos.length, errores = [];
    for (const ruta of rutas) {  // en el orden en que se marcaron
      try {
        const info = await api(`/api/info?ruta=${encodeURIComponent(ruta)}`);
        if (!info.ancho) throw new Error("no tiene pista de vídeo");
        if (st.videos.some((v) => v.ruta === info.ruta)) throw new Error("ya está en la sesión");
        const primero = !st.videos.length;
        st.videos.push({ ruta: info.ruta, info });
        if (primero && info.audios.length) {
          // Suposición habitual de OBS: 0 mezcla, 1 micro, 2 juego (ajústalo en la línea de tiempo)
          const ent = sec("entrada");
          const valida = (f) => f && (!f.startsWith("pista:") || +f.split(":")[1] < info.audios.length);
          if (!valida(ent.micro)) ent.micro = `pista:${Math.min(1, info.audios.length - 1)}`;
          if (!valida(ent.juego)) ent.juego = `pista:${Math.min(2, info.audios.length - 1)}`;
        }
      } catch (e) { errores.push(`${ruta.split(/[\\/]/).pop()}: ${e.message}`); }
    }
    const nuevos = st.videos.length - habia;
    if (errores.length) tostada("No se añadió:\n" + errores.join("\n"), true, 8000);
    else if (st.videos.length > 1) tostada(`${nuevos} vídeo(s) añadidos en orden: el proceso los trata como una sola sesión seguida.`);
    if (!nuevos) return;
    marcarSucio();
    if (enEdicion()) cambiarModo("fuentes"); else pintarTodo();
  }

  async function anadirAudioExterno() {
    const clave = confirm("¿El archivo es el MICRO?\n\nAceptar = micro · Cancelar = audio del juego") ? "micro" : "juego";
    const ruta = await explorar("audio", `Audio externo (toda la sesión): ${clave}`);
    if (ruta) asignar(clave, ruta);
  }

  function moverVideo(i, d) {
    [st.videos[i], st.videos[i + d]] = [st.videos[i + d], st.videos[i]];
    st.sel = i + d;
    marcarSucio(); pintarTodo();
  }
  function quitarVideo(i) {
    if (!confirm(`¿Quitar ${st.videos[i].info.nombre} de la sesión? (el archivo no se borra)`)) return;
    st.videos.splice(i, 1);
    st.sel = null;
    marcarSucio(); pintarTodo();
  }

  // ------------------------------------------------------------ inspector
  // [sección, clave, etiqueta, tipo, ayuda, opciones]
  const CAMPOS = {
    ia: [
      ["h", "Transcripción (Whisper)"],
      ["transcripcion", "modelo", "Modelo", "select", "large-v3 es el más preciso; medium es más rápido.", ["large-v3", "large-v3-turbo", "medium", "small"]],
      ["transcripcion", "idioma", "Idioma", "text", "Código ISO: es, en…"],
      ["transcripcion", "dispositivo", "Dispositivo", "select", "", ["cuda", "cpu"]],
      ["transcripcion", "compute_type", "Precisión", "select", "float16 en GPU, int8 en CPU.", ["float16", "int8_float16", "int8"]],
      ["h", "Visión (Ollama)"],
      ["vision", "url", "URL de Ollama", "text"],
      ["vision", "modelo", "Modelo de visión", "text", "qwen2.5vl:7b, gemma3:12b, llava:13b…"],
      ["vision", "secuencia_s", "Describir cada (s)", "number", "Se describen secuencias de fotogramas, no fotogramas sueltos: una cada tantos segundos (o en cada cambio de escena fuerte).", 10],
      ["vision", "imagenes", "Imágenes por secuencia", "number", "Fotogramas que ve el modelo de una vez para entender el movimiento. Más = mejor pero más lento.", 4],
      ["h", "Sonidos del juego"],
      ["sonidos", "activado", "Reconocer sonidos (disparos, sirenas, coches…)", "check", "Clasificador de AudioSet sobre el audio del juego. Necesita pip install transformers.", true],
      ["sonidos", "umbral", "Umbral (0-1)", "number", "Probabilidad mínima para dar un sonido por oído. Más alto = solo lo claro.", 0.3],
    ],
    montaje: [
      ["h", "Modelo de montaje"],
      ["montaje", "proveedor", "Proveedor", "select", "claude_code: usa tu suscripción a través de la CLI de Claude Code (sin API key). claude: API de pago por tokens. ollama: gratis y local, selección más plana.", ["claude_code", "claude", "ollama"]],
      ["montaje", "modelo_claude", "Modelo de Claude", "text", "Para claude_code y claude. También vale un alias: sonnet, opus."],
      ["montaje", "modelo_ollama", "Modelo de Ollama", "text"],
      ["montaje", "contexto_ollama", "Contexto de Ollama (num_ctx)", "number"],
      ["cronica", "ventana_min", "Tramo de la crónica (min)", "number", "La IA visiona la partida por tramos de estos minutos, llevando lo que ha pasado antes. Bájalo si se le escapan cosas.", 10],
      ["diario", "bloque_s", "Bloque del diario (s)", "number"],
    ],
    cortes: [
      ["h", "Ajuste de cortes"],
      ["ajuste", "margen_antes_s", "Margen antes (s)", "number", "Segundos extra antes de cada momento."],
      ["ajuste", "margen_despues_s", "Margen después (s)", "number"],
      ["ajuste", "unir_si_hueco_s", "Unir clips si el hueco es menor de (s)", "number"],
      ["ajuste", "pausa_frase_s", "Silencio que separa frases (s)", "number", "Los cortes amplían el clip hasta cubrir frases enteras."],
      ["h", "Tiempos muertos"],
      ["ajuste", "umbral_accion_db", "Umbral de acción (dB)", "number", "Cuánto tiene que destacar un sonido del juego (disparo, golpe) sobre el fondo para contar como acción."],
      ["ajuste", "tiempo_muerto_s", "Quitar tramos muertos de más de (s)", "number", "Tramos sin voz y sin acción dentro de un momento."],
      ["ajuste", "colchon_s", "Colchón en cada recorte (s)", "number"],
    ],
    render: [
      ["h", "Vídeo"],
      ["render", "codec", "Códec", "select", "NVENC usa la GPU; libx264 la CPU.", ["h264_nvenc", "hevc_nvenc", "av1_nvenc", "libx264", "libx265"]],
      ["render", "calidad", "Calidad (CQ/CRF)", "number", "Menor = más calidad."],
      ["h", "Audio"],
      ["render", "volumen_micro", "Volumen del micro", "range"],
      ["render", "volumen_juego", "Volumen del juego", "range"],
      ["render", "pistas_separadas", "Guardar micro y juego como pistas separadas", "check", "Útil para la edición 2."],
    ],
  };

  const pestanas = () => [
    ["prompt", "Prompt"], ...(enEdicion() ? [["momento", "Momento"], ...(hayProyecto() ? [["region", "Región"]] : [])] : []),
    ["capitulos", "Capítulos"],
    ["directo", st.dir.estado?.activa ? "● Directo" : "Directo"], ["entrada", "Entrada"], ["facecam", "Facecam"],
    ["ia", "IA"], ["montaje", "Montaje"], ["cortes", "Cortes"], ["render", "Render"], ["proceso", "Proceso"],
  ];

  function campo([s, k, etq, tipo, ayuda, ops], alCambiar) {
    if (s === "h") return el("h3", {}, k);
    const val = sec(s)[k] ?? (tipo === "select" ? undefined : ops);  // en los demás tipos, ops = valor por defecto
    const cambiar = (v) => { sec(s)[k] = v; marcarSucio(); alCambiar?.(v); };
    let input;
    if (tipo === "select") {
      const lista = ops.includes(val) || val === undefined ? ops : [val, ...ops];
      input = el("select", { onchange: (e) => cambiar(e.target.value) }, lista.map((o) => el("option", { value: o, selected: o === val }, o)));
    } else if (tipo === "textarea") {
      input = el("textarea", { oninput: (e) => cambiar(e.target.value) });
      input.value = val ?? "";
    } else if (tipo === "check") {
      input = el("input", { type: "checkbox", checked: !!val, onchange: (e) => cambiar(e.target.checked) });
      return el("div", { class: "campo check" }, input, el("div", {}, el("label", {}, etq), ayuda ? el("div", { class: "ayuda" }, ayuda) : null));
    } else if (tipo === "range") {
      const salida = el("span", { class: "tenue" }, (+val).toFixed(2));
      input = el("div", { style: "display:flex;gap:8px;align-items:center" },
        el("input", { type: "range", min: 0, max: 2, step: 0.05, value: val ?? 1, style: "flex:1",
          oninput: (e) => { cambiar(+e.target.value); salida.textContent = (+e.target.value).toFixed(2); } }), salida);
    } else if (tipo === "number") {
      input = el("input", { type: "number", step: "any", value: val ?? "", oninput: (e) => e.target.value !== "" && cambiar(+e.target.value) });
    } else {
      input = el("input", { type: "text", value: val ?? "", oninput: (e) => cambiar(e.target.value) });
    }
    return el("div", { class: "campo" }, el("label", {}, etq), input, ayuda ? el("div", { class: "ayuda" }, ayuda) : null);
  }

  function pintarInspector() {
    const nav = $("#pestanas");
    nav.innerHTML = "";
    const lista = pestanas();
    if (!lista.some(([id]) => id === st.pestana)) st.pestana = lista[0][0];
    for (const [id, txt] of lista)
      nav.append(el("button", { class: st.pestana === id ? "sel" : "", onclick: () => { st.pestana = id; pintarInspector(); } }, txt));
    const p = $("#panel");
    p.innerHTML = "";
    const f = { prompt: panelPrompt, region: panelRegion, momento: panelMomento, capitulos: panelCapitulos, directo: panelDirecto, entrada: panelEntrada,
      facecam: panelFacecam, proceso: panelProceso }[st.pestana];
    if (f) f(p); else CAMPOS[st.pestana].forEach((c) => add(p, campo(c)));
  }

  // Igual que editor/montaje.py:duracion_pedida
  function duracionPedida(texto) {
    const t = String(texto || "").toLowerCase().replace(/,/g, ".");
    let m = t.match(/(\d+(?:\.\d+)?)\s*(?:h\b|horas?)/);
    if (m) return +m[1] * 60;
    m = t.match(/(\d+(?:\.\d+)?)\s*(?:min\b|mins\b|minutos?)/);
    return m ? +m[1] : null;
  }

  function panelPrompt(p) {
    const detectado = el("div", { class: "detectado" });
    const actualizarDetectado = () => {
      const d = duracionPedida(sec("montaje").instrucciones);
      detectado.textContent = d ? `✓ Duración pedida: ${d} min (manda sobre los valores de abajo)` : "";
    };
    add(p, el("h3", {}, "Instrucciones de edición"),
      el("div", { class: "ayuda", style: "margin-bottom:8px" },
        "Describe el vídeo que quieres: qué historia contar, qué jugadas destacar, en qué orden y cuánto debe durar. " +
        "La IA elige los momentos para contar eso. Si cambias las instrucciones, al pulsar ▶ Analizar se repite la parte de IA."),
      el("div", { class: "campo instrucciones" },
        campo(["montaje", "instrucciones", "", "textarea"], actualizarDetectado).querySelector("textarea"), detectado),
      el("div", { class: "ayuda" }, "Ejemplo: «Crea un vídeo de 15 minutos que muestre la progresión de la partida y las jugadas clave: " +
        "cuando mato a enemigos, les saqueo el inventario, vendo los objetos y vuelvo a base con el dinero.»"));
    actualizarDetectado();
    add(p, el("h3", {}, "Contexto del juego"),
      campo(["montaje", "contexto_juego", "Qué juego es y qué se hace en la sesión", "textarea", "Ayuda a la IA a entender lo que ve y oye."]));
    add(p, el("h3", {}, "Duración si las instrucciones no la dicen"),
      campo(["montaje", "duracion_min", "Ideal (min)", "number", "Orientativo: si no hay material bueno, el vídeo queda más corto en vez de rellenar."]),
      campo(["montaje", "duracion_max", "Máximo (min)", "number"]),
      campo(["montaje", "proporcion_max", "Máximo respecto al original", "number", "Fracción del original (0.35 = 35 %)."]));
  }

  function panelRegion(p) {
    const d = st.ed.datos, pr = d?.proyecto;
    if (!pr) { add(p, el("p", { class: "tenue" }, "No hay proyecto. Pulsa ▶ Analizar para crearlo.")); return; }
    const r = regionSel();
    if (r) {
      const i = st.ed.regiones.indexOf(r);
      const ti = el("input", { value: hmsd(r.inicio), onchange: (e) => editarTiempo(r.id, "i", e.target.value) });
      const tf = el("input", { value: hmsd(r.fin), onchange: (e) => editarTiempo(r.id, "f", e.target.value) });
      add(p, el("h3", {}, `Región ${i + 1} de ${st.ed.regiones.length}`),
        r.descripcion ? el("div", { class: "tarjeta" }, el("b", {}, r.descripcion), r.motivo ? el("div", { class: "tenue", style: "margin-top:4px" }, "↳ " + r.motivo) : null) : null,
        el("div", { class: "fila4", style: "grid-template-columns:1fr 1fr" },
          el("label", {}, el("span", {}, "Inicio (original)"), ti), el("label", {}, el("span", {}, "Final (original)"), tf)),
        el("div", { class: "dato" }, el("span", {}, "Duración"), el("span", {}, `${(r.fin - r.inicio).toFixed(1)} s`)),
        cortaFrase(r.inicio) ? el("div", { class: "ayuda", style: "color:var(--peligro)" }, "⚠ El inicio corta una frase") : null,
        cortaFrase(r.fin) ? el("div", { class: "ayuda", style: "color:var(--peligro)" }, "⚠ El final corta una frase") : null,
        el("div", { class: "fila-btn" },
          el("button", { onclick: () => { const b = bloques().find((x) => x.r === r); if (b) { irA(b.x0, true); reproducir(); } } }, "▶ Reproducir"),
          el("button", { onclick: cortarEnCabezal, title: "S" }, "✂ Cortar en el cabezal"),
          el("button", { onclick: () => quitarRegion(r.id), title: "Supr" }, "✕ Quitar")),
        el("div", { class: "fila-btn" },
          el("button", { onclick: () => moverRegion(r.id, -1), disabled: i === 0 }, "◀ Antes"),
          el("button", { onclick: () => moverRegion(r.id, 1), disabled: i === st.ed.regiones.length - 1 }, "Después ▶"),
          el("button", { onclick: () => bordeAlCabezal("i"), title: "[" }, "[ Inicio aquí"),
          el("button", { onclick: () => bordeAlCabezal("f"), title: "]" }, "Final aquí ]")));
    } else {
      add(p, el("p", { class: "tenue" }, "Haz clic en una región para verla y editarla."));
    }

    add(p, el("h3", {}, "Proyecto"),
      pr.titulo ? el("div", { class: "tarjeta" }, el("b", {}, pr.titulo), pr.arco ? el("div", { class: "tenue", style: "margin-top:4px" }, pr.arco) : null) : null,
      el("div", { class: "dato" }, el("span", {}, "Montaje"), el("span", {}, hms(duracionMontaje()))),
      el("div", { class: "dato" }, el("span", {}, "Original"), el("span", {}, hms(d.duracion))),
      el("div", { class: "dato" }, el("span", {}, "Regiones"), el("span", {}, String(st.ed.regiones.length))),
      pr.instrucciones ? el("div", { class: "ayuda", style: "margin-top:6px" }, "Instrucciones: " + pr.instrucciones) : null,
      el("div", { class: "fila-btn" },
        el("button", { class: "primario", onclick: guardarProyecto, disabled: !st.ed.sucio }, "Guardar proyecto"),
        el("button", { onclick: renderizar }, "🎬 Renderizar")),
      el("div", { class: "fila-btn" },
        d.hay_ia ? el("button", { onclick: () => restaurar("ia") }, "↺ Propuesta original de la IA") : null,
        d.hay_anterior ? el("button", { onclick: () => restaurar("anterior") }, "↺ Proyecto anterior") : null));

    add(p, el("h3", {}, "Atajos"), el("div", { class: "atajos" },
      el("div", {}, el("span", { class: "tecla" }, "Espacio"), "reproducir / pausa"),
      el("div", {}, el("span", { class: "tecla" }, "S"), "cortar la región en el cabezal"),
      el("div", {}, el("span", { class: "tecla" }, "Supr"), "quitar la región seleccionada"),
      el("div", {}, el("span", { class: "tecla" }, "["), el("span", { class: "tecla" }, "]"), "inicio / final de la región en el cabezal"),
      el("div", {}, el("span", { class: "tecla" }, "Ctrl+Z"), el("span", { class: "tecla" }, "Ctrl+Y"), "deshacer / rehacer"),
      el("div", {}, el("span", { class: "tecla" }, "Alt"), "al arrastrar un borde: no pegarlo a las frases"),
      el("div", {}, "Arrastra una región para cambiarla de orden; sus bordes, para ampliarla o recortarla.")));
  }

  function panelCapitulos(p) {
    const cp = sec("capitulos");
    const porDefecto = hayProyecto() ? "montaje" : "sesion";
    const baseGen = () => { const b = cp.base || st.cap.base || porDefecto; return b === "montaje" && !hayProyecto() ? "sesion" : b; };
    add(p, el("h3", {}, "Capítulos (YouTube)"),
      el("div", { class: "ayuda", style: "margin-bottom:8px" },
        "Divide el vídeo en tramos con título cada vez que cambia lo que pasa, como los capítulos de YouTube. No corta nada: " +
        "solo marca dónde empieza cada capítulo. Se ven en la línea de tiempo del modo Edición, encima del vídeo."),
      el("div", { class: "campo" }, el("label", {}, "Capítulos de"),
        el("select", { onchange: (e) => { cp.base = e.target.value; marcarSucio(); } },
          el("option", { value: "montaje", selected: baseGen() === "montaje", disabled: !hayProyecto() },
            "El montaje (el vídeo editado que subes)" + (hayProyecto() ? "" : " — todavía no hay montaje")),
          el("option", { value: "sesion", selected: baseGen() === "sesion" }, "El vídeo completo de la sesión (sin cortes)")),
        el("div", { class: "ayuda" }, "Los tiempos de los capítulos son los de ese vídeo. Si la partida no está analizada, se analiza primero (sin crear cortes).")),
      campo(["capitulos", "instrucciones", "Estilo o indicaciones (opcional)", "textarea",
        "Ej.: «títulos cortos con humor, en primera persona del plural, separa cada pelea». Sin nada, usa ese estilo."]),
      campo(["capitulos", "cantidad", "Número aproximado de capítulos", "number", "0 o vacío = automático según la duración (unos 10-15 para 20 min)."]),
      el("div", { class: "fila-btn" }, el("button", { class: "primario", onclick: () => generarCapitulos(baseGen()) },
        st.cap.lista.length ? "✨ Generar de nuevo" : "✨ Generar capítulos"),
        el("button", { onclick: anadirCapitulo, title: "C" }, "+ Capítulo en el cabezal")));

    if (!st.cap.lista.length) {
      add(p, el("p", { class: "tenue" }, "Todavía no hay capítulos. Genéralos con la IA o añádelos a mano en el cabezal (tecla C, modo Edición)."));
      return;
    }
    if (!capVisibles()) {
      add(p, el("div", { class: "ayuda", style: "color:var(--peligro)" }, "Estos capítulos son de un montaje que ya no existe: genéralos de nuevo."));
      return;
    }
    const L = capsVista(), T = totalBase();
    const avisos = [];
    if (L.length < 3) avisos.push("YouTube necesita al menos 3 capítulos.");
    const cortos = L.filter((x) => x.b1 - x.b0 < 10);
    if (cortos.length) avisos.push(`YouTube no admite capítulos de menos de 10 s (${cortos.map((x) => x.n + 1).join(", ")}).`);
    const texto = el("textarea", { class: "cap-texto", id: "cap-texto", readonly: true, rows: Math.min(18, L.length + 1) });
    texto.value = textoCapitulos();
    add(p, el("h3", {}, `Texto para la descripción · ${L.length} capítulos`), texto,
      avisos.map((a) => el("div", { class: "ayuda", style: "color:var(--peligro)" }, "⚠ " + a)),
      el("div", { class: "fila-btn" },
        el("button", { class: "primario", onclick: copiarCapitulos }, "📋 Copiar"),
        st.cap.anterior ? el("button", { onclick: restaurarCapitulos, title: "Los que tenías retocados a mano antes de la última generación" }, "↺ Capítulos anteriores") : null),
      el("div", { class: "ayuda" }, `Tiempos ${capBase() === "montaje" ? "del montaje" : "del vídeo completo"}` +
        (capBase() === "montaje" ? ". Si retocas el montaje, cada capítulo sigue a su contenido y los tiempos se recalculan solos." : ".") +
        " Se guarda también en capitulos.txt (carpeta de trabajo)."),
      !enEdicion() ? el("div", { class: "ayuda" }, "Pasa al modo Edición para verlos y moverlos en la línea de tiempo.") : null);

    add(p, el("h3", {}, "Capítulos"));
    for (const x of L) {
      const c = x.c;
      const titulo = el("input", {
        class: "cap-titulo", value: c.titulo, placeholder: "Título del capítulo",
        onfocus: (e) => { e.target._antes = c.titulo; guardarHistoria(); },
        onblur: (e) => { if (c.titulo === e.target._antes) st.ed.hist.pop(); },
        oninput: (e) => { c.titulo = e.target.value; marcarCapSucio(); pintarLinea(); const t = $("#cap-texto"); if (t) t.value = textoCapitulos(); },
        onkeydown: (e) => { if (e.key === "Enter") e.target.blur(); },
      });
      const ti = el("input", { class: "cap-t", value: marcaYT(x.b0, T), disabled: x.n === 0,
        title: x.n === 0 ? "El primero empieza siempre en 00:00" : "Inicio (escribe un tiempo y pulsa Intro)",
        onchange: (e) => moverInicioCapitulo(c.id, aSeg(e.target.value)) });
      const tf = el("input", { class: "cap-t", value: marcaYT(x.b1, T), disabled: x.n === L.length - 1,
        title: x.n === L.length - 1 ? "El último acaba con el vídeo" : "Final = inicio del siguiente capítulo",
        onchange: (e) => moverFinCapitulo(c.id, aSeg(e.target.value)) });
      add(p, el("div", {
        class: "cap-fila" + (st.cap.sel === c.id ? " sel" : ""), "data-id": c.id,
        onclick: (e) => { if (!e.target.closest("input, button")) seleccionarCapitulo(c.id, true); },
      },
      el("div", { class: "cap-cab" },
        el("span", { class: "cap-n", style: `background:${colorCapitulo(x.n)}` }, String(x.n + 1)), ti, el("span", { class: "tenue" }, "–"), tf,
        el("span", { class: "tenue", style: "font-size:11px" }, durTxt(x.b1 - x.b0)), el("span", { class: "hueco" }),
        el("button", { title: "Ir al capítulo", onclick: () => seleccionarCapitulo(c.id, true) }, "Ir"),
        el("button", { title: "Quitar (su tramo pasa al capítulo anterior)", onclick: () => quitarCapitulo(c.id) }, "✕")),
      titulo, c.resumen ? el("div", { class: "ayuda" }, c.resumen) : null));
    }
    add(p, el("h3", {}, "Atajos"), el("div", { class: "atajos" },
      el("div", {}, el("span", { class: "tecla" }, "C"), "nuevo capítulo en el cabezal"),
      el("div", {}, el("span", { class: "tecla" }, "Supr"), "quitar el capítulo seleccionado (en esta pestaña)"),
      el("div", {}, "Clic en un capítulo: ir a él · doble clic: cambiar el título · arrastra su borde izquierdo para mover el inicio (Alt: sin pegar)")));
  }

  async function copiarCapitulos() {
    const txt = textoCapitulos();
    try { await navigator.clipboard.writeText(txt); }
    catch { const t = $("#cap-texto"); t.select(); document.execCommand("copy"); }
    tostada("Capítulos copiados: pégalos en la descripción del vídeo de YouTube");
  }

  async function generarCapitulos(base) {
    if (!st.videos.length) return tostada("Añade primero un vídeo", true);
    if (st.cap.lista.length && !confirm("¿Generar los capítulos de nuevo? Los actuales se sustituyen.\n\n" +
      "Si los habías retocado a mano, se guarda una copia que puedes recuperar con «↺ Capítulos anteriores».")) return;
    pausar();
    if (hayCambios() && !(await guardar())) return;
    try { await api("/api/capitulos/generar", { base }); } catch (e) { return tostada(e.message, true); }
    abrirRegistro();
  }

  async function guardarCapitulos() {
    try {
      const d = await api("/api/capitulos", { base: capBase(), capitulos: st.cap.lista });
      st.cap.base = d.capitulos.base;
      marcarCapSucio(false);
      return true;
    } catch (e) { tostada(e.message, true, 6000); return false; }
  }

  async function restaurarCapitulos() {
    if (!confirm("¿Sustituir los capítulos actuales por los que tenías retocados antes de la última generación?")) return;
    try {
      const d = await api("/api/capitulos/restaurar", {});
      guardarHistoria();
      Object.assign(st.cap, { lista: d.capitulos.capitulos, base: d.capitulos.base, sel: null });
      marcarCapSucio(false);
      pintarLinea(); pintarInspector();
      tostada("Capítulos restaurados");
    } catch (e) { tostada(e.message, true); }
  }

  function selectorFuente(clave) {
    const ent = sec("entrada"), val = ent[clave] ?? "";
    const audios = st.videos[0]?.info.audios ?? [];
    const externo = val && !String(val).startsWith("pista:");
    const s = el("select", {
      onchange: async (e) => {
        if (e.target.value === "::archivo") {
          const r = await explorar("audio", `Audio externo (toda la sesión): ${clave}`);
          if (r) asignar(clave, r); else pintarInspector();
        } else asignar(clave, e.target.value);
      },
    },
    audios.map((a) => el("option", { value: `pista:${a.n}`, selected: val === `pista:${a.n}` },
      `Pista ${a.n}${a.titulo ? " · " + a.titulo : ""} (${a.codec}, ${a.canales ?? "?"} can.)`)),
    !audios.length && !externo ? el("option", { value: val, selected: true }, val || "(sin pistas)") : null,
    externo ? el("option", { value: val, selected: true }, "Archivo: " + nombre(val)) : null,
    el("option", { value: "::archivo" }, "Archivo externo…"));
    const aviso = externo && !st.externos[val] ? el("div", { class: "ayuda", style: "color:var(--peligro)" }, `No se puede leer ${val}`) : null;
    const fueraRango = String(val).startsWith("pista:") && audios.length && +val.split(":")[1] >= audios.length
      ? el("div", { class: "ayuda", style: "color:var(--peligro)" }, `El vídeo solo tiene ${audios.length} pistas de audio`) : null;
    return el("div", { class: "campo" }, el("label", {}, clave === "micro" ? "🎙 Micro (tus comentarios)" : "🎮 Audio del juego"), s, aviso, fueraRango);
  }

  function panelEntrada(p) {
    add(p, el("h3", {}, "Vídeos de la sesión"));
    if (!st.videos.length) add(p, el("p", { class: "tenue" }, "Todavía no hay vídeo."));
    let acc = 0;
    st.videos.forEach((v, i) => {
      const i0 = v.info;
      add(p, el("div", { class: "tarjeta", style: st.sel === i ? "border-color:#fff" : "" },
        el("b", {}, `${i + 1}. ${i0.nombre}`), el("br"),
        el("span", { class: "tenue" }, `${hms(acc)} – ${hms(acc + i0.duracion)} de la sesión · ${i0.ancho}×${i0.alto} · ${i0.fps.toFixed(2)} fps · ${i0.codec} · ${i0.audios.length} audio(s) · ${tam(i0.tamano)}`),
        el("div", { class: "tenue", style: "font-size:11px" }, v.ruta)));
      acc += i0.duracion;
    });
    add(p, el("div", { class: "fila-btn" }, el("button", { onclick: anadirVideo }, st.videos.length ? "+ Añadir continuación" : "+ Añadir vídeo")));
    if (st.videos.length > 1) {
      const a = st.videos[0].info;
      const distintos = st.videos.some((v) => v.info.audios.length !== a.audios.length);
      add(p, el("div", { class: "ayuda" }, "Los vídeos son una misma sesión partida en archivos: el final de uno continúa en el principio del siguiente. No se copian ni se unen en disco."));
      if (distintos) add(p, el("div", { class: "ayuda", style: "color:var(--peligro)" }, "⚠ Los vídeos no tienen el mismo número de pistas de audio."));
    }
    add(p, el("h3", {}, "Pistas de audio"),
      el("div", { class: "ayuda", style: "margin-bottom:8px" }, "También puedes asignarlas con MICRO/JUEGO en la línea de tiempo (modo Fuentes) y escucharlas con 🔊 desde el cabezal."),
      selectorFuente("micro"), selectorFuente("juego"));
    add(p, el("h3", {}, "Resultados"), campo(["trabajo", "carpeta", "Carpeta de trabajo", "text", "Relativa al config.toml."]));
  }

  function panelFacecam(p) {
    const f = facecam();
    add(p, el("h3", {}, "Zona de la facecam"),
      el("div", { class: "ayuda", style: "margin-bottom:10px" }, "Sirve para medir cuánto te mueves o reaccionas. Busca en la línea de tiempo un fotograma donde se vea bien la cámara y dibuja la zona encima."),
      el("div", { class: "fila-btn" },
        el("button", { class: st.marcando ? "activo" : "primario", onclick: () => { modoFacecam(); pintarInspector(); } }, st.marcando ? "✓ Terminar selección" : "▭ Seleccionar en el fotograma"),
        el("button", { onclick: () => ponerFacecam(null), disabled: !f }, "Sin facecam")));
    const rejilla = el("div", { class: "fila4", id: "campos-facecam" });
    ["x", "y", "ancho", "alto"].forEach((n, i) => rejilla.append(el("label", {}, el("span", {}, n),
      el("input", { type: "number", step: 0.01, min: 0, max: 1, value: f ? f[i] : "", "data-i": i, oninput: (e) => {
        const g = facecam() ?? [0, 0, 0.25, 0.25];
        g[i] = limitar(+e.target.value || 0, 0, 1);
        ponerFacecam(g);
      } }))));
    add(p, el("div", { class: "campo" }, el("label", {}, "Fracciones del vídeo [x, y, ancho, alto]"), rejilla,
      el("div", { class: "ayuda", id: "px-facecam" })));
    add(p, el("h3", {}, "Presets"), el("div", { class: "fila-btn" },
      [["↖", [0, 0, 0.25, 0.3]], ["↗", [0.75, 0, 0.25, 0.3]], ["↙", [0, 0.7, 0.25, 0.3]], ["↘", [0.75, 0.7, 0.25, 0.3]]]
        .map(([t, v]) => el("button", { title: "Esquina", onclick: () => { ponerFacecam(v); if (!st.marcando) modoFacecam(true); pintarInspector(); } }, t))));
    add(p, el("h3", {}, "Fotogramas"),
      campo(["fotogramas", "intervalo_s", "Un fotograma cada (s)", "number", "4 h con 4 s ≈ 3600 fotogramas. Súbelo para que la descripción tarde menos."]),
      campo(["fotogramas", "ancho", "Ancho de los fotogramas (px)", "number"]));
    actualizarCamposFacecam();
  }

  function actualizarCamposFacecam() {
    const f = facecam(), cont = $("#campos-facecam");
    if (!cont) return;
    cont.querySelectorAll("input").forEach((inp) => { if (document.activeElement !== inp) inp.value = f ? f[+inp.dataset.i] : ""; });
    const v = st.videos[0]?.info, px = $("#px-facecam");
    if (px) px.textContent = f && v ? `En píxeles: x=${Math.round(f[0] * v.ancho)}, y=${Math.round(f[1] * v.alto)}, ${Math.round(f[2] * v.ancho)}×${Math.round(f[3] * v.alto)}` : f ? "" : "Sin facecam: no se medirá el movimiento de la cara.";
  }

  function panelProceso(p) {
    add(p, el("h3", {}, "Estado de los pasos"));
    if (!st.pasos.length) add(p, el("p", { class: "tenue" }, "No se pudo leer el estado (¿faltan dependencias?)."));
    const ul = el("ul", { class: "pasos" });
    st.pasos.forEach((x, i) => ul.append(el("li", {}, el("span", { class: x.hecho ? "ok" : "no" }, x.hecho ? "✓" : "○"),
      el("span", {}, `${i + 1}. ${x.desc}`), el("span", { class: "hueco" }),
      el("button", { style: "padding:0 6px;font-size:11px", title: "Repetir desde este paso", onclick: () => { st.ejDesde = x.nombre; pintarInspector(); tostada(`«desde» = ${x.nombre}. Pulsa ▶ Analizar.`); } }, "↻"))));
    add(p, ul, el("div", { class: "ayuda" },
      "▶ Analizar hace lo que falte y termina creando el proyecto de edición (no renderiza). Si cambias las instrucciones, " +
      "repite solo la parte de IA. «desde» fuerza a repetir un paso y los siguientes (la descripción de fotogramas solo si la eliges). " +
      "Si el proyecto tenía retoques a mano, se guarda una copia como «proyecto anterior»."),
      el("div", { class: "fila-btn" },
        el("button", { onclick: () => $("#registro").classList.remove("oculto") }, "Ver registro")));
    const selector = (clave, vacio) => el("select", { onchange: (e) => { st[clave] = e.target.value; } },
      el("option", { value: "" }, vacio), st.pasos.map((x) => el("option", { value: x.nombre, selected: st[clave] === x.nombre }, x.nombre)));
    add(p, el("h3", {}, "Repetir pasos"),
      el("div", { class: "fila4", style: "grid-template-columns:1fr 1fr" },
        el("label", {}, el("span", {}, "desde"), selector("ejDesde", "(lo que falte)")),
        el("label", {}, el("span", {}, "hasta"), selector("ejHasta", "(proyecto)"))),
      el("div", { class: "fila-btn" }, el("button", { class: "primario", onclick: ejecutar }, "▶ Ejecutar")));
  }

  // ------------------------------------------------------------ análisis en directo
  // Mientras juegas solo se guardan fotogramas y audio (sin IA). Al finalizar, el servidor busca los vídeos de OBS,
  // se sincroniza con ellos y analiza hasta el diario; los cortes se piden después con el prompt.
  async function consultarDirecto() {
    clearTimeout(st.dir.temp);
    const antes = st.dir.estado?.activa;
    try { st.dir.estado = await api("/api/directo/estado"); } catch { st.dir.estado = null; }
    const d = st.dir.estado, activa = !!d?.activa;
    const rec = $("#rec");
    rec.classList.toggle("oculto", !activa);
    if (activa) rec.textContent = `● REC ${hms(d.segundos)}`;
    if (activa !== antes) pintarInspector();
    else if (st.pestana === "directo") actualizarDirecto();
    if (activa) st.dir.temp = setTimeout(consultarDirecto, 1000);
  }

  function actualizarDirecto() {
    const d = st.dir.estado;
    if (!d?.activa || !$("#dir-tiempo")) return;
    $("#dir-tiempo").textContent = hms(d.segundos);
    $("#dir-fotos").textContent = String(d.fotogramas);
    for (const k of ["micro", "juego"]) {
      const db = d.niveles?.[k], barra = $(`#dir-nivel-${k}`);
      if (!barra) continue;
      barra.style.width = `${db == null ? 0 : limitar((db + 60) / 60, 0, 1) * 100}%`;
      barra.classList.toggle("alto", db != null && db > -3);
      $(`#dir-db-${k}`).textContent = db == null ? "—" : `${db.toFixed(0)} dB`;
    }
    if (d.ultimo && d.ultimo !== st.dir.ultimoT) {
      st.dir.ultimoT = d.ultimo;
      $("#dir-foto").src = `/api/directo/fotograma?n=${encodeURIComponent(d.ultimo)}`;
    }
    $("#dir-avisos").textContent = d.avisos.join(" · ");
  }

  async function buscarDispositivos() {
    try { st.dir.disp = await api("/api/directo/dispositivos"); } catch (e) { tostada(e.message, true); }
    pintarInspector();
  }

  async function iniciarDirecto() {
    const dr = sec("directo");
    if (!dr.video || !dr.micro || !dr.juego) return tostada("Elige los tres dispositivos", true);
    if (!String(dr.carpeta_obs || "").trim()) return tostada("Indica la carpeta donde OBS guarda las grabaciones", true);
    if (hayCambios() && !(await guardar())) return;
    try {
      const r = await api("/api/directo/iniciar", {});
      await cargar(false);  // se ha creado y abierto el proyecto de la partida
      st.pestana = "directo";
      tostada(`Capturando en el proyecto «${r.proyecto.nombre}». Juega con normalidad: no se usa la IA hasta que finalices.`, false, 6000);
    } catch (e) { return tostada(e.message, true, 8000); }
    consultarDirecto();
  }

  async function finalizarDirecto() {
    if (!confirm("¿Finalizar el análisis en directo?\n\nLa captura queda guardada en el proyecto. Detén también la grabación de OBS.")) return;
    try {
      const r = await api("/api/directo/finalizar", {});
      await consultarDirecto();
      pintarInspector();
      if (r.preparando) abrirRegistro();
      else tostada(`Captura guardada en «${r.proyecto.nombre}». Prepárala aquí o abre el proyecto en otro PC.`, false, 8000);
    } catch (e) { tostada(e.message, true); }
  }

  async function prepararDirecto() {
    if (hayCambios() && !(await guardar())) return;
    try { await api("/api/directo/preparar", {}); abrirRegistro(); } catch (e) { tostada(e.message, true, 6000); }
  }

  async function cambiarCarpetaProyectos() {
    const c = await explorar("carpeta", "Carpeta donde se crean los proyectos (en este PC)", false, st.dir.estado?.carpeta_proyectos || "");
    if (!c) return;
    try { await api("/api/ajustes", { carpeta_proyectos: c }); } catch (e) { return tostada(e.message, true); }
    consultarDirecto().then(pintarInspector);
  }

  function panelDirecto(p) {
    const d = st.dir.estado, dr = sec("directo");
    add(p, el("h3", {}, "Análisis en directo"),
      el("div", { class: "ayuda", style: "margin-bottom:8px" },
        "Mientras juegas solo guarda un fotograma cada pocos segundos (de la cámara virtual de OBS) y el audio del micro y del juego: " +
        "sin IA, casi sin consumo y sin grabar vídeo (lo graba OBS). Al finalizar busca las grabaciones de OBS, se sincroniza con ellas " +
        "y analiza la partida. Después escribes el prompt y se crean los cortes."));
    if (d?.activa) {
      add(p, el("div", { class: "tarjeta directo-vivo" },
        el("div", { class: "dir-cab" }, el("span", { class: "punto-rec" }), el("b", { id: "dir-tiempo" }, hms(d.segundos)),
          el("span", { class: "tenue" }, " · fotogramas: "), el("b", { id: "dir-fotos" }, String(d.fotogramas))),
        el("img", { id: "dir-foto", class: "dir-foto", alt: "" }),
        ...["micro", "juego"].map((k) => el("div", { class: "dir-nivel" },
          el("span", {}, k === "micro" ? "🎙 Micro" : "🎮 Juego"),
          el("div", { class: "medidor" }, el("i", { id: `dir-nivel-${k}` })), el("span", { id: `dir-db-${k}`, class: "tenue" }, "—"))),
        el("div", { id: "dir-avisos", class: "ayuda", style: "color:var(--peligro)" }),
        el("div", { class: "tenue", style: "font-size:11px;margin-top:6px" }, `${d.dispositivos?.video} · ${d.dispositivos?.micro} · ${d.dispositivos?.juego}`)),
        el("div", { class: "fila-btn" }, el("button", { class: "peligro", onclick: finalizarDirecto }, "■ Finalizar")));
      st.dir.ultimoT = null;
      actualizarDirecto();
    } else {
      const disp = st.dir.disp;
      const selector = (clave, tipo, etq) => {
        const val = dr[clave] || "", ops = disp ? disp[tipo] : [];
        const lista = val && !ops.includes(val) ? [val, ...ops] : ops;
        return el("div", { class: "campo" }, el("label", {}, etq),
          el("select", { onchange: (e) => { dr[clave] = e.target.value; marcarSucio(); } },
            el("option", { value: "" }, disp ? "(elige)" : "(pulsa «Buscar dispositivos»)"),
            lista.map((o) => el("option", { value: o, selected: o === val }, o + (disp && !ops.includes(o) ? " (no conectado)" : "")))));
      };
      add(p, el("h3", {}, "Dispositivos"),
        el("div", { class: "fila-btn" }, el("button", { onclick: buscarDispositivos }, "↻ Buscar dispositivos")),
        selector("video", "video", "🎥 Vídeo (cámara virtual de OBS: juego + facecam)"),
        selector("micro", "audio", "🎙 Micro"),
        selector("juego", "audio", "🎮 Audio del juego"),
        el("div", { class: "ayuda" }, "En OBS: Iniciar cámara virtual. El micro y el juego son dos dispositivos de audio distintos."),
        el("h3", {}, "Grabaciones de OBS"),
        campo(["directo", "carpeta_obs", "Carpeta donde OBS guarda los vídeos", "text", "Aquí se buscan al terminar, por la fecha y hora del nombre."]),
        campo(["directo", "formato_nombre", "Formato del nombre", "text", "%Y-%m-%d %H-%M-%S = «2026-11-20 17-50-57.mp4» (el de OBS por defecto). Los cortes cada 30 min de OBS se encadenan solos."]),
        campo(["fotogramas", "intervalo_s", "Un fotograma cada (s)", "number", "Lo mismo que en la pestaña Facecam."]),
        el("div", { class: "ayuda" }, "Las pistas de micro y juego dentro de los vídeos de OBS (pestaña Entrada) se usan para sincronizar y para el render."),
        el("div", { class: "fila-btn" }, el("button", { class: "primario", onclick: iniciarDirecto }, "● Iniciar análisis en directo")));
    }
    if (!d?.activa) {
      add(p, el("div", { class: "campo check" },
        el("input", { type: "checkbox", checked: !!dr.preparar_al_finalizar, onchange: (e) => { dr.preparar_al_finalizar = e.target.checked; marcarSucio(); } }),
        el("div", {}, el("label", {}, "Al finalizar, preparar y analizar en este PC"),
          el("div", { class: "ayuda" }, "Desmárcalo si el análisis y el render se hacen en otro PC: solo se guarda la captura en el proyecto."))),
        el("div", { class: "campo" }, el("label", {}, "Los proyectos en directo se crean en (este PC)"),
          el("div", { class: "fila-ruta" }, el("input", { value: d?.carpeta_proyectos || "", readonly: true }),
            el("button", { onclick: cambiarCarpetaProyectos }, "Cambiar…"))));
    }
    // La captura del proyecto abierto (si es un proyecto en directo)
    const pc = d?.proyecto_captura;
    if (pc && !d?.activa) {
      const estado = d.analizado ? "analizada" : d.preparado ? "preparada (falta terminar el análisis)" : "capturada, sin preparar";
      add(p, el("h3", {}, "Captura de este proyecto"),
        el("div", { class: "tarjeta" },
          el("b", {}, `${hms(pc.duracion)} · ${pc.fotogramas} fotogramas`), el("br"),
          el("span", { class: "tenue" }, estado + (pc.videos.length ? ` · ${pc.videos.length} vídeo(s) de OBS` : "") +
            (pc.sincronizado ? ` · sincronizada por ${pc.sincronizado}` : "")),
          pc.inicio ? el("div", { class: "tenue", style: "font-size:11px" }, `Empezó: ${new Date(pc.inicio * 1000).toLocaleString()}`) : null),
        d.analizado ? el("div", { class: "ayuda" }, "Ya está analizada: escribe el prompt y pulsa ▶ Analizar para crear los cortes.") : null,
        el("div", { class: "fila-btn" },
          el("button", { class: d.analizado ? "" : "primario", onclick: prepararDirecto, title: "Busca los vídeos de OBS, sincroniza y analiza lo que falte" },
            d.preparado ? "↻ Preparar de nuevo en este PC" : "▶ Preparar y analizar en este PC")),
        el("div", { class: "ayuda" }, "¿En otro PC? Copia o comparte la carpeta del proyecto y ábrela allí (📁 → Abrir proyecto). " +
          "Te pedirá las rutas que no existan en ese PC (por ejemplo, la carpeta de OBS)."));
    }
  }

  function abrirRegistro() {
    st.lineaReg = 0;
    $("#registro-texto").textContent = "";
    $("#registro").classList.remove("oculto");
    seguir();
  }

  // ------------------------------------------------------------ guardar, ejecutar y renderizar
  async function guardarConfig() {
    try {
      const d = await api("/api/config", { datos: st.datos, videos: st.videos.map((v) => v.ruta) });
      st.pasos = d.estado;
      marcarSucio(false);
      return true;
    } catch (e) { tostada(e.message, true, 6000); return false; }
  }

  async function guardarProyecto() {
    if (!st.ed.datos?.proyecto) return true;
    try {
      const d = await api("/api/proyecto", { regiones: st.ed.regiones });
      st.ed.datos.proyecto = d.proyecto;
      marcarEdSucio(false);
      if (st.pestana === "region") pintarInspector();
      return true;
    } catch (e) { tostada(e.message, true, 6000); return false; }
  }

  async function guardar() {
    const conf = st.sucio, proy = st.ed.sucio, caps = st.cap.sucio;
    if (!conf && !proy && !caps) return tostada("No hay cambios que guardar"), true;
    if (conf && !(await guardarConfig())) return false;
    if (proy && !(await guardarProyecto())) return false;
    if (caps && !(await guardarCapitulos())) return false;  // después del proyecto: sus tiempos dependen del montaje
    const que = [conf && "configuración", proy && "proyecto", caps && "capítulos"].filter(Boolean).join(", ");
    tostada(`Guardado: ${que}`);
    return true;
  }

  async function restaurar(cual) {
    const txt = cual === "ia" ? "la propuesta original de la IA" : "el proyecto anterior";
    if (!confirm(`¿Sustituir el proyecto actual por ${txt}?`)) return;
    try {
      await api("/api/proyecto/restaurar", { cual });
      await cargarProyecto();
      tostada("Proyecto restaurado");
    } catch (e) { tostada(e.message, true); }
  }

  async function lanzar(desde, hasta) {
    if (!st.videos.length) return tostada("Añade primero un vídeo", true);
    pausar();
    if (hayCambios() && !(await guardar())) return;
    try {
      await api("/api/ejecutar", { desde, hasta });
    } catch (e) { return tostada(e.message, true); }
    st.lineaReg = 0;
    $("#registro-texto").textContent = "";
    $("#registro").classList.remove("oculto");
    seguir();
  }
  const ejecutar = async () => { await lanzar(st.ejDesde, st.ejHasta); st.ejDesde = ""; st.ejHasta = ""; };
  function renderizar() {
    if (!st.ed.datos?.proyecto) return tostada("Todavía no hay proyecto que renderizar", true);
    if (!st.ed.regiones.length) return tostada("El proyecto no tiene ninguna región", true);
    lanzar("render", "");
  }

  async function seguir() {
    const d = await api(`/api/ejecucion?desde=${st.lineaReg}`).catch(() => null);
    if (!d) return setTimeout(seguir, 1500);
    if (d.lineas.length) {
      const pre = $("#registro-texto");
      const abajo = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 5;
      pre.textContent += d.lineas.join("\n") + "\n";
      if (abajo) pre.scrollTop = pre.scrollHeight;
      st.lineaReg = d.total;
    }
    $("#btn-detener").classList.toggle("oculto", !d.activa);
    $("#btn-ejecutar").disabled = $("#btn-render").disabled = d.activa;
    $("#estado-ej").textContent = d.activa ? "en marcha…" : d.codigo === 0 ? "terminado ✓" : d.codigo === null ? "" : `error (código ${d.codigo})`;
    if (d.activa) { setTimeout(seguir, 700); return; }
    if (d.tipo === "directo") {
      // La preparación cambia los vídeos y la carpeta de trabajo del config: se recarga todo
      await cargar().catch((e) => tostada("No se pudo recargar: " + e.message, true));
      consultarDirecto();
      if (d.codigo === 0) tostada("Partida analizada. Escribe en Prompt lo que quieres sacar y pulsa ▶ Analizar.", false, 8000);
      return;
    }
    const c = await api("/api/config").catch(() => null);
    if (c) st.pasos = c.estado;
    if (d.tipo === "capitulos") {
      await cargarProyecto();
      if (d.codigo === 0 && st.cap.lista.length) {
        if (!enEdicion() && hayAnalisis()) cambiarModo("edicion");
        st.pestana = "capitulos";
        pintarInspector();
        tostada(`${st.cap.lista.length} capítulos listos: revisa los títulos y los tiempos y guarda.`, false, 6000);
      }
      return;
    }
    // El proceso puede haber creado o regenerado el proyecto, o terminado el análisis
    const firma = (x) => `${x?.proyecto?.guardado ?? ""}|${x?.diario?.length ?? 0}`;
    const antes = firma(st.ed.datos);
    const d2 = await api("/api/proyecto").catch(() => null);
    if (d2 && firma(d2) !== antes && (d2.proyecto || d2.diario?.length)) {
      await cargarProyecto();
      if (!enEdicion()) cambiarModo("edicion");
      if (d2.proyecto) { st.pestana = "region"; pintarInspector(); }
      tostada(d2.proyecto ? "Proyecto de edición listo: revísalo en la línea de tiempo." : "Análisis listo: escribe el prompt y pulsa ▶ Analizar.");
    } else pintarInspector();
  }

  // ------------------------------------------------------------ proyectos
  // Cada proyecto es una carpeta con proyecto.toml (su configuración) y su trabajo. Se puede crear en un PC
  // (p. ej. el de grabación, en directo) y abrir en otro: las rutas que no existan se preguntan.
  async function dialogoProyectos() {
    const dlg = $("#dlg-proyectos");
    let d;
    try { d = await api("/api/proyectos"); } catch (e) { return tostada(e.message, true); }
    $("#pr-carpeta").value = d.carpeta_proyectos;
    $("#pr-nombre").value = "";
    const ul = $("#pr-recientes");
    ul.innerHTML = "";
    for (const r of d.recientes) {
      const actual = r.ruta === d.actual.ruta;
      ul.append(el("li", {
        class: (r.existe ? "" : "falta ") + (actual ? "actual" : ""), title: r.ruta,
        onclick: () => { if (r.existe && !actual) { dlg.close(); abrirProyecto(r.ruta); } },
      }, el("span", {}, `${r.tipo === "directo" ? "🔴" : "🎞"} ${r.nombre}${actual ? " (abierto)" : ""}${r.existe ? "" : " — no se encuentra"}`),
      el("span", { class: "tenue" }, r.ruta)));
    }
    if (!d.recientes.length) ul.append(el("li", { class: "tenue" }, "(ninguno)"));
    $("#pr-abrir").onclick = async () => {
      const r = await explorar("proyecto", "Abrir proyecto");
      if (r) { dlg.close(); abrirProyecto(r); }
    };
    $("#pr-examinar").onclick = async () => {
      const c = await explorar("carpeta", "Dónde crear el proyecto", false, $("#pr-carpeta").value);
      if (c) $("#pr-carpeta").value = c;
    };
    $("#pr-crear").onclick = async () => {
      if (!(await descartarCambios())) return;
      try {
        const r = await api("/api/proyectos/nuevo", { nombre: $("#pr-nombre").value, carpeta: $("#pr-carpeta").value });
        dlg.close();
        await recargarTodo();
        st.pestana = "entrada";
        if (enEdicion()) cambiarModo("fuentes"); else pintarInspector();
        tostada(`Proyecto «${r.proyecto.nombre}» creado: añade los vídeos de la sesión.`, false, 5000);
      } catch (e) { tostada(e.message, true, 6000); }
    };
    dlg.showModal();
  }

  async function descartarCambios() {
    if (!hayCambios()) return true;
    if (confirm("Hay cambios sin guardar en este proyecto. ¿Guardarlos antes de cambiar de proyecto?\n\nAceptar = guardar · Cancelar = descartarlos"))
      return await guardar();
    return true;
  }

  async function recargarTodo() {
    pausar();
    marcarSucio(false); marcarEdSucio(false); marcarCapSucio(false);
    st.cap = { lista: [], base: null, sel: null, sucio: false, anterior: false, generado: "", clic: null };
    st.ed = { datos: null, regiones: [], vista: st.ed.vista, sel: null, hist: [], fut: [], sucio: false, cache: null, total: 0, arrastre: false };
    st.t = 0; st.tModo = { fuentes: 0, edicion: 0 }; st.sel = null; st.externos = {};
    if (enEdicion()) st.modo = "fuentes";
    await cargar();
    consultarDirecto();
  }

  async function abrirProyecto(ruta) {
    if (!(await descartarCambios())) return;
    try {
      const r = await api("/api/proyectos/abrir", { ruta });
      await recargarTodo();
      tostada(`Proyecto «${r.proyecto.nombre}» abierto`);
    } catch (e) { tostada(e.message, true, 6000); }
  }

  // Pide una ruta nueva por cada ruta del proyecto que no existe en este PC. Devuelve true si se cambió alguna.
  function pedirRutas(faltan) {
    return new Promise((resolver) => {
      const dlg = $("#dlg-rutas"), lista = $("#rutas-lista");
      lista.innerHTML = "";
      const carpetaDe = (r) => r.replace(/[\\/][^\\/]*$/, "");
      const nombreDe = (r) => r.split(/[\\/]/).pop();
      const filas = faltan.map((f) => {
        const input = el("input", { placeholder: f.tipo === "carpeta" ? "Nueva carpeta" : "Nueva ruta del archivo" });
        const marca = el("span", { class: "mal" }, "✗");
        const fila = { f, input, marca, ok: false };
        const comprobar = async (propagar) => {
          const v = input.value.trim().replace(/^"|"$/g, "");
          if (!v) { fila.ok = false; marca.className = "mal"; marca.textContent = "✗"; return; }
          const r = await api(`/api/existe?tipo=${f.tipo}&ruta=${encodeURIComponent(v)}`).catch(() => ({ existe: false }));
          fila.ok = r.existe;
          marca.className = r.existe ? "ok" : "mal";
          marca.textContent = r.existe ? "✓" : "✗ no existe";
          if (r.existe && propagar) await propagarCarpeta(fila, v);
          actualizarEstado();
        };
        input.onchange = () => comprobar(true);
        const examinar = el("button", {
          type: "button",
          onclick: async () => {
            const tipo = f.tipo === "carpeta" ? "carpeta" : f.id.startsWith("entrada.videos") ? "video" : "audio";
            const r = await explorar(tipo, `${f.etiqueta}: ${nombreDe(f.ruta)}`, false, input.value ? carpetaDe(input.value) : "");
            if (r) { input.value = r; comprobar(true); }
          },
        }, "Examinar…");
        lista.append(el("div", { class: "ruta-fila" },
          el("div", {}, el("b", {}, f.etiqueta), " ", marca),
          el("div", { class: "vieja", title: "Ruta guardada en el proyecto" }, f.absoluta || f.ruta),
          el("div", { class: "fila-ruta" }, input, examinar)));
        return fila;
      });
      // Si un archivo estaba en la carpeta X y ahora está en Y, prueba Y para los demás que estaban en X
      async function propagarCarpeta(origen, nueva) {
        const vieja = carpetaDe(origen.f.absoluta || origen.f.ruta);
        const destino = origen.f.tipo === "carpeta" ? nueva : carpetaDe(nueva);
        for (const otra of filas) {
          if (otra === origen || otra.ok || otra.input.value) continue;
          const v = otra.f.absoluta || otra.f.ruta;
          let candidata = null;
          if (origen.f.tipo !== "carpeta" && carpetaDe(v) === vieja) candidata = `${destino}\\${nombreDe(v)}`;
          if (!candidata) continue;
          const r = await api(`/api/existe?tipo=${otra.f.tipo}&ruta=${encodeURIComponent(candidata)}`).catch(() => ({ existe: false }));
          if (r.existe) { otra.input.value = candidata; otra.ok = true; otra.marca.className = "ok"; otra.marca.textContent = "✓ (misma carpeta)"; }
        }
      }
      const actualizarEstado = () => {
        const n = filas.filter((x) => x.ok).length;
        $("#rutas-estado").textContent = `${n} de ${filas.length} resueltas`;
      };
      actualizarEstado();
      let aplicado = false;
      $("#rutas-aplicar").onclick = async () => {
        const cambios = {};
        for (const x of filas) if (x.input.value.trim()) cambios[x.f.id] = x.input.value.trim().replace(/^"|"$/g, "");
        if (!Object.keys(cambios).length) return dlg.close();
        try {
          const r = await api("/api/proyectos/rutas", { cambios });
          aplicado = true;
          dlg.close();
          if (r.faltan.length) tostada(`Quedan ${r.faltan.length} ruta(s) sin resolver`, true, 6000);
          else tostada("Rutas actualizadas");
        } catch (e) { tostada(e.message, true, 6000); }
      };
      dlg.onclose = () => resolver(aplicado);
      dlg.showModal();
    });
  }


  // ------------------------------------------------------------ explorador de archivos
  // Con varios = true devuelve una lista de rutas en el orden en que se marcaron (o null); si no, una ruta.
  // tipo: video | audio | proyecto (.toml) | carpeta (se elige la carpeta abierta). inicio: carpeta donde empezar.
  function explorar(tipo, titulo, varios = false, inicio = "") {
    return new Promise((resolver) => {
      const dlg = $("#explorador"), lista = $("#exp-lista"), rutaIn = $("#exp-ruta");
      const aceptar = $("#exp-aceptar"), limpiar = $("#exp-limpiar");
      $("#exp-titulo").textContent = titulo;
      const esCarpeta = tipo === "carpeta";
      $("#exp-ayuda").textContent = esCarpeta ? "Entra en la carpeta y pulsa «Elegir esta carpeta» (o pega la ruta arriba)."
        : tipo === "proyecto" ? "Doble clic en proyecto.toml (o en cualquier .toml de configuración)."
        : varios ? "Clic para marcar varios: se añaden en el orden en que los marques (puedes cambiar de carpeta). Doble clic = añadir ya."
        : "Doble clic en un archivo para elegirlo. También puedes pegar la ruta completa arriba.";
      let padre = null, elegido = null;
      const marcados = [];  // rutas completas, en orden de selección
      const cerrar = (valor) => { elegido = valor; dlg.close(); };
      const pintarMarcas = () => {
        lista.querySelectorAll("li[data-ruta]").forEach((li) => {
          const i = marcados.indexOf(li.dataset.ruta);
          li.classList.toggle("elegido", i >= 0);
          li.querySelector(".orden")?.remove();
          if (i >= 0) li.prepend(el("span", { class: "orden" }, String(i + 1)));
        });
        aceptar.classList.toggle("oculto", !esCarpeta && (!varios || !marcados.length));
        limpiar.classList.toggle("oculto", !varios || !marcados.length);
        aceptar.textContent = esCarpeta ? "Elegir esta carpeta"
          : marcados.length === 1 ? "Añadir 1 vídeo" : `Añadir ${marcados.length} vídeos en este orden`;
      };
      const abrir = async (ruta) => {
        try {
          const d = await api(`/api/explorar?tipo=${tipo}&ruta=${encodeURIComponent(ruta || "")}`);
          rutaIn.value = d.ruta; padre = d.padre;
          try { if (d.ruta) localStorage.setItem("exp-" + tipo, d.ruta); } catch { /* sin almacenamiento */ }
          lista.innerHTML = "";
          const unir = (n) => d.ruta ? d.ruta.replace(/[\\/]$/, "") + "\\" + n : n;
          d.carpetas.forEach((c) => lista.append(el("li", { onclick: () => abrir(unir(c)) }, "📁", c)));
          d.archivos.forEach((a) => {
            const r = unir(a.nombre);
            const li = el("li", { "data-ruta": r }, { video: "🎞", proyecto: "📄" }[tipo] || "🎵", a.nombre, el("span", { class: "tam" }, tam(a.tamano)));
            if (varios) {
              li.onclick = () => {
                const i = marcados.indexOf(r);
                if (i >= 0) marcados.splice(i, 1); else marcados.push(r);
                pintarMarcas();
              };
              li.ondblclick = () => { if (!marcados.includes(r)) marcados.push(r); cerrar([...marcados]); };
            } else li.ondblclick = () => cerrar(r);
            lista.append(li);
          });
          if (!d.carpetas.length && !d.archivos.length) lista.append(el("li", { class: "tenue" }, "(vacío)"));
          pintarMarcas();
        } catch (e) { tostada(e.message, true); }
      };
      $("#exp-subir").onclick = () => padre && abrir(padre);
      aceptar.onclick = () => cerrar(esCarpeta ? rutaIn.value.trim() : [...marcados]);
      limpiar.onclick = () => { marcados.length = 0; pintarMarcas(); };
      rutaIn.onkeydown = (e) => {
        if (e.key !== "Enter") return;
        e.preventDefault();
        const v = rutaIn.value.trim().replace(/^"|"$/g, "");
        if (!esCarpeta && /\.[a-z0-9]{2,4}$/i.test(v)) cerrar(varios ? [...marcados.filter((m) => m !== v), v] : v); else abrir(v);
      };
      dlg.onclose = () => resolver(elegido);
      let ultima = inicio;
      try { ultima = ultima || localStorage.getItem("exp-" + tipo) || ""; } catch { /* sin almacenamiento */ }
      abrir(ultima);
      dlg.showModal();
    });
  }

  // ------------------------------------------------------------ eventos globales
  function iniciar() {
    $("#btn-guardar").onclick = guardar;
    $("#btn-proyecto").onclick = dialogoProyectos;
    $("#btn-ejecutar").onclick = ejecutar;
    $("#btn-render").onclick = renderizar;
    $("#btn-detener").onclick = () => api("/api/detener", {}).catch(() => {});
    $("#btn-facecam").onclick = () => { modoFacecam(); st.pestana = "facecam"; pintarInspector(); };
    $("#btn-play").onclick = () => (rep.activo ? pausar() : reproducir());
    $("#btn-deshacer").onclick = deshacer;
    $("#btn-rehacer").onclick = rehacer;
    $("#btn-cortar").onclick = cortarEnCabezal;
    $("#btn-quitar").onclick = () => quitarRegion();
    $("#vista").onchange = (e) => { st.ed.vista = e.target.value; invalidar(); pausar(); st.t = 0; pintarTodo(); };
    document.querySelectorAll("#modos button").forEach((b) => b.onclick = () => cambiarModo(b.dataset.modo));
    document.querySelectorAll(".paso").forEach((b) => b.onclick = () => irA(st.t + +b.dataset.paso, true, true));
    $("#tc").onkeydown = (e) => { if (e.key === "Enter") { irA(aSeg(e.target.value), true, true); e.target.blur(); } };
    addEventListener("keydown", (e) => {
      const ctrl = e.ctrlKey || e.metaKey;
      if (ctrl && e.key.toLowerCase() === "s") { e.preventDefault(); guardar(); return; }
      if (e.target.closest("input, textarea, select") || document.querySelector("dialog[open]")) return;
      if (ctrl && e.key.toLowerCase() === "z" && enEdicion()) { e.preventDefault(); e.shiftKey ? rehacer() : deshacer(); return; }
      if (ctrl && e.key.toLowerCase() === "y" && enEdicion()) { e.preventDefault(); rehacer(); return; }
      if (e.key === " ") { e.preventDefault(); rep.activo ? pausar() : reproducir(); return; }
      if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
        e.preventDefault();
        irA(st.t + (e.key === "ArrowLeft" ? -1 : 1) * (e.shiftKey ? 10 : 1), false, true);
      } else if (e.key === "f" || e.key === "F") { modoFacecam(); st.pestana = "facecam"; pintarInspector(); }
      else if (e.key === "Escape" && st.marcando) { modoFacecam(false); pintarInspector(); }
      else if (e.key === "Home") irA(0, true, true);
      else if (e.key === "End") irA(tiempoTotal(), true, true);
      else if (enEdicion() && (e.key === "Delete" || e.key === "Backspace")) {
        e.preventDefault();
        if (st.pestana === "capitulos" && st.cap.sel) quitarCapitulo(); else quitarRegion();
      }
      else if (enEdicion() && (e.key === "c" || e.key === "C") && !ctrl) { e.preventDefault(); anadirCapitulo(); }
      else if (enEdicion() && (e.key === "s" || e.key === "S") && !ctrl) cortarEnCabezal();
      else if (enEdicion() && e.key === "[") bordeAlCabezal("i");
      else if (enEdicion() && e.key === "]") bordeAlCabezal("f");
    });
    addEventListener("beforeunload", (e) => { if (hayCambios()) { e.preventDefault(); e.returnValue = ""; } });
    let temp;
    addEventListener("resize", () => { clearTimeout(temp); temp = setTimeout(() => { ajustarLienzo(); pintarLinea(); pedirFotograma(); }, 150); });
    iniciarArrastreFacecam();
    iniciarArrastreLinea();
    iniciarReproductor();
    cargar().catch((e) => tostada("No se pudo cargar: " + e.message, true, 10000));
    consultarDirecto();
    // Si al abrir la página hay una ejecución en marcha (p. ej. preparando una sesión en directo), se sigue
    api("/api/ejecucion?desde=0").then((e) => { if (e.activa) abrirRegistro(); }).catch(() => {});
  }

  document.addEventListener("DOMContentLoaded", iniciar);
  return {
    anadirVideo, anadirAudioExterno, cerrarRegistro: () => $("#registro").classList.add("oculto"),
    abrirProyecto, _st: () => st,  // _st: para depurar desde la consola
    irDirecto: () => { st.pestana = "directo"; pintarInspector(); if (!st.dir.disp) buscarDispositivos(); },
  };
})();
