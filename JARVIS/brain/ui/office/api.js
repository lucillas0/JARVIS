/* =============================================================================
   JARVIS · cliente de la API para el panel de Office
   =============================================================================
   Es el mismo contrato que usa la extension de LibreOffice
   (libreoffice/jarvis_client.py): las mismas rutas, la misma cabecera y los
   mismos mensajes. Aqui no hay dependencias: solo fetch, que ya trae el
   WebView de Office (y Node, que es con lo que se prueba esto).

   Este fichero es a proposito aburrido y sin Office.js: asi se puede probar
   de verdad con Node sin tener Word instalado. Lo que no se puede probar sin
   Word es el panel (taskpane.js), no esto.
   ============================================================================ */

(function (raiz) {
  "use strict";

  var CABECERA_TOKEN = "X-Jarvis-Token";
  var TIMEOUT_CORTO = 20000;
  var TIMEOUT_LARGO = 90000;

  // Estados en los que la tarea ya no va a cambiar sola.
  var TERMINALES = ["COMPLETED", "COMPLETED_WITH_WARNINGS", "FAILED", "CANCELLED"];

  function jarvisError(mensaje, detalle) {
    var error = new Error(mensaje);
    error.jarvis = true;
    error.detalle = detalle ? String(detalle) : "";
    return error;
  }

  /** La URL base, sin barra final y con el esquema puesto si falta. */
  function normalizarUrl(valor) {
    var texto = String(valor == null ? "" : valor).trim();
    if (!texto) throw jarvisError("Falta la direccion de JARVIS.");
    if (!/^https?:\/\//i.test(texto)) texto = "http://" + texto;
    var url;
    try {
      url = new URL(texto);
    } catch (exc) {
      throw jarvisError("La direccion de JARVIS no es valida: " + texto);
    }
    if (!url.hostname) throw jarvisError("La direccion de JARVIS no tiene equipo.");
    var ruta = url.pathname.replace(/\/+$/, "");
    return url.origin + ruta;
  }

  /** Una respuesta puede venir como texto, objeto o lista: se aplana igual que
      en el cliente de LibreOffice. */
  function textoDe(valor) {
    if (valor === null || valor === undefined) return "";
    if (typeof valor === "string") return valor;
    if (Array.isArray(valor)) return valor.map(textoDe).join("\n");
    if (typeof valor === "object") {
      var claves = ["texto", "respuesta", "mensaje", "message", "content"];
      for (var i = 0; i < claves.length; i++) {
        if (valor[claves[i]]) return textoDe(valor[claves[i]]);
      }
      return JSON.stringify(valor, null, 2);
    }
    return String(valor);
  }

  function formatearCambios(datos) {
    datos = datos || {};
    if (!datos.ok) {
      return "Cambios: " + (datos.error || "no se pudo consultar.");
    }
    if (!datos.repo) {
      return "Cambios: la carpeta indicada no es un repositorio Git.";
    }
    var lineas = ["Rama: " + (datos.rama || "?")];
    var lista = datos.cambios || [];
    if (!lista.length) {
      lineas.push("Sin cambios pendientes.");
    } else {
      lineas.push(lista.length + " fichero(s) con cambios:");
      lista.slice(0, 200).forEach(function (cambio) {
        lineas.push("  " + (cambio.codigo || "?") + " " + (cambio.path || "?"));
      });
    }
    if (datos.stat) {
      lineas.push("");
      lineas.push(String(datos.stat).trim());
    }
    return lineas.join("\n");
  }

  function resumenTarea(tarea) {
    // En JS un objeto vacio es "verdadero" (en Python no): se mira el contenido.
    if (!tarea || (!tarea.id && !tarea.status && !tarea.idea)) {
      return "Sin datos de la tarea.";
    }
    var payload = tarea.payload || {};
    var resumen = payload.summary || {};
    var lineas = [
      "Tarea " + (tarea.id || "?") + ": " + (tarea.status || "?"),
      "Peticion: " + (tarea.idea || ""),
    ];
    if (resumen.resumen) {
      lineas.push("");
      lineas.push(String(resumen.resumen));
    }
    var cambios = payload.changes || [];
    if (cambios.length) {
      lineas.push("");
      lineas.push(cambios.length + " fichero(s) tocados:");
      cambios.slice(0, 60).forEach(function (cambio) {
        if (cambio && typeof cambio === "object") {
          lineas.push("  " + (cambio.status || "~") + " " + (cambio.path || "?"));
        } else {
          lineas.push("  " + cambio);
        }
      });
    }
    var pruebas = payload.tests || {};
    if (pruebas.ran) {
      lineas.push("");
      lineas.push("Pruebas: " + (pruebas.passed || 0) + " bien, " +
                  (pruebas.failed || 0) + " mal.");
    }
    if (payload.error) {
      lineas.push("");
      lineas.push("Error: " + payload.error);
    }
    return lineas.join("\n");
  }

  /**
   * Crea el cliente. `conexion` = {url, token}. `opciones.fetch` permite
   * inyectar un fetch falso en las pruebas; `opciones.dormir` hace lo mismo
   * con la espera entre sondeos.
   */
  function crear(conexion, opciones) {
    conexion = conexion || {};
    opciones = opciones || {};
    var base = normalizarUrl(conexion.url);
    var token = String(conexion.token == null ? "" : conexion.token).trim();
    var hacerFetch = opciones.fetch ||
      (typeof fetch === "function" ? fetch.bind(raiz) : null);
    var dormir = opciones.dormir || function (ms) {
      return new Promise(function (listo) { setTimeout(listo, ms); });
    };
    if (!hacerFetch) throw jarvisError("Este entorno no sabe hacer peticiones HTTP.");

    async function peticion(metodo, ruta, cuerpo, milisegundos) {
      var cabeceras = { Accept: "application/json" };
      if (token) cabeceras[CABECERA_TOKEN] = token;
      var ajustes = { method: metodo, headers: cabeceras };
      if (cuerpo !== undefined) {
        cabeceras["Content-Type"] = "application/json; charset=utf-8";
        ajustes.body = JSON.stringify(cuerpo);
      }
      var limite = milisegundos || TIMEOUT_LARGO;
      var control = new AbortController();
      var reloj = setTimeout(function () { control.abort(); }, limite);
      var respuesta;
      try {
        respuesta = await hacerFetch(base + ruta, Object.assign({ signal: control.signal }, ajustes));
      } catch (exc) {
        if (exc && exc.name === "AbortError") {
          throw jarvisError("JARVIS tardo mas de " + Math.round(limite / 1000) +
                            " s en contestar. Puede seguir trabajando: prueba otra vez.");
        }
        throw jarvisError("No se puede conectar con JARVIS en " + base +
                          ". Comprueba que esta arrancado y que la direccion es correcta.",
                          (exc && (exc.message || exc)) + "");
      } finally {
        clearTimeout(reloj);
      }

      var crudo = await respuesta.text();
      if (respuesta.status === 401 || respuesta.status === 403) {
        throw jarvisError("JARVIS no acepta el token. Copia el de la pagina /entrar " +
                          "en la configuracion del panel.", crudo.slice(0, 400));
      }
      if (!respuesta.ok) {
        throw jarvisError("JARVIS respondio con un error " + respuesta.status + ".",
                          crudo.slice(0, 400));
      }
      try {
        return crudo.trim() ? JSON.parse(crudo) : {};
      } catch (exc) {
        throw jarvisError("JARVIS contesto algo que no es JSON.", crudo.slice(0, 400));
      }
    }

    async function probar() {
      var salud;
      try {
        salud = await peticion("GET", "/health", undefined, TIMEOUT_CORTO);
      } catch (exc) {
        return { ok: false, error: exc.message, detalle: exc.detalle || "" };
      }
      try {
        var estado = await peticion("GET", "/api/cmd/estado", undefined, TIMEOUT_CORTO);
        return {
          ok: true,
          url: base,
          conToken: Boolean(token),
          version: String(salud.version || salud.v || ""),
          estado: estado,
        };
      } catch (exc) {
        return {
          ok: false, salud: Boolean(salud), url: base,
          error: exc.message, detalle: exc.detalle || "",
        };
      }
    }

    async function hablar(texto) {
      var limpio = String(texto == null ? "" : texto).trim();
      if (!limpio) throw jarvisError("No hay nada que preguntar: escribe o selecciona el texto.");
      if (limpio.length > 2000) {
        throw jarvisError("El texto es demasiado largo para una sola orden (" +
                          limpio.length + " caracteres; el maximo es 2000). " +
                          "Selecciona un trozo mas corto.");
      }
      var datos = await peticion("POST", "/api/cmd/orden", { texto: limpio });
      if (!datos.ok) throw jarvisError(datos.error || "JARVIS no pudo contestar.");
      return textoDe(datos.respuesta);
    }

    function cambios(ruta) {
      var consulta = ruta ? "?ruta=" + encodeURIComponent(ruta) : "";
      return peticion("GET", "/api/cmd/cambios" + consulta, undefined, TIMEOUT_CORTO);
    }

    async function crearTarea(idea, proyecto) {
      var limpio = String(idea == null ? "" : idea).trim();
      if (!limpio) throw jarvisError("Describe que quieres que programe.");
      var datos = await peticion("POST", "/api/dev/tasks", {
        idea: limpio.slice(0, 4000),
        project_path: String(proyecto == null ? "" : proyecto).trim(),
        analizar: true,
      });
      if (!datos.ok) throw jarvisError(datos.error || "JARVIS no pudo crear la tarea.");
      var tarea = datos.task || {};
      if (!tarea.id) throw jarvisError("JARVIS creo la tarea pero no devolvio su identificador.");
      return tarea;
    }

    async function estadoTarea(id) {
      var datos = await peticion("GET", "/api/dev/tasks/" + encodeURIComponent(id),
                                 undefined, TIMEOUT_CORTO);
      if (!datos.ok) throw jarvisError(datos.error || "Esa tarea ya no existe.");
      return datos.task || {};
    }

    async function aprobar(id) {
      var datos = await peticion("POST", "/api/dev/tasks/" + encodeURIComponent(id) + "/approve",
                                 {}, TIMEOUT_LARGO);
      if (!datos.ok) throw jarvisError(datos.error || "No se pudo aprobar el plan.");
      return datos.task || {};
    }

    async function cancelar(id) {
      var datos = await peticion("POST", "/api/dev/tasks/" + encodeURIComponent(id) + "/cancel",
                                 {}, TIMEOUT_LARGO);
      if (!datos.ok) throw jarvisError(datos.error || "No se pudo cancelar la tarea.");
      return datos.task || {};
    }

    /**
     * Sondea la tarea hasta que llegue a uno de los estados pedidos (o a uno
     * terminal, o se agote el tiempo). Devuelve siempre la ultima foto.
     */
    async function seguirTarea(id, ajustes) {
      ajustes = ajustes || {};
      var hasta = ajustes.hasta || TERMINALES;
      var limite = Date.now() + (ajustes.limiteMs || 600000);
      var intervalo = ajustes.intervaloMs || 3000;
      var tarea = await estadoTarea(id);
      while (true) {
        if (ajustes.alCambiar) ajustes.alCambiar(tarea);
        if (hasta.indexOf(tarea.status) >= 0) return tarea;
        if (TERMINALES.indexOf(tarea.status) >= 0) return tarea;
        if (Date.now() >= limite) return tarea;
        await dormir(intervalo);
        tarea = await estadoTarea(id);
      }
    }

    return {
      url: base,
      probar: probar,
      hablar: hablar,
      cambios: cambios,
      crearTarea: crearTarea,
      estadoTarea: estadoTarea,
      aprobar: aprobar,
      cancelar: cancelar,
      seguirTarea: seguirTarea,
    };
  }

  var api = {
    crear: crear,
    normalizarUrl: normalizarUrl,
    textoDe: textoDe,
    formatearCambios: formatearCambios,
    resumenTarea: resumenTarea,
    TERMINALES: TERMINALES,
  };

  if (typeof module === "object" && module.exports) module.exports = api;
  raiz.JarvisApi = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
