/* =============================================================================
   JARVIS · panel de Word
   =============================================================================
   Habla con la API por medio de api.js (probado con Node) y usa Office.js solo
   para dos cosas: leer la seleccion y escribir en el documento. Si Office no
   esta (navegador, o Word sin cargar el complemento), el resto sigue
   funcionando y el texto se muestra en Actividad en vez de escribirse.

   NO PROBADO DENTRO DE WORD: en este equipo no hay Word instalado.
   ============================================================================ */

(function () {
  "use strict";

  var ALMACEN = {
    url: "jarvis.url",
    token: "jarvis.token",
    proyecto: "jarvis.proyecto",
  };

  var TERMINALES = (window.JarvisApi && window.JarvisApi.TERMINALES)
    || ["COMPLETED", "COMPLETED_WITH_WARNINGS", "FAILED", "CANCELLED"];

  var estado = {
    iniciado: false,
    tarea: null,
    ultimoEstado: "",
  };

  function $(id) {
    return document.getElementById(id);
  }

  /* --- actividad ---------------------------------------------------------- */

  function registrar(mensaje, tipo) {
    var salida = $("salida");
    if (!salida) return;
    var linea = document.createElement("div");
    if (tipo) linea.className = tipo;
    var hora = new Date().toLocaleTimeString("es-ES", {
      hour: "2-digit", minute: "2-digit", second: "2-digit",
    });
    linea.textContent = hora + "  " + String(mensaje == null ? "" : mensaje);
    salida.appendChild(linea);
    while (salida.childElementCount > 300) {
      salida.removeChild(salida.firstElementChild);
    }
    salida.scrollTop = salida.scrollHeight;
  }

  function marcar(tipo) {
    var punto = $("estado-motor");
    if (!punto) return;
    var titulos = {
      ok: "Conectado",
      mal: "Con problemas",
      trabajando: "Trabajando",
      aviso: "Esperando tu decision",
    };
    punto.className = "punto " + (tipo || "");
    punto.title = titulos[tipo] || "Sin comprobar";
  }

  function botonOcupado(id, ocupado) {
    var boton = $(id);
    if (boton) boton.disabled = Boolean(ocupado);
  }

  function recortar(texto, limite) {
    var limpio = String(texto == null ? "" : texto);
    var maximo = limite || 700;
    return limpio.length > maximo ? limpio.slice(0, maximo) + "\u2026" : limpio;
  }

  /* --- configuracion ------------------------------------------------------ */

  function leerConfig() {
    var datos = { url: "", token: "", proyecto: "" };
    try {
      datos.url = localStorage.getItem(ALMACEN.url) || "";
      datos.token = localStorage.getItem(ALMACEN.token) || "";
      datos.proyecto = localStorage.getItem(ALMACEN.proyecto) || "";
    } catch (exc) {
      registrar("Este panel no puede guardar la configuracion: " + exc.message, "aviso");
    }
    // Servido desde JARVIS, la direccion por defecto es la del propio JARVIS:
    // asi las llamadas son del mismo origen y no hace falta CORS.
    if (!datos.url && /^https?:$/.test(location.protocol)) {
      datos.url = location.origin;
    }
    return datos;
  }

  function guardarConfig() {
    var datos = {
      url: window.JarvisApi.normalizarUrl($("url").value || leerConfig().url),
      token: $("token").value.trim(),
      proyecto: $("proyecto").value.trim(),
    };
    try {
      localStorage.setItem(ALMACEN.url, datos.url);
      localStorage.setItem(ALMACEN.token, datos.token);
      localStorage.setItem(ALMACEN.proyecto, datos.proyecto);
    } catch (exc) {
      registrar("No se pudo guardar la configuracion: " + exc.message, "aviso");
    }
    return datos;
  }

  function rellenarConfig() {
    var datos = leerConfig();
    $("url").value = datos.url;
    $("token").value = datos.token;
    $("proyecto").value = datos.proyecto;
  }

  function cliente() {
    // Si la configuracion esta abierta se usa lo que hay escrito, aunque no se
    // haya pulsado Guardar: probar la conexion y luego guardar seria un paso
    // de mas y una fuente de "no me funciona" con la URL vieja.
    var conexion = $("config").hidden ? leerConfig() : guardarConfig();
    if (!conexion.url) {
      throw new Error("Falta la direccion de JARVIS: abre la configuracion (el engranaje).");
    }
    return window.JarvisApi.crear(conexion);
  }

  /* --- documento ---------------------------------------------------------- */

  function hayWord() {
    return Boolean(window.Word && typeof window.Word.run === "function");
  }

  async function leerSeleccion() {
    if (!hayWord()) {
      registrar("Sin Word no hay seleccion que traer.", "aviso");
      return "";
    }
    var texto = "";
    await Word.run(async function (contexto) {
      var seleccion = contexto.document.getSelection();
      seleccion.load("text");
      await contexto.sync();
      texto = seleccion.text || "";
    });
    return texto;
  }

  /**
   * Escribe en el documento. `reemplazar` = true sustituye la seleccion;
   * false escribe en el cursor (al final de la seleccion si hay una).
   */
  async function insertar(texto, reemplazar) {
    if (!texto) return "vacía";
    if (!hayWord()) {
      registrar("Sin Word no se puede escribir en el documento. El texto es:\n\n"
                + recortar(texto, 4000), "aviso");
      return "mostrada aquí (no escrita)";
    }
    await Word.run(async function (contexto) {
      var seleccion = contexto.document.getSelection();
      seleccion.insertText(
        texto,
        reemplazar ? Word.InsertLocation.replace : Word.InsertLocation.end
      );
      await contexto.sync();
    });
    return reemplazar ? "escrita encima de la selección" : "escrita en el cursor";
  }

  /* --- acciones ----------------------------------------------------------- */

  async function probarConexion() {
    botonOcupado("probar", true);
    marcar("trabajando");
    try {
      var resultado = await cliente().probar();
      if (resultado.ok) {
        marcar("ok");
        registrar("Conectado a " + resultado.url
                  + (resultado.version ? " (versión " + resultado.version + ")" : "")
                  + (resultado.conToken ? ", con token." : ", SIN token."),
                  "ok");
      } else {
        marcar("mal");
        registrar(resultado.error + (resultado.detalle ? "\n" + resultado.detalle : ""), "mal");
      }
    } catch (exc) {
      marcar("mal");
      registrar(exc.message, "mal");
    } finally {
      botonOcupado("probar", false);
    }
  }

  async function preguntar(reemplazar) {
    var texto = $("peticion").value.trim();
    if (!texto) {
      registrar("Escribe lo que quieres, o trae la selección primero.", "mal");
      return;
    }
    var boton = reemplazar ? "reescribir" : "preguntar";
    botonOcupado(boton, true);
    marcar("trabajando");
    try {
      var respuesta = await cliente().hablar(texto);
      if (!respuesta) {
        marcar("mal");
        registrar("JARVIS no devolvió texto.", "mal");
        return;
      }
      var donde = await insertar(respuesta, reemplazar);
      marcar("ok");
      registrar("Respuesta " + donde + ".\n" + recortar(respuesta), "ok");
    } catch (exc) {
      marcar("mal");
      registrar(exc.message, "mal");
    } finally {
      botonOcupado(boton, false);
    }
  }

  async function traerSeleccion() {
    botonOcupado("traer", true);
    try {
      var texto = await leerSeleccion();
      if (texto.trim()) {
        $("peticion").value = texto;
        registrar("Traída la selección (" + texto.length + " caracteres).", "ok");
      } else {
        registrar("No hay nada seleccionado.", "aviso");
      }
    } catch (exc) {
      registrar("No se pudo leer la selección: " + exc.message, "mal");
    } finally {
      botonOcupado("traer", false);
    }
  }

  async function verCambios() {
    botonOcupado("cambios", true);
    marcar("trabajando");
    try {
      var datos = await cliente().cambios(leerConfig().proyecto);
      var texto = window.JarvisApi.formatearCambios(datos);
      marcar(datos.ok && datos.repo ? "ok" : "aviso");
      registrar(texto, datos.ok && datos.repo ? "ok" : "aviso");
      await insertar(texto, false);
    } catch (exc) {
      marcar("mal");
      registrar(exc.message, "mal");
    } finally {
      botonOcupado("cambios", false);
    }
  }

  /* --- OpenCode ----------------------------------------------------------- */

  function describir(valor) {
    if (valor && typeof valor === "object") {
      return valor.descripcion || valor.texto || valor.titulo || valor.title
        || valor.archivo || JSON.stringify(valor);
    }
    return String(valor);
  }

  function textoDelPlan(tarea) {
    var payload = (tarea && tarea.payload) || {};
    var plan = payload.plan || {};
    var pasos = plan.pasos || plan.steps || [];
    var riesgos = payload.risks || [];
    var lineas = [];

    if (pasos.length) {
      lineas.push(pasos.length + " paso(s):");
      pasos.forEach(function (paso, indice) {
        lineas.push("  " + (indice + 1) + ". " + describir(paso));
      });
    } else if (plan.resumen) {
      lineas.push(String(plan.resumen));
    } else {
      lineas.push("(El plan no trae pasos; revísalo en el panel de JARVIS antes de aprobar.)");
    }

    if (riesgos.length) {
      lineas.push("");
      lineas.push(riesgos.length + " riesgo(s):");
      riesgos.forEach(function (riesgo) {
        lineas.push("  - " + describir(riesgo));
      });
    }
    return lineas.join("\n");
  }

  function alCambiar(tarea) {
    if (!tarea || tarea.status === estado.ultimoEstado) return;
    estado.ultimoEstado = tarea.status || "";
    registrar("OpenCode: " + estado.ultimoEstado);
  }

  async function terminar(tarea) {
    var resumen = window.JarvisApi.resumenTarea(tarea);
    var fallo = tarea && tarea.status === "FAILED";
    registrar(resumen, fallo ? "mal" : "ok");
    marcar(fallo ? "mal" : "ok");
    $("plan").hidden = true;
    await insertar(resumen, false);
  }

  async function programar() {
    var idea = $("idea").value.trim();
    if (!idea) {
      registrar("Escribe qué quieres que programe.", "mal");
      return;
    }
    botonOcupado("programar", true);
    marcar("trabajando");
    estado.tarea = null;
    estado.ultimoEstado = "";
    $("plan").hidden = true;
    try {
      var tarea = await cliente().crearTarea(idea, $("proyecto-tarea").value.trim());
      estado.tarea = tarea;
      registrar("Tarea " + tarea.id + " creada. Esperando el plan de OpenCode...", "ok");

      var conPlan = await cliente().seguirTarea(tarea.id, {
        hasta: ["WAITING_PLAN_APPROVAL"],
        limiteMs: 240000,
        intervaloMs: 3000,
        alCambiar: alCambiar,
      });
      estado.tarea = conPlan;

      if (conPlan.status === "WAITING_PLAN_APPROVAL") {
        $("plan-texto").textContent = textoDelPlan(conPlan);
        $("plan").hidden = false;
        marcar("aviso");
        registrar("Plan listo. Léelo y pulsa «Aprobar y seguir» si te convence.", "aviso");
        return;
      }
      // O termino antes de tener plan, o se quedo sin tiempo: se cuenta igual.
      await terminar(conPlan);
    } catch (exc) {
      marcar("mal");
      registrar(exc.message, "mal");
    } finally {
      botonOcupado("programar", false);
    }
  }

  async function aprobar() {
    if (!estado.tarea || !estado.tarea.id) return;
    var id = estado.tarea.id;
    botonOcupado("aprobar", true);
    botonOcupado("cancelar-tarea", true);
    marcar("trabajando");
    try {
      await cliente().aprobar(id);
      $("plan").hidden = true;
      registrar("Plan aprobado. OpenCode está trabajando; esto puede tardar.", "ok");
      var final = await cliente().seguirTarea(id, {
        hasta: TERMINALES,
        limiteMs: 900000,
        intervaloMs: 5000,
        alCambiar: alCambiar,
      });
      await terminar(final);
      estado.tarea = null;
    } catch (exc) {
      marcar("mal");
      registrar(exc.message, "mal");
      $("plan").hidden = false;
    } finally {
      botonOcupado("aprobar", false);
      botonOcupado("cancelar-tarea", false);
    }
  }

  async function cancelarTarea() {
    if (!estado.tarea || !estado.tarea.id) return;
    botonOcupado("cancelar-tarea", true);
    try {
      await cliente().cancelar(estado.tarea.id);
      estado.tarea = null;
      $("plan").hidden = true;
      marcar("ok");
      registrar("Tarea cancelada. Los cambios que ya hiciera quedan donde estén.", "aviso");
    } catch (exc) {
      marcar("mal");
      registrar(exc.message, "mal");
    } finally {
      botonOcupado("cancelar-tarea", false);
    }
  }

  /* --- arranque ----------------------------------------------------------- */

  function iniciar() {
    if (estado.iniciado) return;
    estado.iniciado = true;

    rellenarConfig();
    $("aviso-motor").hidden = hayWord();
    marcar("");

    $("boton-config").addEventListener("click", function () {
      var panel = $("config");
      panel.hidden = !panel.hidden;
      this.setAttribute("aria-expanded", String(!panel.hidden));
      if (!panel.hidden) $("url").focus();
    });

    $("guardar").addEventListener("click", function () {
      try {
        var datos = guardarConfig();
        registrar("Configuración guardada para " + datos.url + ".", "ok");
      } catch (exc) {
        registrar(exc.message, "mal");
      }
    });

    $("probar").addEventListener("click", probarConexion);
    $("traer").addEventListener("click", traerSeleccion);
    $("preguntar").addEventListener("click", function () { preguntar(false); });
    $("reescribir").addEventListener("click", function () { preguntar(true); });
    $("cambios").addEventListener("click", verCambios);
    $("programar").addEventListener("click", programar);
    $("aprobar").addEventListener("click", aprobar);
    $("cancelar-tarea").addEventListener("click", cancelarTarea);

    registrar("Listo. " + (hayWord()
      ? "Word conectado: el texto se escribe en el documento."
      : "Sin Word: se puede probar la conexión y ver los cambios."));
  }

  document.addEventListener("DOMContentLoaded", iniciar);
  if (typeof Office !== "undefined" && Office.onReady) {
    // Office.js tarda en cargar: si el DOM ya esta listo, esto arranca antes.
    Office.onReady(function () { iniciar(); });
  }
})();
