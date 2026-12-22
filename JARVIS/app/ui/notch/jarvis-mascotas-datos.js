// Las cinco mascotas: sus estados y su dibujo. Un animalito original por agente,
// todos con el mismo motor de dibujo para que sean de la misma familia.

import { G, mixC, manitas, brazo, globo, ojos, mofletes } from './jarvis-mascotas-nucleo.js';

// ── Lo que comparten todos ───────────────────────────────────────────────────
// Cada animal solo aporta su cuerpo, su cara y sus colores; los estados, los
// brazos y los objetos (portatil, lupa, notas...) son los mismos.

const DEF = {
  eh: 1, hp: 0, xx: 0, h: 18, bobA: 2, bobS: 2, sw: 0, swS: 2, hop: 0, ly: 0,
  shake: 0, dz: 0, an: 0, dw: .8, bp: 0, hn: 0, hm: 0, rX: 54, rY: 14,
  lX: -54, lY: 14, hwx: 0, hwy: 0, lp: 0, cd: 0, pb: 0, cs: 0, nt: 0, bs: 1, tl: 0,
  te: .35, ch: .35, ml: 0, lu: 0, fl: 0, es: 0, cn: 0, bb: 0,
};
const ESTADOS = {
  reposo: { l: 'en reposo', sy: 'dots', bs: 0, sw: .35, swS: 1.2, bobA: 2.5, bobS: 1.6 },
  saludo: { l: '¡hola!', sy: 'dots', bs: 0, eh: 1.15, hn: 1, rX: 60, rY: -22, hwx: 7, hwy: 3, sw: .3, swS: 7, hop: .25, ch: .8 },
  pensando: { l: 'pensando…', sy: 'dots', eh: .85, ly: -.8, hn: 1, rX: 16, rY: 24, cs: 1, dw: 3.5, tl: -.2, bobA: 3, ch: 1, te: .6 },
  programando: { l: 'programando', sy: 'dots', eh: .6, hn: 1, hm: 1, rX: 22, rY: 50, lX: -22, lY: 50, hwy: 3.5, swS: 12, lp: 1, cd: 1, dw: 3.5, tl: .06, bobA: 1, te: 1, ch: .7 },
  compilando: { l: 'pasando pruebas', sy: 'dots', eh: .8, h: 40, hn: 1, hm: 1, rX: 22, rY: 50, lX: -22, lY: 50, lp: 1, pb: 1, dw: 3.5, bobA: 1, te: .7, ch: .7 },
  depurando: { l: 'buscando', sy: 'dots', lu: 1, hn: 1, rX: 40, rY: -4, hwx: 9, hwy: 3, swS: 3, bobA: 1.5, te: .6, ch: .6 },
  permiso: { l: '¿me das permiso?', sy: '?', eh: 1.3, h: 42, hn: 1, hm: 1, rX: 58, rY: -4, lX: -58, lY: -4, bobA: 4, bobS: 4, hwy: 3, swS: 5 },
  error: { l: 'algo ha fallado', sy: '×', eh: .8, h: 355, shake: 1, xx: 1, hn: 1, hm: 1, rX: 36, rY: -36, lX: -36, lY: -36, ch: 0 },
  terminado: { l: '¡hecho!', sy: '✓', hp: 1, h: 125, hop: .9, sw: .2, swS: 6, hn: 1, hm: 1, rX: 58, rY: -38, lX: -58, lY: -38, hwy: 5, ch: 1 },
  baile: { l: '♪', sy: '♪', hp: 1, sw: 1, swS: 5, hop: 1, bobA: 3, bobS: 5, hn: 1, hm: 1, rX: 60, rY: 6, lX: -60, lY: 6, hwx: 9, hwy: 11, nt: 1, te: 1 },
  mareado: { l: '@_@', sy: '@', eh: .9, dz: 1, sw: .25, swS: 7, ch: 0 },
  dormido: { l: 'zzz', sy: 'z', eh: .05, h: 225, bobA: 3, bobS: 1, tl: .25, te: .15, ch: 0 },
};

const elipse = (c, x, y, a, b, giro = 0) => { c.beginPath(); c.ellipse(x, y, a, b, giro, 0, 7); };
function relleno(c, color, borde, grosor = 1.5) {
  c.fillStyle = color; c.fill();
  if (borde) { c.strokeStyle = borde; c.lineWidth = grosor; c.stroke(); }
}
function chispa(c, r) {
  c.beginPath();
  for (let i = 0; i < 8; i++) {
    const a = i * Math.PI / 4 - Math.PI / 2, k = i % 2 ? r * .3 : r;
    c.lineTo(Math.cos(a) * k, Math.sin(a) * k);
  }
  c.closePath();
}
function piernas(c, color, oscuro) {
  for (const s of [-1, 1]) { elipse(c, s * 18, 54, 13, 8); relleno(c, color, oscuro, 1.8); }
}

function creaAnimal(A) {
  return (c, u, st, L) => {
    const { P, ph, t, sp, grande, estado, ancho } = st;
    const hc = (l, a) => `hsla(${P.h},90%,${l}%,${a})`;
    const sy = Math.sin(ph.s);
    const hop = Math.abs(sy) * P.hop * 14 + P.fl * 16, bob = Math.sin(ph.b) * P.bobA;
    const bt = t - (st.parpadeo === undefined ? t - 9 : st.parpadeo);
    const blink = bt < .16 ? Math.sin(bt / .16 * 3.1416) : 0;
    const ly = L.y + P.ly, ee = Math.max(.1, P.eh * (1 - blink * .92));
    const x = { P, ph, t, u, sy };

    elipse(c, 0, 66, 40 - hop * .6, 5); relleno(c, A.sombra);
    const g = c.createRadialGradient(0, 0, 20, 0, 0, 92);
    g.addColorStop(0, hc(58, .2)); g.addColorStop(1, hc(58, 0));
    c.fillStyle = g; c.fillRect(-100, -100, 200, 200);

    c.translate(sy * P.sw * 10 + Math.sin(t * 41) * P.shake * 2, 6 + bob - hop);
    c.rotate(sy * P.sw * .1 + P.tl * .3 + Math.sin(ph.d) * P.dz * .12 + Math.sin(t * 37) * P.shake * .04);
    const br = Math.sin(t * 2) * .016;
    c.scale(1 + br, 1 - br);
    c.lineCap = c.lineJoin = 'round';

    A.cuerpo(c, x);

    c.save(); c.translate(L.x * 3, A.caraY + L.y * 2);
    const k = Math.max(.001, 1 - P.es); c.scale(k, k);
    if (A.rostro) A.rostro(c, x);
    c.shadowColor = 'transparent';
    ojos(c, P, ph, t, L.x, ly, ee, 0, A.ojo, A.separa, 0, { rx: 6, ry: 8.6, lw: 3, brillo: 1, redondo: 1, ...A.ojos });
    mofletes(c, .5, '255,120,110', A.mofleteY || 10, 5.5, 3);
    if (A.sobreOjos) A.sobreOjos(c, x);
    if (A.boca) {
      c.strokeStyle = A.trazo; c.lineWidth = 2.3; c.lineCap = 'round';
      c.beginPath();
      if (P.xx > .5) c.arc(0, A.boca + 9, 4.5, 3.6, 5.8); else c.arc(0, A.boca, 4 + P.hp * 2.5, .5, 2.64);
      c.stroke();
    }
    c.restore();
    if (A.delante) A.delante(c, x);

    c.textAlign = 'center'; c.textBaseline = 'middle';
    if (P.cs > .02) {
      c.globalAlpha = Math.min(1, P.cs); c.fillStyle = A.claro; c.font = 'bold 12px ui-monospace,Consolas,monospace';
      ['{ }', '>_', '?'].forEach((gl, i) => { const a = ph.d * .3 + i * 2.094; c.fillText(gl, 16 + Math.cos(a) * 38, -58 + Math.sin(a) * 9); });
      c.globalAlpha = 1;
    }
    if (P.dz > .02) {
      c.fillStyle = '#ffe58a'; c.globalAlpha = Math.min(1, P.dz); c.font = 'bold 11px system-ui';
      for (let i = 0; i < 3; i++) { const a = ph.d * .8 + i * 2.094; c.fillText('★', Math.cos(a) * 36, -56 + Math.sin(a) * 7); }
      c.globalAlpha = 1;
    }
    if (P.nt > .02) {
      c.fillStyle = A.claro; c.font = 'bold 14px system-ui';
      for (let i = 0; i < 3; i++) { const p = (ph.w * .15 + i / 3) % 1; c.globalAlpha = Math.min(1, P.nt) * (1 - p); c.fillText('♪', 56 + Math.sin(p * 9 + i) * 7, -10 - p * 44); }
      c.globalAlpha = 1;
    }

    // Portatil: la tapa mira hacia fuera y ensena lo que va escribiendo.
    if (P.lp > .02) {
      c.save(); c.globalAlpha = Math.min(1, P.lp); c.translate(0, (1 - P.lp) * 34);
      c.beginPath(); c.roundRect(-31, 25, 62, 31, 5); relleno(c, '#1f1d22', A.claro, 1.8);
      c.save(); c.beginPath(); c.rect(-28, 28, 56, 25); c.clip();
      if (P.pb > .3) {
        c.beginPath(); c.roundRect(-22, 38, 44, 5, 2.5); relleno(c, 'rgba(255,255,255,.18)');
        c.beginPath(); c.roundRect(-22, 38, Math.max(4, 44 * ((ph.c * .15) % 1)), 5, 2.5); relleno(c, '#8fd694');
      } else {
        for (let i = 0; i < 4; i++) {
          c.fillStyle = A.fiesta[i];
          c.fillRect(-24 + (i % 2) * 6, 28 + ((i * 7 + ph.c * 5) % 28), 14 + ((i * 11) % 24), 2.6);
        }
      }
      c.restore();
      c.beginPath(); c.roundRect(-36, 55, 72, 5, 2.5); relleno(c, A.claro);
      c.restore();
    }

    const { R, Lh, bbm, barY } = manitas(c, P, ph, t, {}, 0);
    if (bbm > .02) {
      c.save(); c.globalAlpha = bbm;
      c.beginPath(); c.roundRect(-58, barY - 2, 116, 4, 2); relleno(c, '#cfd3dc');
      for (const s of [-1, 1]) for (const [d, a] of [[50, 15], [58, 10]]) {
        c.beginPath(); c.roundRect(s * d - 3.5, barY - a, 7, a * 2, 3); relleno(c, '#4b4f5c', '#9aa0ae', 1.2);
      }
      c.restore();
    }
    brazo(c, 40, R[0], R[1], P.hn, 1, 0, A.brazos, bbm);
    brazo(c, -40, Lh[0], Lh[1], P.hm, -1, 0, A.brazos, bbm);

    if (P.lu > .02) {
      c.save(); c.globalAlpha = Math.min(1, P.lu); c.translate(R[0], R[1] - 13);
      c.strokeStyle = A.claro; c.lineWidth = 3;
      c.beginPath(); c.moveTo(0, 10); c.lineTo(-4, 3); c.stroke();
      elipse(c, -9, -6, 11, 11); c.fillStyle = 'rgba(190,230,255,.35)'; c.fill(); c.stroke();
      c.restore();
    }
    // Malabares: leer, escribir, ejecutar y buscar a la vez.
    if (P.ml > .02) {
      c.font = 'bold 9px ui-monospace,Consolas,monospace';
      ['>_', '{}', '✎', '✓'].forEach((gl, i) => {
        const v = (t * .55 + i / 4) % 1;
        c.save(); c.globalAlpha = Math.min(1, P.ml); c.translate(-46 + v * 92, -4 - Math.sin(v * Math.PI) * 74);
        elipse(c, 0, 0, 9, 9); relleno(c, ['#fff1e4', '#f3d9b1', '#cfe8d0', '#ffd0bd'][i]);
        c.fillStyle = '#5c2817'; c.fillText(gl, 0, .5); c.restore();
      });
    }
    // Candado que se abre una y otra vez.
    if (P.cn > .02) {
      const abre = Math.max(0, Math.sin(t * 2.2));
      c.save(); c.globalAlpha = Math.min(1, P.cn); c.translate(0, 46);
      c.save(); c.translate(7, -8 - abre * 3); c.rotate(abre * .6);
      c.strokeStyle = '#dfe5ea'; c.lineWidth = 4;
      c.beginPath(); c.moveTo(0, 5); c.lineTo(0, -4); c.arc(-7, -4, 7, 0, Math.PI, true); c.lineTo(-14, 3); c.stroke(); c.restore();
      c.beginPath(); c.roundRect(-13, -4, 26, 21, 5); relleno(c, '#f2c14e', '#9a6a12', 1.6);
      elipse(c, 0, 5, 2.8, 2.8); relleno(c, '#5a3b06'); c.fillRect(-1.2, 5, 2.4, 6);
      c.restore();
    }

    if (estado === 'terminado' && grande && Math.random() < .5) sp.push({ x: (Math.random() - .5) * 60, y: -38, vx: (Math.random() - .5) * 70, vy: -70 - Math.random() * 70, l: 1, c: A.fiesta[Math.floor(Math.random() * 4)] });
    if (P.shake > .5 && grande && Math.random() < .4) sp.push({ x: (Math.random() - .5) * 50, y: -44, vx: (Math.random() - .5) * 40, vy: -40, l: 1, c: '#3b2a4a' });
    for (const p of sp) { c.globalAlpha = Math.max(0, Math.min(1, p.l)); elipse(c, p.x, p.y, 2.4, 2.4); relleno(c, p.c); }
    c.globalAlpha = 1;
    c.restore();
    globo(c, ancho, P.h, P, ph, sy, P.bp, { sy: (ESTADOS[estado] || {}).sy || 'dots', globoS: 70, globoL: 50 }, P.bobA, hop, -40);
  };
}

// ── Jarvi · JARVIS ───────────────────────────────────────────────────────────
// Un buho mayordomo: monoculo y pajarita, porque lo ve todo y esta para servir.

const pintaJarvi = creaAnimal({
  sombra: 'rgba(91,141,239,.18)', claro: '#dfe9ff', trazo: '#1a2547', ojo: '#14203f', separa: 18, caraY: -6,
  ojos: { rx: 7.5, ry: 9.5 }, mofleteY: 19,
  fiesta: ['#5b8def', '#f2c14e', '#a9c6ff', '#ffffff'],
  brazos: { brazoOscuro: '#243a7a', brazo: '#4a78d8', brazoClaro: '#8fb2f7', mano: '#ffffff', manoBorde: '#c8d4ee' },
  cuerpo(c, { P, t }) {
    for (const s of [-1, 1]) {
      // Patas, y alas pegadas al cuerpo que se abren al volar.
      c.strokeStyle = '#d99a2b'; c.lineWidth = 4.5;
      for (const d of [-6, 0, 6]) { c.beginPath(); c.moveTo(s * 16, 48); c.lineTo(s * 16 + d, 58); c.stroke(); }
      c.save(); c.translate(s * 40, -6);
      c.rotate(-s * (.12 + P.fl * (1.25 + Math.sin(t * 15) * .6)));
      elipse(c, s * 5, 26, 13, 32, -s * .12); relleno(c, '#3561c2', '#243a7a', 1.8);
      c.strokeStyle = 'rgba(190,212,255,.45)'; c.lineWidth = 2;
      for (const y of [30, 40]) { c.beginPath(); c.arc(s * 5, y, 7, .4, 2.7); c.stroke(); }
      c.restore();
    }
    c.beginPath(); c.moveTo(-36, -58);
    c.quadraticCurveTo(-24, -46, 0, -46); c.quadraticCurveTo(24, -46, 36, -58);
    c.bezierCurveTo(52, -34, 54, 18, 38, 38); c.quadraticCurveTo(0, 62, -38, 38);
    c.bezierCurveTo(-54, 18, -52, -34, -36, -58); c.closePath();
    relleno(c, G(c.createRadialGradient(-14, -30, 4, 0, 0, 74), '#93b6ff', '#4f80e6', '#2b4da6'), 'rgba(220,232,255,.5)');
    elipse(c, 0, 34, 25, 18); relleno(c, '#eaf0ff');
    c.strokeStyle = '#a9c0ee'; c.lineWidth = 2;
    for (const [x, y] of [[-10, 36], [0, 36], [10, 36], [-5, 44], [5, 44]]) { c.beginPath(); c.arc(x, y - 3, 4, .3, 2.84); c.stroke(); }
  },
  rostro(c) {
    for (const s of [-1, 1]) { elipse(c, s * 18, -2, 19.5, 20.5); relleno(c, '#f4f7ff', '#b9ccf5', 1.6); }
  },
  sobreOjos(c, { P }) {
    c.beginPath(); c.moveTo(-6, 7); c.quadraticCurveTo(0, 3, 6, 7); c.lineTo(0, 17 - P.hp * 2); c.closePath();
    relleno(c, '#f2b53a', '#a86e10', 1.4);
    c.strokeStyle = '#f2c14e'; c.lineWidth = 3; elipse(c, 18, -3, 15, 15); c.stroke();
    c.lineWidth = 1.4; c.beginPath(); c.moveTo(32, 3); c.quadraticCurveTo(43, 18, 34, 32); c.stroke();
  },
  delante(c) {
    for (const s of [-1, 1]) { c.beginPath(); c.moveTo(0, 22); c.lineTo(s * 14, 15); c.quadraticCurveTo(s * 17, 22, s * 14, 29); c.closePath(); relleno(c, '#1c2748', '#f2c14e', 1.3); }
    elipse(c, 0, 22, 3.6, 3.6); relleno(c, '#f2c14e');
  },
});

// ── Tinta · Claude Code ──────────────────────────────────────────────────────
// Un pulpito terracota: un brazo por herramienta, tinta porque escribe, y una
// chispa que se enciende cuando piensa.

const pintaTinta = creaAnimal({
  sombra: 'rgba(217,119,87,.16)', claro: '#ffe2c8', trazo: '#2d140c', ojo: '#2d140c', separa: 17, caraY: -1, boca: 8,
  fiesta: ['#d97757', '#f3d9b1', '#8fd694', '#fff1cf'],
  brazos: { brazoOscuro: '#7e3823', brazo: '#d97757', brazoClaro: '#f0a184', mano: '#ffe3d3', manoBorde: '#eeb298' },
  cuerpo(c, { P, ph, t, u }) {
    // Tentaculos: ondulan mas cuanto mas trabaja.
    for (const [color, grosor] of [['#7e3823', 15], ['#c9684a', 12]]) {
      c.strokeStyle = color; c.lineWidth = grosor;
      for (let i = 0; i < 6; i++) {
        const x = -35 + i * 14, onda = Math.sin(t * (2 + P.te * 4) + i * 1.1) * (2 + P.te * 5);
        const fuera = (i - 2.5) * 4.5;
        c.beginPath(); c.moveTo(x, 20);
        c.quadraticCurveTo(x + fuera * .3 - onda, 42, x + fuera + onda, 55 - Math.abs(onda) * .5);
        c.stroke();
      }
    }
    c.beginPath(); c.moveTo(-43, 26);
    c.bezierCurveTo(-60, -14, -40, -50, 0, -50); c.bezierCurveTo(40, -50, 60, -14, 43, 26);
    c.quadraticCurveTo(0, 38, -43, 26); c.closePath();
    relleno(c, G(c.createRadialGradient(-16, -28, 4, 0, -4, 66), '#ffc3a3', '#df7f5e', '#a34d32'), 'rgba(255,235,220,.45)');
    elipse(c, -22, -36, 13, 5, -.5); relleno(c, 'rgba(255,255,255,.4)');
    for (const [x, y, r] of [[29, -28, 4.2], [37, -17, 2.8], [21, -37, 2.5]]) { elipse(c, x, y, r, r); relleno(c, 'rgba(126,56,35,.3)'); }
    const lz = Math.max(0, Math.min(1, P.ch));
    c.save(); c.translate(0, -60 + Math.sin(ph.b + 1) * 2);
    c.rotate(Math.sin(t * 1.3) * .2 + t * lz * lz * 1.5);
    c.shadowColor = '#ffd9a8'; c.shadowBlur = (4 + 16 * lz) * u;
    c.fillStyle = mixC('#d9a08a', '#fff1cf', lz);
    chispa(c, 9 + lz * 4 + Math.sin(t * 6) * lz); c.fill();
    c.restore();
  },
});

// ── Codi · Codex ─────────────────────────────────────────────────────────────
// Una tortuga: su caparazon es la terminal («shell» es las dos cosas).

const pintaCodi = creaAnimal({
  sombra: 'rgba(45,212,191,.18)', claro: '#d3fff6', trazo: '#0b3a36', ojo: '#0b3a36', separa: 15, caraY: 8, boca: 9,
  fiesta: ['#2dd4bf', '#c9f06b', '#d3fff6', '#f3d9b1'],
  brazos: { brazoOscuro: '#17695f', brazo: '#6fdcc4', brazoClaro: '#b2f3e4', mano: '#d9fff4', manoBorde: '#8fe3cf' },
  cuerpo(c, { P, t }) {
    piernas(c, '#6fdcc4', '#17695f');
    // Aletas y panza asoman por debajo del caparazon.
    for (const s of [-1, 1]) { elipse(c, s * 50, 34, 17, 9, s * .55); relleno(c, '#6fdcc4', '#17695f', 1.8); }
    elipse(c, 0, 30, 38, 24); relleno(c, '#f6e9bf', '#b59a55', 1.8);
    c.strokeStyle = 'rgba(181,154,85,.6)'; c.lineWidth = 1.6;
    c.beginPath(); c.moveTo(-22, 45); c.quadraticCurveTo(0, 50, 22, 45); c.stroke();
    c.beginPath(); c.moveTo(-60, 16);
    c.bezierCurveTo(-60, -36, -34, -62, 0, -62); c.bezierCurveTo(34, -62, 60, -36, 60, 16);
    c.quadraticCurveTo(58, 27, 46, 25); c.quadraticCurveTo(0, 14, -46, 25); c.quadraticCurveTo(-58, 27, -60, 16); c.closePath();
    relleno(c, G(c.createRadialGradient(-16, -36, 4, 0, -4, 72), '#2aa392', '#12665c', '#093b38'), '#8df0dc', 2);
    c.save(); c.clip();
    c.strokeStyle = 'rgba(141,240,220,.4)'; c.lineWidth = 2.2;
    for (const s of [-1, 1]) {
      c.beginPath(); c.moveTo(s * 16, -62); c.lineTo(s * 21, -36); c.lineTo(s * 42, -20); c.lineTo(s * 62, -28);
      c.moveTo(s * 42, -20); c.lineTo(s * 44, 8); c.stroke();
    }
    // Reborde.
    c.strokeStyle = '#3fae99'; c.lineWidth = 9;
    c.beginPath(); c.moveTo(-60, 12); c.quadraticCurveTo(-52, 24, -40, 20); c.quadraticCurveTo(0, 11, 40, 20); c.quadraticCurveTo(52, 24, 60, 12); c.stroke();
    c.restore();
    c.beginPath(); c.roundRect(-14, -57, 28, 18, 5); relleno(c, '#06211f', 'rgba(141,240,220,.6)', 1.4);
    c.fillStyle = '#7df7dc'; c.font = 'bold 12px ui-monospace,Consolas,monospace'; c.textAlign = 'center'; c.textBaseline = 'middle';
    c.fillText('>_', 0, -47.5);
    if (P.es > .02) {
      // Dentro solo se ven los ojos.
      elipse(c, 0, 6, 33, 27); relleno(c, '#052522', '#8df0dc', 1.6);
      c.globalAlpha = Math.max(0, P.es * 2 - 1);
      for (const s of [-1, 1]) { elipse(c, s * 9, 6, 4, 5.5 * (Math.sin(t * 1.7) > .97 ? .15 : 1)); relleno(c, '#d3fff6'); }
      c.globalAlpha = 1;
    }
  },
  rostro(c) {
    elipse(c, 0, 0, 37, 31); relleno(c, G(c.createRadialGradient(-12, -14, 3, 0, 0, 44), '#d2fff0', '#7fe3cb', '#3fae99'), '#17695f', 1.6);
    elipse(c, -16, -20, 9, 4, -.5); relleno(c, 'rgba(255,255,255,.5)');
  },
});

// ── Opi · OpenCode ───────────────────────────────────────────────────────────
// Un mapache: trabaja de noche y no hay cerradura que no abra.

const pintaOpi = creaAnimal({
  sombra: 'rgba(74,222,128,.16)', claro: '#dcffe6', trazo: '#1b2026', ojo: '#eafff0', separa: 18, caraY: -4,
  mofleteY: 15, fiesta: ['#4ade80', '#dcffe6', '#f2c14e', '#9aa5b1'],
  brazos: { brazoOscuro: '#2d343c', brazo: '#7d8894', brazoClaro: '#aab4be', mano: '#3a424b', manoBorde: '#262c33' },
  cuerpo(c, { t, P }) {
    // La cola anillada asoma por un lado.
    c.save(); c.translate(32, 42); c.rotate(.55 + Math.sin(t * (1.6 + P.te * 3)) * .14);
    elipse(c, 0, -24, 13, 31); relleno(c, '#8d98a4', '#2d343c', 1.8);
    c.clip(); c.fillStyle = '#2d343c';
    for (const y of [-58, -40, -22]) c.fillRect(-20, y, 40, 8);
    c.restore();
    piernas(c, '#3a424b', '#20262c');
    for (const s of [-1, 1]) {
      c.beginPath(); c.moveTo(s * 44, -24); c.quadraticCurveTo(s * 50, -62, s * 36, -61); c.quadraticCurveTo(s * 22, -58, s * 12, -42); c.closePath();
      relleno(c, '#5d6771', '#2d343c', 1.8);
      c.beginPath(); c.moveTo(s * 38, -34); c.quadraticCurveTo(s * 42, -53, s * 35, -53); c.quadraticCurveTo(s * 27, -50, s * 22, -42); c.closePath(); relleno(c, '#e8c3bd');
    }
    c.beginPath(); c.moveTo(-40, 36);
    c.bezierCurveTo(-62, 0, -44, -48, 0, -48); c.bezierCurveTo(44, -48, 62, 0, 40, 36);
    c.quadraticCurveTo(0, 58, -40, 36); c.closePath();
    relleno(c, G(c.createRadialGradient(-14, -28, 4, 0, 0, 68), '#c3ccd5', '#8d98a4', '#525c67'), 'rgba(235,242,248,.45)');
  },
  rostro(c) {
    for (const s of [-1, 1]) {
      elipse(c, s * 21, -5, 24, 18, s * .3); relleno(c, '#f1f5f7');
      elipse(c, s * 20, -1, 19, 13, s * .42); relleno(c, '#252b32');
    }
    c.beginPath(); c.moveTo(-4, -40); c.lineTo(4, -40); c.lineTo(5, 0); c.lineTo(-5, 0); c.closePath(); relleno(c, '#4a535d');
    elipse(c, 0, 13, 16, 11); relleno(c, '#f1f5f7');
  },
  sobreOjos(c, { P }) {
    elipse(c, 0, 8, 5, 3.6); relleno(c, '#1b2026');
    c.strokeStyle = '#1b2026'; c.lineWidth = 2;
    c.beginPath();
    if (P.xx > .5) c.arc(0, 21, 4.5, 3.6, 5.8); else c.arc(0, 13, 4 + P.hp * 2, .5, 2.64);
    c.stroke();
  },
  delante(c) {
    // Panuelo verde de OpenCode.
    c.beginPath(); c.moveTo(-37, 24); c.quadraticCurveTo(0, 40, 37, 24); c.lineTo(35, 33); c.quadraticCurveTo(0, 48, -35, 33); c.closePath();
    relleno(c, '#4ade80', '#17803f', 1.5);
    c.beginPath(); c.moveTo(-9, 41); c.lineTo(9, 41); c.lineTo(0, 54); c.closePath(); relleno(c, '#35c46b', '#17803f', 1.5);
  },
});

// ── Buffi · Freebuff ─────────────────────────────────────────────────────────
// Un bisonte bebe («buffalo»): fuerte, lanudo y con la chapa de gratis.

const pintaBuffi = creaAnimal({
  sombra: 'rgba(232,121,249,.16)', claro: '#fbe4ff', trazo: '#35103f', ojo: '#2a0c33', separa: 19, caraY: -2,
  mofleteY: 9, fiesta: ['#e879f9', '#f2c14e', '#fbe4ff', '#8fd694'],
  brazos: { brazoOscuro: '#5d2470', brazo: '#c265d6', brazoClaro: '#eaa6f7', mano: '#4a2356', manoBorde: '#341540' },
  cuerpo(c, { ph }) {
    piernas(c, '#4a2356', '#2c1036');
    for (const s of [-1, 1]) {
      // Cuerno y oreja.
      c.beginPath(); c.moveTo(s * 30, -34); c.quadraticCurveTo(s * 56, -34, s * 50, -64); c.quadraticCurveTo(s * 44, -48, s * 22, -46); c.closePath();
      relleno(c, G(c.createLinearGradient(0, -64, 0, -32), '#fffaf0', '#f0d9ae', '#b98f55'), '#7a5526', 1.6);
      elipse(c, s * 51, -14 + Math.sin(ph.b) * 1.5, 12, 7, s * .35); relleno(c, '#a94cbd', '#5d2470', 1.6);
      elipse(c, s * 51, -13 + Math.sin(ph.b) * 1.5, 6.5, 3.5, s * .35); relleno(c, '#f3b8ea');
    }
    c.beginPath(); c.moveTo(-42, 34);
    c.bezierCurveTo(-60, -10, -42, -48, 0, -48); c.bezierCurveTo(42, -48, 60, -10, 42, 34);
    c.quadraticCurveTo(0, 60, -42, 34); c.closePath();
    relleno(c, G(c.createRadialGradient(-14, -26, 4, 0, 0, 68), '#f0b0fb', '#c265d6', '#7a338d'), 'rgba(255,235,255,.45)');
    // Flequillo de lana.
    for (const [color, d] of [['#5d2470', 1.6], ['#8a3f9d', 0]]) {
      c.fillStyle = color;
      for (const [x, y, r] of [[-25, -36, 11], [25, -36, 11], [-13, -45, 13], [13, -45, 13], [0, -39, 13], [0, -53, 10]]) { elipse(c, x, y, r + d, r + d); c.fill(); }
    }
  },
  sobreOjos(c, { P }) {
    elipse(c, 0, 15, 22, 13); relleno(c, '#fbdcf5', '#a94cbd', 1.5);
    for (const s of [-1, 1]) { elipse(c, s * 8, 11, 2.8, 3.6, s * .3); relleno(c, '#7a338d'); }
    c.strokeStyle = '#35103f'; c.lineWidth = 2.2;
    c.beginPath();
    if (P.xx > .5) c.arc(0, 25, 4.5, 3.6, 5.8); else c.arc(0, 15, 5 + P.hp * 2, .5, 2.64);
    c.stroke();
  },
  delante(c, { sy }) {
    c.save(); c.translate(0, 40); c.rotate(sy * .08);
    c.beginPath(); c.roundRect(-17, -7, 34, 14, 7); relleno(c, '#f2c14e', '#94630d', 1.6);
    c.fillStyle = '#4f3203'; c.font = 'bold 9.5px system-ui'; c.textAlign = 'center'; c.textBaseline = 'middle';
    c.fillText('FREE', 0, .8); c.restore();
  },
});

const JARVI_S = { ...ESTADOS, vuelo: { l: 'en vuelo', sy: '↑', bs: 0, fl: 1, tl: .2, bobA: 5, bobS: 3 } };
const TINTA_S = { ...ESTADOS, malabares: { l: 'herramientas en paralelo', bs: 0, eh: 1.1, ml: 1, hn: 1, hm: 1, rX: 46, rY: 2, lX: -46, lY: 2, hwy: 7, swS: 6, te: .9, ch: .8 } };
const CODI_S = { ...ESTADOS, escondido: { l: 'en su caparazón', bs: 0, es: 1 } };
const OPI_S = { ...ESTADOS, candado: { l: 'abriendo', bs: 0, cn: 1, hn: 1, hm: 1, rX: 18, rY: 52, lX: -18, lY: 52, ly: .7, te: .8 } };
const BUFFI_S = { ...ESTADOS, pesas: { l: 'entrenando', bs: 0, bb: 1, hn: 1, hm: 1, rX: 40, lX: -40, swS: 3 } };

export const MASCOTAS = {
  jarvi: { def: { ...DEF, h: 218 }, estados: JARVI_S, pintar: pintaJarvi },
  tinta: { def: DEF, estados: TINTA_S, pintar: pintaTinta },
  codi: { def: { ...DEF, h: 172 }, estados: CODI_S, pintar: pintaCodi },
  opi: { def: { ...DEF, h: 142 }, estados: OPI_S, pintar: pintaOpi },
  buffi: { def: { ...DEF, h: 292 }, estados: BUFFI_S, pintar: pintaBuffi },
};

export const DE_PASTILLA = {
  jarvis: 'jarvi',
  // La pastilla de Claude Code se llama integration_claude en Coucou.
  integration_claude: 'tinta',
  'agent_claude-desktop': 'tinta',
  tinta: 'tinta',
  freebuff: 'buffi',
  // La pastilla de Freebuff tambien aparece como agente suelto cuando corre
  // por su cuenta; es la misma mascota, asi que va al mismo sitio.
  agent_freebuff: 'buffi',
  buffi: 'buffi',
  agent_opencode: 'opi',
  opi: 'opi',
  agent_codex: 'codi',
  codi: 'codi',
};

// El estado canonico es el de Coucou; cada mascota lo traduce al suyo, porque
// no todas tienen los mismos adornos.
const CANONICO = {
  idle: 'reposo',
  working: 'programando',
  thinking: 'pensando',
  searching: 'depurando',
  question: 'permiso',
  approval: 'permiso',
  error: 'error',
  finished: 'terminado',
  sleeping: 'dormido',
  dizzy: 'mareado',
  ratelimit: 'mareado',
};

export function deEstado(estado) {
  return CANONICO[estado] || 'reposo';
}

export function estadoPara(id, canonico) {
  const e = MASCOTAS[id] && MASCOTAS[id].estados;
  if (!e) return 'reposo';
  if (e[canonico]) return canonico;
  if (canonico === 'programando' && e.trabajando) return 'trabajando';
  if (canonico === 'depurando' && e.pensando) return 'pensando';
  return 'reposo';
}

// Adornos de cada una: salen en reposo, nunca mientras trabaja. Compilar no esta
// aqui porque es trabajo: lo lanza programaCompilacion() en jarvis-mascotas.js.
export const TIENE = {
  jarvi: ['baile', 'vuelo', 'saludo', 'dormido'],
  tinta: ['baile', 'malabares', 'saludo', 'dormido'],
  codi: ['baile', 'escondido', 'saludo', 'dormido'],
  opi: ['baile', 'candado', 'saludo', 'dormido'],
  buffi: ['baile', 'pesas', 'saludo', 'dormido'],
};

// Todas traen el estado `compilando` en su tabla; el que se ponga a
// compilar mientras trabaja lo decide jarvis-mascotas.js mirando si existe.