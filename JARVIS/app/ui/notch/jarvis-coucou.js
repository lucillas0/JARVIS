// Conecta el island real de Coucou con el Cerebro de JARVIS.
//
// Coucou lee la actividad de los hooks de Claude Code por Tauri. Aqui se
// alimenta de los eventos que JARVIS ya recibe por el WebSocket del cerebro:
// cada 'tool' entra como paso del ticker, cada estado cambia el de Mochi, y el
// chat es el del cerebro (Bridge.chatSend ya lo hace).
//
// Se carga despues de main.js del repo, que es quien crea la isla.

import { Bridge, emiteEvento } from "./coucou/_js/core/bridge.js";
import { State } from "./coucou/_js/core/state.js";
import { activa, fijaFoco, montaMascotas, montaAvatares, muestra, sincroniza } from "./jarvis-mascotas.js";

// El brain exige token en el WebSocket (brain/auth.py). En el notch lo pide
// el proceso principal por el preload; el "?" se resuelve solo cuando llega.
let _qs = "?";
const CEREBRO = "ws://127.0.0.1:8000/ws";
const MAIN = "jarvis";

// El raton lo lleva followPageCursor de Coucou, leyendo los mousemove de la
// propia pagina (Bridge.boot devuelve cursorPoll:false para que lo haga).
//
// Ojo con 'pointer-inside': ese flag solo existe para Linux, donde el compositor
// dice si el puntero esta sobre la capa. Si aqui se le pasa false, onCursor
// descarta toda posicion y la isla no vuelve a abrirse nunca.
function enganchaAtajos() {
  const api = globalThis.jarvisNotchAPI;
  if (!api) return;
  // Win+Shift+J y el menu: sacar la isla de la pausa y abrirla.
  api.onIslandToggle?.(() => emiteEvento("tray", "open"));
}

// El ticker pinta el verbo tal cual, sin pasar por las traducciones.
const VERBO = {
  Bash: "Ejecuta", PowerShell: "Ejecuta", run_command: "Ejecuta",
  Read: "Lee", view_file: "Lee", read_file: "Lee",
  Write: "Escribe", write_to_file: "Escribe",
  Edit: "Edita", replace_file_content: "Edita", str_replace: "Edita",
  Glob: "Busca", Grep: "Busca", search: "Busca",
  WebSearch: "Busca en la web", search_web: "Busca en la web",
  WebFetch: "Lee la web", read_url_content: "Lee la web",
  TodoWrite: "Tareas", Task: "Agente", LS: "Lista",
  NotebookEdit: "Cuaderno",
  view: "Lee", read: "Lee", write: "Escribe", edit: "Edita",
  glob: "Busca", grep: "Busca", bash: "Ejecuta",
};

const ESTADO = {
  idle: "idle", trabajando: "working", working: "working",
  pensando: "thinking", thinking: "thinking",
  buscando: "searching", searching: "searching",
  pregunta: "question", question: "question",
  permiso: "approval", approval: "approval",
  error: "error", fallo: "error",
  terminado: "finished", finished: "finished", done: "finished",
  dormido: "sleeping", sleeping: "sleeping",
  mareado: "dizzy", dizzy: "dizzy",
  limite: "ratelimit", ratelimit: "ratelimit",
};

function normaliza(s) {
  return String(s == null ? "" : s).trim().toLowerCase();
}

function conecta() {
  let ws;
  if (_qs === "?" && window.jarvisNotchNet) {
    window.jarvisNotchNet.query().then((q) => { _qs = q || ''; conecta(); })
      .catch(() => { _qs = ''; conecta(); });
    return;
  }
  try { ws = new WebSocket(CEREBRO + _qs); } catch (e) { return; }

  ws.onclose = () => setTimeout(conecta, 4000);
  ws.onerror = () => { /* onclose reintenta */ };
  ws.onopen = () => {
    State.setFocus(MAIN);
    State.updateTask(MAIN, "idle");
  };

  ws.onmessage = (ev) => {
    let m;
    try { m = JSON.parse(ev.data); } catch (e) { return; }
    if (!m || typeof m !== "object") return;
    if (m.type === "desktop_wake" && m.source === "clap") {
      void window.jarvisNotchAPI?.openBoard?.().catch((e) => {
        console.warn("[JARVIS] No pude abrir Win+J por palmadas:", e.message);
      });
      return;
    }

    // Herramienta: un paso mas del ticker.
    if (m.type === "tool" && m.tool) {
      ensure();
      const label = VERBO[m.tool] || "Agente";
      const detail = m.detail || m.file || m.path || m.command || "";
      State.appendStep(MAIN, paso(label, detail));
      State.updateTask(MAIN, ESTADO[m.state] || "working");
      Bridge.setCollapsed(false);
      return;
    }

    // Evento generico del cerebro.
    const ev2 = m.event || m.name;
    const datos = (m.data && typeof m.data === "object") ? m.data : m;
    if (!ev2) return;

    if (ev2 === "action_status") {
      ensure();
      const estado = ESTADO[normaliza(datos.estado || datos.status)] || null;
      if (estado) State.updateTask(MAIN, estado);
      const herramienta = datos.herramienta || datos.tool;
      if (herramienta && !datos.terminado) {
        State.appendStep(MAIN, paso(VERBO[herramienta] || "Agente", datos.detalle || datos.detail || ""));
      }
      if (datos.terminado) {
        State.updateTask(MAIN, "finished");
        State.setPillBadge(MAIN, "finished");
        State.notify();
      }
    } else if (ev2 === "action_approval" || ev2 === "approval" || ev2 === "permission") {
      // Coucou espera una estructura propia; se le pasa la que el repo usa.
      try {
        State.beginApproval({
          requestId: String(datos.request_id || datos.id || ""),
          sessionId: MAIN,
          pillId: MAIN,
          tool: datos.herramienta || datos.tool || "",
          command: datos.comando || datos.command || datos.detalle || "",
          questions: datos.preguntas || datos.questions,
        });
        Bridge.setCollapsed(false);
      } catch (e) { /* si no encaja, el aviso se pierde */ }
    } else if (ev2 === "action_result" || ev2 === "result") {
      State.updateTask(MAIN, ESTADO[normaliza(datos.estado)] || "finished");
    }
  };
}

/** JARVIS entra por el catalogo de pastillas, no se inserta a mano: si se
 *  insertara aqui se veria duplicado. Solo se crea si aun no esta. */
function ensure() {
  if (State.tasks.some((t) => t.id === MAIN)) return;
  State.upsertWorkspacePill(MAIN, "JARVIS", "");
  if (!State.focusId) State.setFocus(MAIN);
}

function paso(verb, detail) {
  return detail ? verb + " · " + detail : verb;
}

// ── Pastillas con su estado real ───────────────────────────────────────────
// Coucou pregunta a sus hooks que agente esta vivo. JARVIS pregunta al cerebro
// que procesos estan corriendo (brain/apps.py) y pone cada mascota a trabajar o
// en reposo segun corresponda.
const consulta = { ultima: {}, tarea: null };

async function miraApps() {
  try {
    // /api/apps pide token desde que el cerebro protege todas sus rutas. Lo da
    // el preload (window.jarvisNotchNet); sin el se sale por el catch de abajo,
    // que es lo que pasaba antes de que existiera la proteccion.
    const t = (window.jarvisNotchNet && window.jarvisNotchNet.token)
      ? (await window.jarvisNotchNet.token()) : '';
    const r = await fetch("http://127.0.0.1:8000/api/apps", {
      cache: "no-store",
      headers: t ? { "X-Jarvis-Token": t } : {},
    });
    const d = await r.json();
    if (!d || !d.ok || !d.apps) return;
    ensure();
    for (const [pastilla, info] of Object.entries(d.agentes || {})) miraAgente(pastilla, info);
    for (const [pastilla, info] of Object.entries(d.apps)) {
      if (d.agentes && d.agentes[pastilla]) continue;
      const tarea = State.tasks.find((t) => t.id === pastilla);
      if (!tarea) continue;
      const antes = consulta.ultima[pastilla];
      const ahora = !!info.activa;
      if (antes === ahora) continue;
      consulta.ultima[pastilla] = ahora;
      State.updateTask(pastilla, ahora ? "working" : "idle");
      // Un paso solo cuando cambia: si no, el ticker se llenaria de ruido.
      if (antes !== undefined) State.appendStep(pastilla, ahora ? "Abierto" : "Cerrado");
    }
    State.notify();
  } catch (e) {
    /* el cerebro no esta: las pastillas se quedan como estaban */
  }
}

/** Lo que hace cada agente de verdad: sus últimas herramientas, no su proceso. */
const vistos = {};
function miraAgente(id, info) {
  const tarea = State.tasks.find((t) => t.id === id);
  if (!tarea) return;
  State.integrations[id] = { data: {}, loaded: true, configured: !info.motivo, error: info.motivo || null };
  const v = vistos[id] || (vistos[id] = { pasos: new Set(), trabajando: false });
  for (const p of info.pasos) {
    if (v.pasos.has(p.id)) continue;
    v.pasos.add(p.id);
    State.appendStep(id, paso(VERBO[p.tool] || String(p.tool).split("__").pop(), p.detalle));
  }
  if (info.trabajando && tarea.state !== "working") State.updateTask(id, "working");
  if (!info.trabajando && v.trabajando) {
    State.updateTask(id, "idle");
    if (State.focusId !== id) State.setPillBadge(id, "finished");
  }
  v.trabajando = info.trabajando;
}

function empiezaMirada() {
  if (consulta.tarea) return;
  miraApps();
  consulta.tarea = setInterval(miraApps, 4000);
}

let focoMascota;
let estadoMascota;
const vistasConMascotas = new Set(["overview", "prompt", "settings", "upload"]);
State.subscribe(() => {
  if (State.mode !== "expanded" || !vistasConMascotas.has(State.view)) {
    activa(false);
    focoMascota = estadoMascota = undefined;
    return;
  }
  const ancla = document.getElementById("bot-canvas")?.parentElement;
  if (!ancla) return;
  const foco = State.focusId || MAIN;
  const estado = State.effectiveState;
  fijaFoco(foco);
  activa(true);
  montaMascotas(ancla);
  if (foco !== focoMascota) muestra(foco);
  if (estado !== estadoMascota) sincroniza(estado);
  focoMascota = foco;
  estadoMascota = estado;
  requestAnimationFrame(() => {
    if (State.mode === "expanded" && vistasConMascotas.has(State.view)) montaAvatares();
  });
});

conecta();
empiezaMirada();
enganchaAtajos();
