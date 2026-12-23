/* El orbe de Win+J se integra con la retícula mediante un lienzo transparente. */
import { createOrbScene } from '../ultron-orb.js';

const stage = document.getElementById('orbStage');
const orb = createOrbScene(stage, { transparent: true, lite: true });
orb.setCompact(true);
orb.setMode('idle');
orb.setLevel(0);

// El módulo puede cargar después de que ya se haya mostrado la pizarra.
orb.skipIntro();
window.__jarvisOrb = orb;

// Conexión independiente al WS del brain (puerto 8000)
let ws = null;
let reconnectTimer = null;

// El brain exige token en el WebSocket (brain/auth.py). En Electron llega por
// el preload; en el navegador por la variable que inyecta el brain al servir la
// pagina. Sin los dos, no hay conexion.
let _q = (typeof window !== 'undefined' && window.JARVIS_TOKEN_URL) || '';
function conectar() {
  clearTimeout(reconnectTimer);
  if (!_q && window.jarvisNet) {
    window.jarvisNet.query().then((q) => {
      _q = q || '';
      abrir();
    }).catch(() => { reconnectTimer = setTimeout(conectar, 5000); });
    return;
  }
  abrir();
}
function abrir() {
  clearTimeout(reconnectTimer);
  try { ws = new WebSocket('ws://127.0.0.1:8000/ws' + _q); } catch { reconnectTimer = setTimeout(conectar, 5000); return; }
  ws.onmessage = (e) => {
    let d;
    try { d = JSON.parse(e.data); } catch { return; }
    if (d.type === 'conversation_state') {
      if (d.state === 'speaking') orb.setMode('speaking');
      else orb.setMode((d.state === 'listening' || d.state === 'thinking') ? 'active' : 'idle');
    } else if (d.type === 'speech_start') {
      orb.setMode('speaking');
    } else if (d.type === 'speech_end') {
      orb.setMode('idle');
    } else if (d.type === 'audio_level') {
      orb.setLevel(d.level || 0);
    }
  };
  ws.onclose = () => { reconnectTimer = setTimeout(conectar, 5000); };
  ws.onerror = () => {};
}
conectar();
