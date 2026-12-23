/* Gestos de mano DENTRO de la ventana del orbe.
 *
 * El orbe es pequeño y está casi siempre en medio de la pantalla, así que la
 * caja de la cámara se pone como una banda discreta en una esquina y se puede
 * plegar. La mano funciona como una tableta: mueve el puntero sobre el orbe y
 * cerrar el puño tras señalar devuelve a la ventana principal.
 */
(function () {
  const capa = document.getElementById('handLayer');
  const btn = document.getElementById('gesturesBtn');
  const video = document.getElementById('camVideo');
  const overlay = document.getElementById('camOverlay');
  const estado = document.getElementById('cameraStatus');
  const cursor = document.getElementById('handCursor');
  if (!capa || !btn || !video || !overlay || !window.JarvisGestures) return;

  let tracker = null;

  function pista(texto, listo = false) {
    estado.textContent = texto || '';
    estado.classList.toggle('ok', listo);
  }

  function parar() {
    if (tracker) { try { tracker.stop(); } catch { /* noop */ } }
    tracker = null;
    if (cursor) cursor.hidden = true;
    btn.setAttribute('aria-pressed', 'false');
    btn.textContent = '👐 GESTOS';
    capa.classList.remove('on', 'camera-error');
    pista('Gestos apagados');
  }

  function moverCursor(p) {
    if (!cursor) return;
    if (!p) { cursor.hidden = true; return; }
    const position = window.JarvisGestures.pointerPosition(p);
    cursor.hidden = false;
    cursor.style.left = (position.x * (window.innerWidth - 1)) + 'px';
    cursor.style.top = (position.y * (window.innerHeight - 1)) + 'px';
    cursor.classList.toggle('pinching', !!p.pinching);
  }

  function clic() {
    if (cursor) {
      cursor.classList.add('clicking');
      setTimeout(() => cursor.classList.remove('clicking'), 220);
    }
    if (window.jarvisAPI && window.jarvisAPI.restoreMain) {
      window.jarvisAPI.restoreMain();
    }
    const c = document.getElementById('orbContainer');
    if (c && typeof c.click === 'function') c.click();
  }

  async function arrancar() {
    if (tracker) { parar(); return; }
    btn.textContent = '…';
    btn.setAttribute('aria-pressed', 'true');
    capa.classList.remove('camera-error');
    try {
        const Tracker = window.JarvisGestures.HandTracker;
      tracker = new Tracker(video, overlay, {
        onPointer: (p) => moverCursor(p),
        onClick: () => clic(),
        // En el orbe no hay tarjetas que arrastrar: el pellizco gira el orbe.
        onRotate: (dx, dy) => { /* el orbe no gira con la mano: se deja */ void dx; void dy; },
        onZoom: () => { /* el zoom del orbe no aporta aquí */ },
        onStatus: (s) => pista(s.hint, s.guide === 'ready'),
      });
      capa.classList.add('on');
      pista('Abriendo cámara…');
      const activeTracker = tracker;
      await activeTracker.start();
      if (tracker !== activeTracker || !activeTracker.running) return;
      btn.textContent = '👐 ON';
    } catch (e) {
      if (tracker) tracker.stop();
      tracker = null;
      btn.textContent = '👐 GESTOS';
      btn.setAttribute('aria-pressed', 'false');
      capa.classList.remove('on');
      capa.classList.add('camera-error');
      pista('Cámara no disponible: ' + String((e && e.message) || e).slice(0, 80));
    }
  }

  btn.addEventListener('click', arrancar);
  window.addEventListener('beforeunload', parar);
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) parar();
  });

  pista('Gestos apagados');
})();
