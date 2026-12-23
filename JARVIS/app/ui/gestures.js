/* Gestos de mano con MediaPipe — port de lib/handTracker.ts (ultron-by-sagar-builds). */
(function () {
  // El paquete tasks-vision NO publica bundle IIFE: su entrada es ESM
  // (vision_bundle.min.mjs). Se carga con import() dinámico, con fallback
  // a unpkg si jsdelivr falla.
  const MP_ESM = [
    'https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.35/vision_bundle.min.mjs',
    'https://unpkg.com/@mediapipe/tasks-vision@0.10.35/vision_bundle.min.mjs',
  ];
  const WASM_CDN =
    'https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.35/wasm';
  const MODEL_URL =
    'https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task';

  const WRIST = 0;
  const THUMB_TIP = 4;
  const INDEX_TIP = 8;
  const MIDDLE_MCP = 9;

  // Esqueleto de la mano (los 21 puntos que devuelve MediaPipe), para dibujarla
  // entera y que se vea a dónde apunta el dedo.
  const HAND_BONES = [
    [0, 1], [1, 2], [2, 3], [3, 4],
    [0, 5], [5, 6], [6, 7], [7, 8],
    [5, 9], [9, 10], [10, 11], [11, 12],
    [9, 13], [13, 14], [14, 15], [15, 16],
    [13, 17], [17, 18], [18, 19], [19, 20],
    [0, 17],
  ];

  const PINCH_ON = 0.32;
  const PINCH_OFF = 0.45;
  const ROTATE_SPEED = 5.0;
  const SMOOTHING = 0.4;

  // La palma abierta mueve el puntero.
  const PUNTERO_SUAVE = 0.32;
  // Un pellizco rapidito cuenta como toque, y dos seguidos cuentan como clic
  // (como doble toque en una tableta).
  const TOQUE_MS = 280;
  const DOBLE_MS = 520;
  const FIST_CONFIRM_MS = 85;
  const AIM_CONFIRM_MS = 100;
  const AIM_GRACE_MS = 480;
  const MAX_FRAME_GAP_MS = 220;
  const CAMERA_STALL_MS = 850;
  const FRAME_MARGIN = 0.02;
  const POINTER_MARGIN = FRAME_MARGIN + 0.065;
  const HAND_GUIDE = {
    searching: 'Coloca una mano abierta dentro del marco, con buena luz.',
    far: 'Acerca un poco la mano a la cámara.',
    edge: 'Aleja o centra la mano. Deja visibles la muñeca y los dedos.',
    ambiguous: 'Separa las manos o mueve el puntero con una sola.',
    hand: 'Mano detectada. Abre la palma para mover el puntero.',
    aiming: 'Mantén la mano abierta dentro del marco.',
    ready: 'Listo. Cierra el puño para hacer clic.',
    closing: 'Mantén el puño un instante.',
    clicked: 'Abre la mano para poder volver a pulsar.',
    stalled: 'La cámara dejó de enviar imagen. Apaga los gestos y vuelve a activarlos.',
    error: 'El detector perdió el seguimiento. Esperando recuperar la mano.',
  };

  function dist2d(a, b) {
    return Math.hypot(a.x - b.x, a.y - b.y);
  }

  function palmCenter(hand) {
    const anchors = [hand[WRIST], hand[5], hand[MIDDLE_MCP], hand[17]];
    return {
      x: anchors.reduce((sum, point) => sum + point.x, 0) / anchors.length,
      y: anchors.reduce((sum, point) => sum + point.y, 0) / anchors.length,
    };
  }

  function palmReach(hand, center) {
    let left = 0, right = 0, top = 0, bottom = 0;
    for (const point of hand) {
      // La imagen está espejada. El lado derecho de la cámara es el izquierdo del puntero.
      left = Math.max(left, point.x - center.x);
      right = Math.max(right, center.x - point.x);
      top = Math.max(top, center.y - point.y);
      bottom = Math.max(bottom, point.y - center.y);
    }
    return {
      left: 0.5 - left - POINTER_MARGIN,
      right: 0.5 - right - POINTER_MARGIN,
      top: 0.5 - top - POINTER_MARGIN,
      bottom: 0.5 - bottom - POINTER_MARGIN,
    };
  }

  function pointerAxis(value, nearReach, farReach, travel, maxReach) {
    const offset = value - 0.5;
    const distance = Math.abs(offset);
    const direction = Math.sign(offset);
    const centerZone = 0.10;
    const edge = Math.max(0.13, Math.min(travel / 2, maxReach,
      (direction < 0 ? nearReach : farReach) ?? maxReach));
    if (distance >= edge) return direction < 0 ? 0 : 1;
    if (distance <= centerZone) return 0.5 + offset / travel;
    // Conserva la ganancia del centro y añade alcance progresivamente
    // antes de que los dedos o la muñeca salgan del encuadre. Frena al llegar
    // al borde para que un pequeño movimiento no se salte los botones.
    const span = edge - centerZone;
    const t = (distance - centerZone) / span;
    const from = centerZone / travel;
    const slope = span / travel;
    const smooth = from + (0.5 - from) * t * t * (3 - 2 * t)
      + slope * t * (1 - t) * (1 - 1.55 * t);
    return 0.5 + direction * smooth;
  }

  function pointerPosition(point, travel = 1) {
    const reach = point.reach || {};
    return {
      x: pointerAxis(point.x, reach.left, reach.right, travel, 0.24),
      y: pointerAxis(point.y, reach.top, reach.bottom, travel, 0.27),
    };
  }

  function framingProblem(hand, aspect) {
    if (hand.length !== 21 || hand.some((p) => !Number.isFinite(p?.x) || !Number.isFinite(p?.y))) {
      return 'searching';
    }
    if (hand.some(({ x, y }) => Math.min(x, y, 1 - x, 1 - y) < FRAME_MARGIN)) return 'edge';
    const wrist = hand[WRIST];
    const palm = hand[MIDDLE_MCP];
    const size = Math.hypot((wrist.x - palm.x) * aspect, wrist.y - palm.y);
    return size < 0.055 ? 'far' : null;
  }

  function fingerFold(hand, base, size) {
    const [a, b, c, tip] = hand.slice(base, base + 4);
    const first = [b.x - a.x, b.y - a.y, (b.z || 0) - (a.z || 0)];
    const middle = [c.x - b.x, c.y - b.y, (c.z || 0) - (b.z || 0)];
    const last = [tip.x - c.x, tip.y - c.y, (tip.z || 0) - (c.z || 0)];
    const alignment = (u, v) => {
      const length = Math.hypot(...u) * Math.hypot(...v);
      return length > 1e-10 ? u.reduce((sum, value, i) => sum + value * v[i], 0) / length : null;
    };
    const reach = Math.hypot(tip.x - a.x, tip.y - a.y, (tip.z || 0) - (a.z || 0)) / size;
    const angle = alignment(first, last);
    if (angle === null) return null;
    if (reach < 0.88 && (angle < 0.4 || (alignment(first, middle) ?? 1) < 0.4)) return 'folded';
    if (angle > 0.64 && reach > 0.64) return 'extended';
    return null;
  }

  function resolveVisionGlobal(name) {
    // 1) namespace del import() dinámico (vía ESM, lo normal ahora).
    try {
      if (_mpNs && _mpNs[name]) return _mpNs[name];
    } catch { /* noop */ }
    // 2) El bundle IIFE exponía los símbolos como globales sueltos, pero según
    // la versión pueden venir bajo window.vision o window.tasksVision.
    if (window[name]) return window[name];
    for (const ns of ['vision', 'tasksVision', 'mediapipe']) {
      try {
        if (window[ns] && window[ns][name]) return window[ns][name];
      } catch { /* noop */ }
    }
    return null;
  }

  let _mpPromise = null;
  let _mpNs = null;

  const _wait = (ms) => new Promise((r) => setTimeout(r, ms));

  // ------------------------------------------------------------------ log
  // Todo lo que pasa al abrir la cámara queda en la consola (el proceso
  // principal lo vuelca a camara.log) y también en window.__camaraLog, que se
  // puede volcar desde devtools. Antes solo se veía un error final y no había
  // forma de saber en qué paso concreto se había quedado.
  window.__camaraLog = window.__camaraLog || [];
  function logCam(msg, extra) {
    const t = new Date().toLocaleTimeString('es-ES');
    const linea = t + ' ' + msg + (extra ? ' ' + extra : '');
    try { console.log('[camara] ' + linea); } catch { /* noop */ }
    try {
      window.__camaraLog.push(linea);
      if (window.__camaraLog.length > 200) window.__camaraLog.shift();
    } catch { /* noop */ }
  }
  function describirError(e) { return e && e.name ? e.name + ': ' + e.message : String(e); }

  // El Cerebro es quien tiene la cámara en este equipo (por DirectShow). Preguntarle
  // primero es barato y evita disparar la escalera del navegador a ciegas.
  async function estadoCerebro() {
    try {
      const r = await fetch('http://127.0.0.1:8000/api/camara/estado',
        { headers: await cabecerasCerebro() });
      const j = await r.json();
      return j && j.ok ? j.estado : null;
    } catch (e) {
      logCam('el Cerebro no responde en /api/camara/estado ->', describirError(e));
      return null;
    }
  }

  // El token lo da el preload (window.jarvisNet). El cerebro lo exige ya en
  // /api/camara/*: la camara del señor no se abre porque lo pida cualquiera de
  // la LAN. Si el token no esta (no es Electron), se sigue intentando: el
  // 401 se ve en el log y no se rompe la interfaz.
  async function cabecerasCerebro() {
    try {
      if (window.jarvisNet && window.jarvisNet.token) {
        const t = await window.jarvisNet.token();
        return t ? { 'X-Jarvis-Token': t } : {};
      }
    } catch (e) { /* sin token: que lo decida el servidor */ }
    return {};
  }

  // Fuente alternativa: las fotos las saca el CEREBRO con OpenCV (por
  // DirectShow). En equipos sin Media Foundation el navegador no abre la
  // cámara, pero por esta vía sí. Se intenta primero esta; si el cerebro no
  // contesta, se cae a la cámara del navegador como antes.
  const MJPEG_CEREBRO = 'http://127.0.0.1:8000/api/camara/mjpeg';

  // Este stream va en un <img>/fetch simple: ahi no caben cabeceras, asi que el
  // token va en la query, que el cerebro acepta justamente para las descargas y
  // para esto. Se resuelve al empezar, no en cada foto.
  let _tokenCerebro = '';
  async function urlMjpeg() {
    if (!_tokenCerebro) {
      try {
        if (window.jarvisNet && window.jarvisNet.token) {
          _tokenCerebro = (await window.jarvisNet.token()) || '';
        }
      } catch (e) { /* sin token: lo dira el servidor */ }
    }
    return _tokenCerebro ? MJPEG_CEREBRO + '?token=' + encodeURIComponent(_tokenCerebro)
      : MJPEG_CEREBRO;
  }

  // El bucle de sondeo se puede cancelar. Antes era un 'while (true)' sin
  // salida: seguía pidiendo fotos para siempre aunque el tracker se apagara, y
  // como esas fotos ABREN la cámara en el cerebro, la cámara se quedaba
  // cogida eternamente y el navegador ya no podía abrirla nunca. Se quedaba
  // en 'SIN CAMARA' para siempre.
  let sondeoCerebro = null;

  function stopBrainStream() {
    if (sondeoCerebro) {
      sondeoCerebro.cancel = true;
      if (typeof sondeoCerebro.cerrar === 'function') {
        try { sondeoCerebro.cerrar(); } catch { /* noop */ }
      }
      sondeoCerebro = null;
    }
  }

  async function acquireBrainStream() {
    // Consumimos el MJPEG como bytes, en vez de usar <img src=...>: Chromium
    // no garantiza un evento load por cada parte multipart, así que esa vía
    // puede dejar un fotograma congelado o hacer que el navegador reclame una
    // cámara que ya está abierta por DirectShow.
    const lienzo = document.createElement('canvas');
    lienzo.width = 640;
    lienzo.height = 480;
    const ctx = lienzo.getContext('2d');
    if (!ctx || typeof lienzo.captureStream !== 'function') {
      logCam('canvas/captureStream no disponible para recibir el MJPEG.');
      return null;
    }

    let stream = lienzo.captureStream(0);
    let pista = stream && stream.getVideoTracks()[0];
    if (!pista || typeof pista.requestFrame !== 'function') {
      try { if (stream) stream.getTracks().forEach((t) => t.stop()); } catch { /* noop */ }
      stream = lienzo.captureStream(15);
      pista = stream && stream.getVideoTracks()[0];
    }
    if (!stream || !pista) return null;

    const control = {
      cancel: false, listo: false, cuadros: 0, errores: 0,
      t0: performance.now(), lector: null, abort: new AbortController(),
    };
    let resolverListo;
    let rechazarListo;
    let listoResuelto = false;
    control.ready = new Promise((resolve, reject) => {
      resolverListo = resolve;
      rechazarListo = reject;
    });
    control.cerrar = () => {
      control.cancel = true;
      try { control.abort.abort(); } catch { /* noop */ }
      try { if (control.lector) control.lector.cancel(); } catch { /* noop */ }
      try { stream.getTracks().forEach((t) => t.stop()); } catch { /* noop */ }
      if (sondeoCerebro === control) sondeoCerebro = null;
    };
    sondeoCerebro = control;

    const CRLF = new Uint8Array([13, 10]);
    const HEAD_END = new Uint8Array([13, 10, 13, 10]);
    const BOUNDARY = new TextEncoder().encode('--marcojarvis');
    let buffer = new Uint8Array(0);
    const concatenar = (a, b) => {
      const c = new Uint8Array(a.length + b.length);
      c.set(a);
      c.set(b, a.length);
      return c;
    };
    const buscar = (haystack, needle) => {
      outer: for (let i = 0; i <= haystack.length - needle.length; i += 1) {
        for (let j = 0; j < needle.length; j += 1) {
          if (haystack[i + j] !== needle[j]) continue outer;
        }
        return i;
      }
      return -1;
    };

    const consumirMJPEG = async () => {
      const response = await fetch(await urlMjpeg(), {
        cache: 'no-store', credentials: 'omit', signal: control.abort.signal,
      });
      if (!response.ok || !response.body) {
        throw new Error('HTTP ' + response.status + ' sin flujo MJPEG');
      }
      control.lector = response.body.getReader();
      const leer = async () => {
        const { value, done } = await control.lector.read();
        if (done || !value) throw new Error('el Cerebro cerró el flujo MJPEG');
        buffer = concatenar(buffer, value);
      };
      const asegurar = async (cantidad) => {
        while (buffer.length < cantidad) await leer();
      };
      const hasta = async (delimitador, limite) => {
        while (true) {
          const pos = buscar(buffer, delimitador);
          if (pos >= 0) {
            const hallado = buffer.slice(0, pos);
            buffer = buffer.slice(pos + delimitador.length);
            return hallado;
          }
          if (buffer.length > limite) throw new Error('cabecera MJPEG demasiado larga');
          await leer();
        }
      };

      await hasta(BOUNDARY, 8192);
      while (!control.cancel) {
        await asegurar(2);
        if (buffer[0] === 45 && buffer[1] === 45) break; // -- fin multipart
        const cabecera = new TextDecoder().decode(await hasta(HEAD_END, 8192));
        const match = cabecera.match(/(?:^|\r\n)content-length\s*:\s*(\d+)/i);
        if (!match) throw new Error('el fotograma MJPEG no incluye Content-Length');
        const bytes = Number(match[1]);
        if (!Number.isFinite(bytes) || bytes < 4 || bytes > 5_000_000) {
          throw new Error('tamaño de fotograma MJPEG no válido: ' + match[1]);
        }
        await asegurar(bytes + 2);
        const jpeg = buffer.slice(0, bytes);
        buffer = buffer.slice(bytes + 2); // imagen y CRLF que la termina

        const bitmap = await createImageBitmap(new Blob([jpeg], { type: 'image/jpeg' }));
        try {
          if (control.cancel) break;
          ctx.drawImage(bitmap, 0, 0, lienzo.width, lienzo.height);
          control.cuadros += 1;
          control.listo = true;
          if (pista.requestFrame) pista.requestFrame();
          if (control.cuadros === 1) {
            logCam('primer fotograma MJPEG decodificado tras ' +
              Math.round(performance.now() - control.t0) + ' ms');
          }
          if (!listoResuelto) {
            listoResuelto = true;
            resolverListo(stream);
          }
        } finally {
          bitmap.close();
        }
        await hasta(BOUNDARY, 8192);
      }
      if (!listoResuelto && !control.cancel) {
        throw new Error('el flujo MJPEG terminó antes del primer fotograma');
      }
    };

    consumirMJPEG().catch((e) => {
      if (control.cancel) return;
      control.errores += 1;
      logCam('falló la recepción MJPEG:', describirError(e));
      if (!listoResuelto) {
        listoResuelto = true;
        rechazarListo(e);
      }
    });
    logCam('recibiendo MJPEG del Cerebro:', MJPEG_CEREBRO);

    const margenMs = 10000;
    let resultado = null;
    let reloj;
    try {
      const agotado = new Promise((resolve) => {
        reloj = setTimeout(() => resolve(null), margenMs);
      });
      resultado = await Promise.race([control.ready, agotado]);
    } catch (e) {
      logCam('no llegó el primer fotograma del Cerebro:', describirError(e));
    } finally {
      clearTimeout(reloj);
    }
    if (!resultado) {
      let estado = null;
      try {
        estado = await Promise.race([estadoCerebro(), _wait(2000).then(() => null)]);
      } catch { /* el registro final debe tener plazo */ }
      logCam('sin fotograma MJPEG en ' + Math.round((performance.now() - control.t0) / 1000) +
        ' s; estado del Cerebro: ' + JSON.stringify(estado));
      control.cerrar();
      return null;
    }
    logCam('vía MJPEG lista; ' + control.cuadros + ' fotograma(s) recibidos.');
    return stream;
  }

  // Promesa con reloj: si la cámara, el WASM o el modelo no responden en el
  // plazo, se corta con un error claro. Antes, si el CDN se quedaba colgado,
  // el botón se quedaba en 'INITIALIZING…' para siempre y no se podía ni
  // volver a intentarlo ni saber qué pasaba.
  function conPlazo(promesa, ms, etiqueta) {
    let reloj;
    const plazo = new Promise((_, reject) => {
      reloj = setTimeout(
        () => reject(new Error('[' + etiqueta + '] tardó más de ' + (ms / 1000) + ' s')),
        ms);
    });
    return Promise.race([promesa, plazo]).finally(() => clearTimeout(reloj));
  }

  async function acquireCameraStream(video) {
    let candidate;
    let abandoned = false;
    try {
      candidate = await conPlazo(
        navigator.mediaDevices.getUserMedia({
          video: { width: { ideal: 960 }, height: { ideal: 720 }, frameRate: { ideal: 30 } },
          audio: false,
        }).then((stream) => {
          if (abandoned) stream.getTracks().forEach((track) => track.stop());
          return stream;
        }), 5000, 'cámara local');
      video.srcObject = candidate;
      void video.play().catch(() => {});
      for (let attempt = 0; attempt < 30; attempt++) {
        if (video.readyState >= 2 && video.videoWidth > 0) return candidate;
        await _wait(50);
      }
      throw new Error('La cámara local no entregó fotogramas.');
    } catch (error) {
      abandoned = true;
      if (candidate) candidate.getTracks().forEach((track) => track.stop());
      if (video.srcObject === candidate) video.srcObject = null;
      if (error.name === 'NotAllowedError') throw error;
      logCam('cámara local: ' + describirError(error));
      const fallback = await acquireBrainStream();
      if (fallback) return fallback;
      throw new Error('Cámara no disponible: ' + describirError(error));
    }
  }

  function loadMediaPipe() {
    if (resolveVisionGlobal('HandLandmarker') && resolveVisionGlobal('FilesetResolver')) {
      return Promise.resolve();
    }
    if (_mpPromise) return _mpPromise;
    _mpPromise = (async () => {
      let lastErr = null;
      for (const url of MP_ESM) {
        try {
          const ns = await conPlazo(import(/* webpackIgnore: true */ url), 5000, "MediaPipe");
          if (ns && ns.HandLandmarker && ns.FilesetResolver) {
            _mpNs = ns;
            return;
          }
          lastErr = new Error('bundle sin HandLandmarker');
        } catch (e) {
          lastErr = e;
        }
      }
      _mpPromise = null;
      throw new Error('[mediapipe] CDN inaccesible: ' +
        (lastErr && lastErr.message ? lastErr.message : lastErr));
    })();
    return _mpPromise;
  }

  class HandTracker {
    constructor(video, overlay, callbacks) {
      this.video = video;
      this.overlay = overlay;
      this.callbacks = callbacks;
      this.landmarker = null;
      this.stream = null;
      this.rafId = 0;
      this.running = false;
      this.generation = 0;
      this.lastVideoTime = -1;
      this.lastFrameAt = null;
      this.primaryLabel = null;
      this.handStates = new Map();
      this.prevMode = 'idle';
      this.prevSpinGrab = null;
      this.prevZoomDist = null;
      this.lastStatus = null;
    }

    // Espera a que el vídeo de verdad tenga dimensiones. Antes solo se esperaba
    // a 'play()', que en un vídeo escondido se queda colgado y hacía que el
    // arranque pareciera un fallo de cámara. Y si no llegan dimensiones, ahora
    // se avisa: antes se continuaba en silencio y el panel se quedaba en
    // 'Apagada' para siempre sin decir por qué.
    async _esperarVideoListo(ms = 2500) {
      void this.video.play().catch(() => {});
      for (let i = 0; i < ms / 100; i += 1) {
        if (this.video.videoWidth > 0 && this.video.videoHeight > 0) return true;
        await _wait(100);
      }
      return false;
    }

    async start() {
      const generation = ++this.generation;
      this._stopStream();
      const biblioteca = loadMediaPipe().then(() => null, (error) => error);
      try {
        const stream = await acquireCameraStream(this.video);
        if (generation !== this.generation) {
          stream.getTracks().forEach((track) => track.stop());
          if (this.video.srcObject === stream) this.video.srcObject = null;
          return;
        }
        this.stream = stream;
      } catch (e) {
        stopBrainStream();
        throw e;
      }
      this.video.srcObject = this.stream;
      if (!(await this._esperarVideoListo())) {
        throw new Error('[camara] el vídeo llega sin fotogramas (imagen vacía)');
      }

      const errorBiblioteca = await biblioteca;
      if (generation !== this.generation) return;
      if (errorBiblioteca) throw errorBiblioteca;
      const FilesetResolver = resolveVisionGlobal('FilesetResolver');
      const HandLandmarker = resolveVisionGlobal('HandLandmarker');
      if (!FilesetResolver || !HandLandmarker) {
        throw new Error('[mediapipe] librería no cargada (CDN)');
      }

      let fileset;
      try {
        fileset = await conPlazo(
          FilesetResolver.forVisionTasks(WASM_CDN), 10000, 'wasm');
      } catch (e) {
        throw new Error('[modelo] WASM no descargado: ' + (e && e.message ? e.message : e));
      }
      const options = {
        baseOptions: { modelAssetPath: MODEL_URL, delegate: 'GPU' },
        runningMode: 'VIDEO',
        numHands: 2,
        // Antes en 0,6: con la mano lejos o con poca luz no la encontraba y
        // el señor veía 'no detecta los dedos'. Bajado a 0,5 para que entre
        // antes; el recorte de ruido lo hace luego el suavizado del puntero.
        minHandDetectionConfidence: 0.5,
        minHandPresenceConfidence: 0.5,
        minTrackingConfidence: 0.5,
      };
      try {
        this.landmarker = await conPlazo(
          HandLandmarker.createFromOptions(fileset, options), 10000, 'modelo');
      } catch {
        try {
          this.landmarker = await conPlazo(
            HandLandmarker.createFromOptions(fileset, {
              ...options,
              baseOptions: { ...options.baseOptions, delegate: 'CPU' },
            }), 10000, 'modelo');
        } catch (e2) {
          throw new Error('[modelo] ni GPU ni CPU: ' + (e2 && e2.message ? e2.message : e2));
        }
      }

      if (generation !== this.generation) {
        this.landmarker.close();
        this.landmarker = null;
        return;
      }
      this.running = true;
      this.lastVideoTime = -1;
      this.lastFrameAt = performance.now();
      this.emitStatus({ hands: 0, mode: 'idle', guide: 'searching' });
      this.drawOverlay([]);
      this.loop();
    }

    _stopStream() {
      // Corta también el sondeo de fotos: si sigue vivo, el cerebro no suelta la
      // cámara y la app se queda sin ella para siempre.
      stopBrainStream();
      if (this.stream) {
        try { this.stream.getTracks().forEach((t) => t.stop()); } catch { /* */ }
      }
      this.stream = null;
      try { if (this.video) this.video.srcObject = null; } catch { /* */ }
    }

    stop() {
      this.generation++;
      this.running = false;
      cancelAnimationFrame(this.rafId);
      if (this.landmarker) { try { this.landmarker.close(); } catch { /* */ } }
      this.landmarker = null;
      this._stopStream();
      this.handStates.clear();
      this.primaryLabel = null;
      this.prevMode = 'idle';
      this.prevSpinGrab = null;
      this.prevZoomDist = null;
      const ctx = this.overlay.getContext('2d');
      if (ctx) ctx.clearRect(0, 0, this.overlay.width, this.overlay.height);
      this.emitStatus({ hands: 0, mode: 'idle', guide: 'off' });
    }

    loop = () => {
      if (!this.running) return;
      this.rafId = requestAnimationFrame(this.loop);
      const now = performance.now();
      const gap = now - this.lastFrameAt;
      if (gap > MAX_FRAME_GAP_MS && this.handStates.size) this.processHands([], []);
      if (!this.landmarker || this.video.readyState < 2 || this.video.currentTime === this.lastVideoTime) {
        if (gap > CAMERA_STALL_MS && this.lastStatus?.guide !== 'stalled') {
          this.emitStatus({ hands: 0, mode: 'idle', guide: 'stalled' });
          this.drawOverlay([]);
        }
        return;
      }
      this.lastVideoTime = this.video.currentTime;
      this.lastFrameAt = now;
      try {
        const result = this.landmarker.detectForVideo(this.video, now);
        const labels = result.handedness.map((h) => (h[0] && h[0].categoryName) || '?');
        this.processHands(result.landmarks, labels, result.worldLandmarks);
        this.drawOverlay(result.landmarks);
      } catch (error) {
        if (this.lastStatus?.guide !== 'error') logCam('Se perdió el seguimiento:', describirError(error));
        this.processHands([], [], [], 'error');
        this.drawOverlay([]);
      }
    };

    processHands(landmarks, labels, worldLandmarks = [], emptyGuide = 'searching') {
      const pinchedGrabs = [];
      const punteros = [];
      const vistos = new Set();
      const ahora = performance.now();
      const aspect = this.video.videoWidth && this.video.videoHeight
        ? this.video.videoWidth / this.video.videoHeight : 1;
      const duplicateLabels = new Set(labels.filter((label, index) => labels.indexOf(label) < index));
      let problema = emptyGuide;

      landmarks.forEach((lm, i) => {
        const label = labels[i];
        const framing = framingProblem(lm, aspect);
        // Si el detector confunde la identidad de ambas manos, no se hereda un clic.
        if (duplicateLabels.has(label)) { problema = 'ambiguous'; return; }
        if (framing) { problema = framing; return; }
        vistos.add(label);

        const handScale = dist2d(lm[WRIST], lm[MIDDLE_MCP]);
        if (handScale < 1e-6) return;
        const pinchRatio = dist2d(lm[THUMB_TIP], lm[INDEX_TIP]) / handScale;

        const hand = worldLandmarks[i] || lm;
        const wrist = hand[WRIST];
        const palm = hand[MIDDLE_MCP];
        const size = Math.hypot(palm.x - wrist.x, palm.y - wrist.y, (palm.z || 0) - (wrist.z || 0));
        const fingers = size > 1e-6 ? [5, 9, 13, 17].map((base) => fingerFold(hand, base, size)) : [];
        const extended = fingers.filter((bend) => bend === 'extended').length;
        const folded = fingers.filter((bend) => bend === 'folded').length;
        const openPalm = extended >= 3;
        const indexOnly = extended === 1 && fingers[0] === 'extended' && folded >= 2;
        const fist = folded >= 3 && extended === 0;
        // El centro de la palma apenas se desplaza al abrir los dedos.
        const center = palmCenter(lm);
        const crudo = { x: 1 - center.x, y: center.y };
        // El «agarre» sigue siendo el centro pulgar-índice, que es donde se
        // nota el pellizco.
        const agarre = {
          x: 1 - (lm[THUMB_TIP].x + lm[INDEX_TIP].x) / 2,
          y: (lm[THUMB_TIP].y + lm[INDEX_TIP].y) / 2,
        };

        let state = this.handStates.get(label);
        if (!state) {
          state = {
            pinching: false, pinchStart: 0, grab: agarre, point: crudo, toques: [],
            aimAt: -Infinity, aimSince: null, aimFrames: 0,
            fistSince: null, fistFrames: 0, fistLatched: false, lastSeen: ahora, reach: null,
          };
          this.handStates.set(label, state);
        }
        if (ahora - state.lastSeen > MAX_FRAME_GAP_MS) {
          state.aimAt = -Infinity;
          state.aimSince = state.fistSince = null;
          state.aimFrames = state.fistFrames = 0;
          state.fistLatched = state.pinching = false;
          state.pinchStart = 0;
          state.toques.length = 0;
          state.reach = null;
        }
        state.lastSeen = ahora;

        let click = null;
        if (openPalm) {
          const reach = palmReach(lm, center);
          if (state.reach) {
            for (const side of Object.keys(reach)) {
              reach[side] = state.reach[side] + (reach[side] - state.reach[side]) * 0.28;
            }
          }
          state.reach = reach;
          state.aimSince ??= ahora;
          state.aimFrames++;
          if (state.aimFrames >= 3 && ahora - state.aimSince >= AIM_CONFIRM_MS) {
            state.aimAt = ahora;
            state.fistLatched = false;
          }
        } else {
          state.aimSince = null;
          state.aimFrames = 0;
        }
        if (fist && !state.fistLatched && ahora - state.aimAt <= AIM_GRACE_MS) {
          state.fistSince ??= ahora;
          state.fistFrames++;
          if (state.fistFrames >= 3 && ahora - state.fistSince >= FIST_CONFIRM_MS) {
            state.fistLatched = true;
            state.toques.length = 0;
            click = { ...state.point, reach: state.reach, etiqueta: 'puño' };
          }
        } else {
          state.fistSince = null;
          state.fistFrames = 0;
        }

        // --- PELLIZCO: entrar y salir ---
        const estaba = state.pinching;
        if (fist || indexOnly || state.fistLatched) {
          state.pinching = false;
          state.pinchStart = 0;
        } else if (estaba && pinchRatio > PINCH_OFF) state.pinching = false;
        else if (!estaba && pinchRatio < PINCH_ON) state.pinching = true;

        if (state.pinching && !estaba) {
          state.pinchStart = ahora;                 // empieza el pellizco
        } else if (!state.pinching && estaba) {
          // Se acaba de soltar: si ha sido rápido, es un toque.
          if (state.pinchStart && ahora - state.pinchStart <= TOQUE_MS) {
            state.toques.push(ahora);
            if (state.toques.length > 3) state.toques.shift();
            const previa = state.toques[state.toques.length - 2];
            if (previa !== undefined && ahora - previa <= DOBLE_MS) {
              state.toques.length = 0;
              click = {
                ...state.point, reach: state.reach,
                etiqueta: 'doble pellizco',
              };
            }
          }
          state.pinchStart = 0;
        }

        state.grab = {
          x: state.grab.x + (agarre.x - state.grab.x) * SMOOTHING,
          y: state.grab.y + (agarre.y - state.grab.y) * SMOOTHING,
        };
        // Mientras se cierra la mano, conserva el punto que muestra el puntero.
        if (openPalm || state.pinching) {
          const movement = dist2d(state.point, crudo);
          const smooth = movement > 0.06 ? 0.62 : PUNTERO_SUAVE;
          if (movement > 0.0025) {
            state.point = {
              x: state.point.x + (crudo.x - state.point.x) * smooth,
              y: state.point.y + (crudo.y - state.point.y) * smooth,
            };
          }
        }

        if (state.pinching) pinchedGrabs.push(state.grab);
        const holdPointer = ahora - state.aimAt <= AIM_GRACE_MS;
        const guide = state.fistLatched ? 'clicked' : state.fistSince !== null ? 'closing'
          : openPalm ? (holdPointer ? 'ready' : 'aiming') : 'hand';
        punteros.push({ label, ...state.point, reach: state.reach,
                        pinching: state.pinching, openPalm, holdPointer, scale: handScale, click, guide });
      });

      for (const k of this.handStates.keys()) {
        if (!vistos.has(k)) this.handStates.delete(k);
      }

      const principal = punteros.find((p) => p.label === this.primaryLabel)
        || punteros.reduce((best, p) => !best || p.scale > best.scale ? p : best, null);
      if (principal && principal.label !== this.primaryLabel) {
        const state = this.handStates.get(principal.label);
        state.aimAt = -Infinity;
        state.fistSince = null;
        state.fistFrames = 0;
        state.fistLatched = false;
        state.pinchStart = 0;
        state.toques.length = 0;
        principal.guide = principal.openPalm ? 'aiming' : 'hand';
        principal.holdPointer = false;
        principal.click = null;
      }
      this.primaryLabel = principal?.label ?? null;
      if (this.callbacks.onPointer) {
        const showPointer = principal && (principal.openPalm || principal.pinching || principal.holdPointer);
        this.callbacks.onPointer(showPointer ? principal : null, punteros.length);
      }
      if (principal?.click) this.callbacks.onClick?.(principal.click);

      const mode = pinchedGrabs.length >= 2 ? 'zoom' : pinchedGrabs.length === 1 ? 'spin'
        : principal ? 'point' : 'idle';

      if (mode !== this.prevMode) {
        this.prevSpinGrab = null;
        this.prevZoomDist = null;
        this.prevMode = mode;
      }

      if (mode === 'spin') {
        const grab = pinchedGrabs[0];
        if (this.prevSpinGrab) {
          const dx = grab.x - this.prevSpinGrab.x;
          const dy = grab.y - this.prevSpinGrab.y;
          if (Math.abs(dx) > 1e-4 || Math.abs(dy) > 1e-4) {
            this.callbacks.onRotate(dx * ROTATE_SPEED, dy * ROTATE_SPEED);
          }
        }
        this.prevSpinGrab = grab;
      } else if (mode === 'zoom') {
        const d = Math.hypot(
          pinchedGrabs[0].x - pinchedGrabs[1].x,
          pinchedGrabs[0].y - pinchedGrabs[1].y
        );
        if (this.prevZoomDist && d > 1e-4) {
          // Convención de cámara (como OrbitControls dolly): factor = prev/dist.
          // Abrir las manos (d crece) → factor < 1 → la cámara se acerca.
          // Los consumidores que escalan TAMAÑOS (fuente de lector, tarjetas)
          // deben usar 1/factor para que abrir agrande.
          const factor = Math.min(1.18, Math.max(0.85, this.prevZoomDist / d));
          this.callbacks.onZoom(factor);
        }
        this.prevZoomDist = d;
      }

      this.emitStatus({ hands: punteros.length, mode, guide: principal?.guide ?? problema });
    }

    emitStatus(status) {
      if (
        status.hands !== this.lastStatus?.hands ||
        status.mode !== this.lastStatus?.mode ||
        status.guide !== this.lastStatus?.guide
      ) {
        this.lastStatus = status;
        this.callbacks.onStatus?.({ ...status, hint: HAND_GUIDE[status.guide] || '' });
      }
    }

    drawOverlay(landmarks) {
      const ctx = this.overlay.getContext('2d');
      if (!ctx) return;
      if (this.overlay.classList.contains('camera-overlay') && this.video.closest('.camera-frame')
          && this.video.videoWidth && this.video.videoHeight) {
        if (this.overlay.width !== this.video.videoWidth || this.overlay.height !== this.video.videoHeight) {
          this.overlay.width = this.video.videoWidth;
          this.overlay.height = this.video.videoHeight;
        }
      }
      const { width, height } = this.overlay;
      ctx.clearRect(0, 0, width, height);
      const marginX = width * FRAME_MARGIN;
      const marginY = height * FRAME_MARGIN;
      const corner = Math.min(width, height) * 0.075;
      ctx.lineWidth = Math.max(2, height * 0.005);
      ctx.strokeStyle = this.lastStatus?.guide === 'ready' ? '#92edbc'
        : this.lastStatus?.guide === 'edge' || this.lastStatus?.guide === 'far' ? '#ffd479' : '#c1e7fa';
      const right = width - marginX;
      const bottom = height - marginY;
      ctx.beginPath();
      for (const [x, y, dx, dy] of [[marginX, marginY, 1, 1], [right, marginY, -1, 1],
        [marginX, bottom, 1, -1], [right, bottom, -1, -1]]) {
        ctx.moveTo(x, y + dy * corner);
        ctx.lineTo(x, y);
        ctx.lineTo(x + dx * corner, y);
      }
      ctx.stroke();

      for (const lm of landmarks) {
        if (lm.length !== 21 || lm.some((p) => !Number.isFinite(p?.x) || !Number.isFinite(p?.y))) continue;
        const thumb = lm[THUMB_TIP];
        const index = lm[INDEX_TIP];
        const tx = (1 - thumb.x) * width;
        const ty = thumb.y * height;
        const ix = (1 - index.x) * width;
        const iy = index.y * height;

        const handScale = dist2d(lm[WRIST], lm[MIDDLE_MCP]);
        const pinched = handScale > 1e-6 && dist2d(thumb, index) / handScale < PINCH_ON;

        ctx.strokeStyle = pinched ? '#8fc9e0' : 'rgba(93,166,204,0.5)';
        ctx.lineWidth = pinched ? 2 : 1;
        ctx.beginPath();
        ctx.moveTo(tx, ty);
        ctx.lineTo(ix, iy);
        ctx.stroke();

        ctx.fillStyle = pinched ? '#8fc9e0' : 'rgba(93,166,204,0.7)';
        const pts = [[tx, ty], [ix, iy]];
        for (const [x, y] of pts) {
          ctx.beginPath();
          ctx.arc(x, y, pinched ? 5 : 3, 0, Math.PI * 2);
          ctx.fill();
        }
        // Muestra la mano completa para que se vea el encuadre.
        ctx.strokeStyle = pinched ? 'rgba(143,201,224,0.75)' : 'rgba(93,166,204,0.3)';
        ctx.lineWidth = pinched ? 2 : 1;
        ctx.beginPath();
        for (const [a, b] of HAND_BONES) {
          if (!lm[a] || !lm[b]) continue;
          ctx.moveTo((1 - lm[a].x) * width, lm[a].y * height);
          ctx.lineTo((1 - lm[b].x) * width, lm[b].y * height);
        }
        ctx.stroke();
        const center = palmCenter(lm);
        ctx.fillStyle = pinched ? '#ffd479' : 'rgba(185,230,245,0.95)';
        ctx.beginPath();
        ctx.arc((1 - center.x) * width, center.y * height, 5, 0, Math.PI * 2);
        ctx.fill();
      }
    }
  }

  window.JarvisGestures = { HandTracker, loadMediaPipe, acquireCameraStream, pointerPosition };
})();
