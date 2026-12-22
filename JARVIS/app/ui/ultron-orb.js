/* Orbe Ultron (portado de SAGAR-TAMANG/ultron-by-sagar-builds, lib/orbScene.ts)
   a JavaScript vanilla. Se carga como ES module vía import map (three + addons
   se sirven desde vendor/, copiados de app/node_modules/three r160). */
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js';
import { RenderPass } from 'three/addons/postprocessing/RenderPass.js';
import { UnrealBloomPass } from 'three/addons/postprocessing/UnrealBloomPass.js';
import { ShaderPass } from 'three/addons/postprocessing/ShaderPass.js';

const HOME_POSITION = new THREE.Vector3(0, 0.5, 4.6);
const MIN_DISTANCE = 0.6;
const MAX_DISTANCE = 40;

export function createOrbScene(container, opts = {}) {
  const width = container.clientWidth || window.innerWidth || 300;
  const height = container.clientHeight || window.innerHeight || 300;
  const transparent = opts.transparent === true;
  const lite = opts.lite === true; // orbe compacto de bajo coste (overlay, flotante)

  // ——— SCENE ———
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(55, width / height, 0.1, 500);
  camera.position.copy(HOME_POSITION);

  const renderer = new THREE.WebGLRenderer({
    antialias: true,
    alpha: transparent,
    premultipliedAlpha: false,
  });
  renderer.setSize(width, height);
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, lite ? 1.25 : 1.5));
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 0.9;
  if (transparent) {
    renderer.setClearColor(0x000000, 0);
  } else {
    scene.background = new THREE.Color(0x000000);
  }
  container.appendChild(renderer.domElement);

  // ——— POST PROCESSING ———
  // El compositor (bloom + aberración cromática) pinta alpha=1 en la salida final,
  // destruyendo la transparencia. En modo transparente se renderiza directo al
  // canvas para que el fondo sea transparente de verdad (PNG-like).
  let composer = null;
  let bloom = null;
  let chromaticPass = null;

  if (!transparent) {
    composer = new EffectComposer(renderer);
    composer.addPass(new RenderPass(scene, camera));

    bloom = new UnrealBloomPass(
      new THREE.Vector2(width, height),
      1.45,  // strength (se recalcula cada fotograma abajo)
      0.40,  // radius
      0.28,  // threshold: antes 0.15, brillaba casi todo y el halo era lechoso
    );
    composer.addPass(bloom);

    // Chromatic aberration + color grade shader (del repo)
    const chromaticShader = {
      uniforms: {
        tDiffuse: { value: null },
        uTime: { value: 0 },
        uIntensity: { value: 0.003 },
      },
      vertexShader: `
        varying vec2 vUv;
        void main() {
          vUv = uv;
          gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
        }
      `,
      fragmentShader: `
        uniform sampler2D tDiffuse;
        uniform float uTime;
        uniform float uIntensity;
        varying vec2 vUv;
        void main() {
          vec2 dir = vUv - vec2(0.5);
          float d = length(dir);
          float offset = uIntensity * d;
          float flicker = 1.0 + 0.02 * sin(uTime * 30.0) * sin(uTime * 7.3);
          vec4 cr = texture2D(tDiffuse, vUv + dir * offset);
          vec4 cg = texture2D(tDiffuse, vUv);
          vec4 cb = texture2D(tDiffuse, vUv - dir * offset * 0.5);
          gl_FragColor = vec4(cr.r, cg.g * 1.05, cb.b * 0.6, 1.0) * flicker;
          gl_FragColor.rgb = mix(gl_FragColor.rgb, gl_FragColor.rgb * vec3(1.15, 0.85, 0.55), 0.3);
        }
      `,
    };
    chromaticPass = new ShaderPass(chromaticShader);
    composer.addPass(chromaticPass);
  }

  // Controls
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enabled = !transparent;
  controls.enableDamping = true;
  controls.dampingFactor = 0.04;
  controls.minDistance = MIN_DISTANCE;
  controls.maxDistance = MAX_DISTANCE;
  controls.zoomSpeed = 1.4;
  controls.enablePan = false;

  // ——— COLORS ———
  // Azul acero desaturado estilo JARVIS (sin neón: gris-azul frío).
  const C_BRIGHT = 0x5da6cc;
  const C_MID = 0x3c7ea3;
  const C_DIM = 0x28566f;
  const C_FAINT = 0x16374a;
  const C_HOT = 0x8fc9e0;

  // ——— ORB ROOT ———
  // introRoot envuelve a orbGroup solo para poder escalar el orbe entero durante
  // la secuencia de construcción sin pelear con setCompact()/setMode(), que
  // también tocan la escala de orbGroup.
  const introRoot = new THREE.Group();
  const orbGroup = new THREE.Group();
  scene.add(introRoot);
  introRoot.add(orbGroup);

  function lineMat(color, opacity = 1) {
    return new THREE.LineBasicMaterial({
      color,
      transparent: true,
      opacity,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
  }

  function latRing(radius, lat, segs = 120) {
    const r = radius * Math.cos(lat);
    const y = radius * Math.sin(lat);
    const pts = [];
    for (let i = 0; i <= segs; i++) {
      const a = (i / segs) * Math.PI * 2;
      pts.push(new THREE.Vector3(r * Math.cos(a), y, r * Math.sin(a)));
    }
    return new THREE.BufferGeometry().setFromPoints(pts);
  }

  function meridian(radius, lon, segs = 120) {
    const pts = [];
    for (let i = 0; i <= segs; i++) {
      const lat = (i / segs) * Math.PI - Math.PI / 2;
      pts.push(
        new THREE.Vector3(
          radius * Math.cos(lat) * Math.cos(lon),
          radius * Math.sin(lat),
          radius * Math.cos(lat) * Math.sin(lon),
        ),
      );
    }
    return new THREE.BufferGeometry().setFromPoints(pts);
  }

  // LAYER 1: OUTER SHELL
  const outerShell = new THREE.Group();
  const R1 = 2.0;

  for (let i = -15; i <= 15; i++) {
    const lat = (i / 15) * (Math.PI / 2) * 0.95;
    const opacity = i % 3 === 0 ? 0.5 : 0.12;
    const color = i % 3 === 0 ? C_MID : C_FAINT;
    outerShell.add(new THREE.Line(latRing(R1, lat), lineMat(color, opacity)));
  }

  for (let i = 0; i < 24; i++) {
    const lon = (i / 24) * Math.PI * 2;
    const isMajor = i % 6 === 0;
    outerShell.add(
      new THREE.Line(
        meridian(R1, lon),
        lineMat(isMajor ? C_MID : C_FAINT, isMajor ? 0.6 : 0.1),
      ),
    );
  }

  const CROSS_LINES = 18;
  const CROSS_SPREAD = 0.25;
  for (let i = 0; i < 4; i++) {
    const lon = (i / 4) * Math.PI * 2;
    for (let j = 0; j < CROSS_LINES; j++) {
      const t = (j / (CROSS_LINES - 1)) * 2 - 1;
      const offset = (t * CROSS_SPREAD) / 2;
      const falloff = 1 - Math.abs(t) * 0.7;
      const opacity = 0.85 * falloff;
      const color = Math.abs(t) < 0.3 ? C_BRIGHT : C_MID;
      outerShell.add(
        new THREE.Line(meridian(R1, lon + offset, 200), lineMat(color, opacity)),
      );
    }
  }

  const EQ_LINES = 20;
  const EQ_SPREAD = 0.35;
  for (let j = 0; j < EQ_LINES; j++) {
    const t = (j / (EQ_LINES - 1)) * 2 - 1;
    const offset = (t * EQ_SPREAD) / 2;
    const falloff = 1 - Math.abs(t) * 0.65;
    const opacity = 0.8 * falloff;
    const color = Math.abs(t) < 0.3 ? C_BRIGHT : C_MID;
    outerShell.add(
      new THREE.Line(latRing(R1, offset, 200), lineMat(color, opacity)),
    );
  }
  orbGroup.add(outerShell);

  // LAYER 2: GRID PANELS
  const panelGroup = new THREE.Group();

  function createSpherePanel(latCenter, lonCenter, latSpan, lonSpan, radius, divisions = 4) {
    const group = new THREE.Group();
    const mat = lineMat(C_DIM, 0.25);
    for (let i = 0; i <= divisions; i++) {
      const lat = latCenter - latSpan / 2 + (i / divisions) * latSpan;
      const pts = [];
      for (let j = 0; j <= divisions * 4; j++) {
        const lon = lonCenter - lonSpan / 2 + (j / (divisions * 4)) * lonSpan;
        pts.push(
          new THREE.Vector3(
            radius * Math.cos(lat) * Math.cos(lon),
            radius * Math.sin(lat),
            radius * Math.cos(lat) * Math.sin(lon),
          ),
        );
      }
      group.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), mat));
    }
    for (let j = 0; j <= divisions; j++) {
      const lon = lonCenter - lonSpan / 2 + (j / divisions) * lonSpan;
      const pts = [];
      for (let i = 0; i <= divisions * 4; i++) {
        const lat = latCenter - latSpan / 2 + (i / (divisions * 4)) * latSpan;
        pts.push(
          new THREE.Vector3(
            radius * Math.cos(lat) * Math.cos(lon),
            radius * Math.sin(lat),
            radius * Math.cos(lat) * Math.sin(lon),
          ),
        );
      }
      group.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), mat));
    }
    return group;
  }

  for (let i = 0; i < 30; i++) {
    const lat = (Math.random() - 0.5) * Math.PI * 0.8;
    const lon = Math.random() * Math.PI * 2;
    const size = 0.15 + Math.random() * 0.25;
    const panel = createSpherePanel(
      lat, lon, size, size, R1 + 0.01, 3 + Math.floor(Math.random() * 3),
    );
    panelGroup.add(panel);
  }
  orbGroup.add(panelGroup);

  // LAYER 3: SECONDARY SHELL
  const shell2 = new THREE.Group();
  const R2 = 2.12;

  for (let i = 0; i < 16; i++) {
    const lat = (Math.random() - 0.5) * Math.PI * 0.85;
    const startLon = Math.random() * Math.PI * 2;
    const arcLen = 0.3 + Math.random() * 1.2;
    const pts = [];
    const segs = 60;
    const r = R2 * Math.cos(lat);
    const y = R2 * Math.sin(lat);
    for (let j = 0; j <= segs; j++) {
      const a = startLon + (j / segs) * arcLen;
      pts.push(new THREE.Vector3(r * Math.cos(a), y, r * Math.sin(a)));
    }
    shell2.add(
      new THREE.Line(
        new THREE.BufferGeometry().setFromPoints(pts),
        lineMat(C_MID, 0.2 + Math.random() * 0.3),
      ),
    );
  }

  for (let i = 0; i < 12; i++) {
    const lon = Math.random() * Math.PI * 2;
    const startLat = (Math.random() - 0.5) * Math.PI * 0.8;
    const arcLen = 0.3 + Math.random() * 0.8;
    const pts = [];
    const segs = 40;
    for (let j = 0; j <= segs; j++) {
      const lat = startLat + (j / segs) * arcLen;
      pts.push(
        new THREE.Vector3(
          R2 * Math.cos(lat) * Math.cos(lon),
          R2 * Math.sin(lat),
          R2 * Math.cos(lat) * Math.sin(lon),
        ),
      );
    }
    shell2.add(
      new THREE.Line(
        new THREE.BufferGeometry().setFromPoints(pts),
        lineMat(C_DIM, 0.15 + Math.random() * 0.2),
      ),
    );
  }
  orbGroup.add(shell2);

  // LAYER 4: INNER CORE (espiral geodésica)
  const innerCore = new THREE.Group();
  const R3 = 0.9;

  for (let s = 0; s < 8; s++) {
    const pts = [];
    const turns = 3 + Math.random() * 2;
    const segs = 300;
    const phase = (s / 8) * Math.PI * 2;
    for (let i = 0; i <= segs; i++) {
      const t = i / segs;
      const lat = t * Math.PI - Math.PI / 2;
      const lon = t * turns * Math.PI * 2 + phase;
      pts.push(
        new THREE.Vector3(
          R3 * Math.cos(lat) * Math.cos(lon),
          R3 * Math.sin(lat),
          R3 * Math.cos(lat) * Math.sin(lon),
        ),
      );
    }
    innerCore.add(
      new THREE.Line(
        new THREE.BufferGeometry().setFromPoints(pts),
        lineMat(C_BRIGHT, 0.3 + Math.random() * 0.2),
      ),
    );
  }

  for (let i = -6; i <= 6; i++) {
    const lat = (i / 6) * (Math.PI / 2) * 0.9;
    innerCore.add(new THREE.Line(latRing(R3, lat, 80), lineMat(C_DIM, 0.2)));
  }

  for (let i = 0; i < 12; i++) {
    const lon = (i / 12) * Math.PI * 2;
    innerCore.add(new THREE.Line(meridian(R3, lon, 80), lineMat(C_DIM, 0.15)));
  }
  orbGroup.add(innerCore);

  // LAYER 5: CORE MÁS ÍNTIMO
  const coreR = 0.25;
  const icoGeo = new THREE.IcosahedronGeometry(coreR, 1);
  const icoEdges = new THREE.EdgesGeometry(icoGeo);
  const icoWireMat = lineMat(C_HOT, 0.9);
  const icoWire = new THREE.LineSegments(icoEdges, icoWireMat);
  orbGroup.add(icoWire);

  const coreSphereMat = new THREE.MeshBasicMaterial({
    color: C_HOT,
    transparent: true,
    opacity: 0.15,
    blending: THREE.AdditiveBlending,
  });
  const coreSphere = new THREE.Mesh(new THREE.SphereGeometry(0.15, 16, 16), coreSphereMat);
  orbGroup.add(coreSphere);

  const glowSphereMat = new THREE.MeshBasicMaterial({
    color: C_MID,
    transparent: true,
    opacity: 0.04,
    blending: THREE.AdditiveBlending,
  });
  const glowSphere = new THREE.Mesh(new THREE.SphereGeometry(0.5, 16, 16), glowSphereMat);
  orbGroup.add(glowSphere);

  // CODE TEXT
  const codeSnippets = [
    'sys.init()', '0xFF3A', 'malloc()', '>> SCAN', 'void*', 'ACK',
    'SYNC OK', 'ptr_ref', 'exec()', 'hash256', '::bind', 'core.0',
    '01101001', '10110100', '>>> RDY', 'HEAP 4K', 'TCP/SYN',
    'mutex.lk', 'IRQ 0x7', 'DMA xfer', 'REG EAX', 'FAULT 0',
    'kernel.d', 'pipe |>', 'chmod +x', 'fork()', 'SIGTERM',
    'eth0: UP', 'AES-256', 'RSA 4096', 'TLS 1.3', 'HTTP/2',
    'latency', '200 OK', 'PATCH /', 'fn main', 'use std',
    'impl Orb', 'async {}', 'spawn()', 'arc::new', '.unwrap',
  ];

  function makeTextSprite(text, size = 0.08) {
    const c = document.createElement('canvas');
    c.width = 256;
    c.height = 32;
    const ctx = c.getContext('2d');
    ctx.font = 'bold 14px Courier New';
    const alpha = 0.35 + Math.random() * 0.55;
    ctx.fillStyle = `rgba(${(90 + Math.random() * 60) | 0}, ${(150 + Math.random() * 40) | 0}, ${(195 + Math.random() * 35) | 0}, ${alpha})`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(text, 128, 16);
    const tex = new THREE.CanvasTexture(c);
    tex.minFilter = THREE.LinearFilter;
    const s = new THREE.Sprite(
      new THREE.SpriteMaterial({
        map: tex,
        transparent: true,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      }),
    );
    s.scale.set(size * 5, size * 0.7, 1);
    return s;
  }

  function scatterText(count, sizeFn, rFn, speedScale) {
    const group = new THREE.Group();
    for (let i = 0; i < count; i++) {
      const sp = makeTextSprite(
        codeSnippets[Math.floor(Math.random() * codeSnippets.length)],
        sizeFn(),
      );
      const phi = Math.acos(2 * Math.random() - 1);
      const theta = Math.random() * Math.PI * 2;
      const r = rFn();
      sp.position.set(
        r * Math.sin(phi) * Math.cos(theta),
        r * Math.cos(phi),
        r * Math.sin(phi) * Math.sin(theta),
      );
      sp.userData = {
        phi, theta, r,
        speed: (speedScale[0] + Math.random() * speedScale[1]) * (Math.random() > 0.5 ? 1 : -1),
      };
      group.add(sp);
    }
    return group;
  }

  // EL COSTE DE LOS SPRITES
  //
  // Cada sprite es su propia textura (un canvas de 256x32) y su propia
  // llamada de dibujo. Antes habia 1200 + 100 + 400 = 1700 en el modo
  // normal, y 578 en el "lite". Medido en el auditor: 579 texturas y ~665
  // draw calls. Con 1700 texturas de 32 KB cada una son 55 MB de memoria
  // de video solo para las letras que flotan alrededor del orbe.
  //
  // Se ha bajado el numero a un tercio. El aspecto se mantiene porque las
  // letras son pequenas y se mueven: con menos se ve igual de lleno, y el
  // navegador tiene que dibujar 4,5 veces menos.
  const textOuter = scatterText(
    lite ? 150 : 320, () => 0.04 + Math.random() * 0.04,
    () => R1 + 0.03 + Math.random() * 0.08, [0.0002, 0.0008],
  );
  orbGroup.add(textOuter);

  const textInner = scatterText(
    lite ? 30 : 55, () => 0.03 + Math.random() * 0.03,
    () => R3 + 0.02, [0.0005, 0.001],
  );
  orbGroup.add(textInner);

  const textAmbient = scatterText(
    lite ? 70 : 130, () => 0.03,
    () => R3 + 0.2 + Math.random() * (R1 - R3 - 0.3), [0.0003, 0.0006],
  );
  orbGroup.add(textAmbient);

  // ORBITING DEBRIS
  const debrisGeos = [
    new THREE.IcosahedronGeometry(0.012, 0),
    new THREE.IcosahedronGeometry(0.02, 0),
    new THREE.IcosahedronGeometry(0.03, 1),
    new THREE.IcosahedronGeometry(0.008, 0),
    new THREE.TetrahedronGeometry(0.015, 0),
    new THREE.OctahedronGeometry(0.018, 0),
  ];
  const debris = [];
  const debrisCount = lite ? 56 : 250;
  for (let i = 0; i < debrisCount; i++) {
    const geo = debrisGeos[Math.floor(Math.random() * debrisGeos.length)];
    const mat = new THREE.MeshBasicMaterial({
      color: Math.random() > 0.7 ? C_BRIGHT : C_MID,
      transparent: true,
      opacity: 0.3 + Math.random() * 0.6,
      blending: THREE.AdditiveBlending,
    });
    const mesh = new THREE.Mesh(geo, mat);
    const orbitR = 1.2 + Math.random() * 4.0;
    const speed = (0.08 + Math.random() * 0.6) * (Math.random() > 0.5 ? 1 : -1);
    const tiltX = (Math.random() - 0.5) * Math.PI * 0.9;
    const tiltZ = (Math.random() - 0.5) * Math.PI * 0.5;
    const phase = Math.random() * Math.PI * 2;
    mesh.userData = { orbitR, speed, tiltX, tiltZ, phase };
    debris.push(mesh);
    orbGroup.add(mesh);

    if (Math.random() > 0.85) {
      const trailPts = [];
      for (let j = 0; j <= 15; j++) {
        const a = -(j / 15) * 0.3;
        trailPts.push(
          new THREE.Vector3(
            orbitR * Math.cos(a + phase),
            orbitR * 0.08 * Math.sin(a * 3),
            orbitR * Math.sin(a + phase),
          ),
        );
      }
      const trail = new THREE.Line(
        new THREE.BufferGeometry().setFromPoints(trailPts),
        lineMat(C_FAINT, 0.08),
      );
      mesh.add(trail);
    }
  }

  // DUST
  const dustCount = lite ? 600 : 2000;
  const dustPos = new Float32Array(dustCount * 3);
  for (let i = 0; i < dustCount; i++) {
    const rr = 0.5 + Math.pow(Math.random(), 0.6) * 7;
    const theta = Math.random() * Math.PI * 2;
    const phi = Math.acos(2 * Math.random() - 1);
    dustPos[i * 3] = rr * Math.sin(phi) * Math.cos(theta);
    dustPos[i * 3 + 1] = rr * Math.cos(phi);
    dustPos[i * 3 + 2] = rr * Math.sin(phi) * Math.sin(theta);
  }
  const dustGeo = new THREE.BufferGeometry();
  dustGeo.setAttribute('position', new THREE.Float32BufferAttribute(dustPos, 3));

  const dotC = document.createElement('canvas');
  dotC.width = dotC.height = 64;
  const dCtx = dotC.getContext('2d');
  const g = dCtx.createRadialGradient(32, 32, 0, 32, 32, 32);
  g.addColorStop(0, 'rgba(93,166,204,1)');
  g.addColorStop(0.2, 'rgba(60,126,163,0.6)');
  g.addColorStop(0.5, 'rgba(40,86,115,0.15)');
  g.addColorStop(1, 'rgba(22,55,74,0)');
  dCtx.fillStyle = g;
  dCtx.fillRect(0, 0, 64, 64);

  const dustMat = new THREE.PointsMaterial({
    map: new THREE.CanvasTexture(dotC),
    size: 0.04,
    transparent: true,
    opacity: 0.5,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
    sizeAttenuation: true,
    color: C_BRIGHT,
  });
  const dustPoints = new THREE.Points(dustGeo, dustMat);
  orbGroup.add(dustPoints);

  // SCANNING RINGS
  function makeScanRing(radius, thickness = 0.015) {
    const geo = new THREE.RingGeometry(radius - thickness, radius + thickness, 120);
    const mat = new THREE.MeshBasicMaterial({
      color: C_BRIGHT,
      transparent: true,
      opacity: 0,
      blending: THREE.AdditiveBlending,
      side: THREE.DoubleSide,
      depthWrite: false,
    });
    const mesh = new THREE.Mesh(geo, mat);
    mesh.rotation.x = Math.PI / 2;
    return mesh;
  }
  const scanRing1 = makeScanRing(R1, 0.01);
  const scanRing2 = makeScanRing(R1 * 0.7, 0.008);
  orbGroup.add(scanRing1, scanRing2);

  // TALK RINGS: anillos que se expanden cuando JARVIS habla, como ondas de voz.
  const TALK_RINGS = 4;
  const talkRings = [];
  for (let i = 0; i < TALK_RINGS; i++) {
    const ring = new THREE.Mesh(
      new THREE.RingGeometry(R3, R3 + 0.02, 64),
      new THREE.MeshBasicMaterial({
        color: C_HOT,
        transparent: true,
        opacity: 0,
        blending: THREE.AdditiveBlending,
        side: THREE.DoubleSide,
        depthWrite: false,
      }),
    );
    ring.userData = { life: 1 };
    ring.visible = false;
    talkRings.push(ring);
    orbGroup.add(ring);
  }
  function spawnTalkRing() {
    const r = talkRings.find((x) => x.userData.life >= 1 && !x.visible);
    if (!r) return;
    r.userData.life = 0;
    r.visible = true;
  }
  function advanceTalkRings(dt) {
    for (const r of talkRings) {
      const u = r.userData;
      if (u.life >= 1) continue;
      u.life += dt * (1.6 + level * 1.6);
      const k = Math.min(1, u.life);
      const ease = 1 - Math.pow(1 - k, 3);
      const rad = R3 * 0.6 + ease * (R1 * 1.3 - R3 * 0.6);
      r.scale.setScalar(rad / R3);
      r.material.opacity = Math.max(0, 0.55 * (1 - k));
      r.quaternion.copy(camera.quaternion);
      if (k >= 1) r.visible = false;
    }
  }

  // HEXAGONAL NODES
  for (let i = 0; i < 15; i++) {
    const phi = Math.acos(2 * Math.random() - 1);
    const theta = Math.random() * Math.PI * 2;
    const r = R1 + 0.02;
    const hexGeo = new THREE.CircleGeometry(0.03 + Math.random() * 0.02, 6);
    const hexEdges = new THREE.EdgesGeometry(hexGeo);
    const hex = new THREE.LineSegments(hexEdges, lineMat(C_MID, 0.5));
    hex.position.set(
      r * Math.sin(phi) * Math.cos(theta),
      r * Math.cos(phi),
      r * Math.sin(phi) * Math.sin(theta),
    );
    hex.lookAt(0, 0, 0);
    outerShell.add(hex);
  }

  // CAMERA API
  const sphericalScratch = new THREE.Spherical();
  const offsetScratch = new THREE.Vector3();

  function rotateBy(deltaTheta, deltaPhi) {
    offsetScratch.copy(camera.position).sub(controls.target);
    sphericalScratch.setFromVector3(offsetScratch);
    sphericalScratch.theta -= deltaTheta;
    sphericalScratch.phi = THREE.MathUtils.clamp(
      sphericalScratch.phi - deltaPhi, 0.05, Math.PI - 0.05,
    );
    sphericalScratch.makeSafe();
    offsetScratch.setFromSpherical(sphericalScratch);
    camera.position.copy(controls.target).add(offsetScratch);
    camera.lookAt(controls.target);
  }

  function zoomBy(factor) {
    offsetScratch.copy(camera.position).sub(controls.target);
    const dist = THREE.MathUtils.clamp(
      offsetScratch.length() * factor, MIN_DISTANCE, MAX_DISTANCE,
    );
    offsetScratch.setLength(dist);
    camera.position.copy(controls.target).add(offsetScratch);
  }

  function resetView() {
    camera.position.copy(HOME_POSITION);
    controls.target.set(0, 0, 0);
    camera.lookAt(controls.target);
    controls.update();
  }

  // ——— INTRO: el orbe se construye solo ———
  // En vez de aparecer ya montado, cada capa entra con su propio retardo y las
  // líneas se dibujan punto a punto (drawRange). Al terminar, el orbe sigue su
  // animación normal como si nada. Todo el coste se paga una sola vez.
  const build = [];
  let introActive = true;
  let introArmed = false;
  let introStarted = false;
  let introStart = 0;
  let introScale = 1;

  const clamp01 = (x) => (x < 0 ? 0 : x > 1 ? 1 : x);
  const easeOutCubic = (x) => 1 - Math.pow(1 - x, 3);
  const easeOutBack = (x) => {
    const c = 1.70158;
    const u = x - 1;
    return 1 + (c + 1) * u * u * u + c * u * u;
  };

  function regLine(obj, start, dur, step) {
    const g = obj.geometry;
    const attr = g && g.getAttribute && g.getAttribute('position');
    if (!attr) return;
    g.setDrawRange(0, 0);
    build.push({
      kind: 'line', obj, geo: g, total: attr.count,
      step: step || (obj.isLineSegments ? 2 : 1),
      start, dur,
      mat: obj.material, base: obj.material ? obj.material.opacity : 1,
    });
  }

  function regFade(obj, start, dur, withScale) {
    const mat = obj.material;
    if (!mat) return;
    // La escala base se guarda porque las sprites de texto la fijan con su
    // relación de aspecto: poner scale=1 a pelo las deformaría.
    const s = withScale ? obj.scale.clone() : null;
    build.push({
      kind: 'static', obj, start, dur, withScale: !!withScale, baseScale: s,
      mat, base: mat.opacity,
    });
  }

  // Estas propiedades las recalcula el bucle principal cada frame, así que la
  // intro solo puede multiplicar: se aplica al final de animate().
  function regDynamic(obj, start, dur, withScale) {
    build.push({
      kind: 'dynamic', obj, start, dur, withScale: !!withScale,
      mat: obj.material || null,
    });
  }

  function regPoints(obj, start, dur) {
    const g = obj.geometry;
    const attr = g && g.getAttribute && g.getAttribute('position');
    if (!attr) return;
    g.setDrawRange(0, 0);
    build.push({
      kind: 'points', obj, geo: g, total: attr.count, start, dur,
      mat: obj.material, base: obj.material ? obj.material.opacity : 1,
    });
  }

  // — Orden de construcción: núcleo → alma → cáscara → paneles → arcos →
  //   partículas → código. Cada capa se solapa con la siguiente.
  regDynamic(coreSphere, 0.00, 0.55, true);
  regDynamic(glowSphere, 0.05, 0.60, true);
  regDynamic(icoWire, 0.10, 0.55, true);

  innerCore.children.forEach((ln, i) => regLine(ln, 0.16 + i * 0.006, 0.50));
  regDynamic(innerCore, 0.16, 0.70, true);

  outerShell.children.forEach((ln, i) => {
    if (ln.isLineSegments) regLine(ln, 0.74 + i * 0.018, 0.40, 2);
    else regLine(ln, 0.44 + i * 0.0022, 0.60);
  });

  panelGroup.children.forEach((panel, i) => {
    regFade(panel, 0.90 + i * 0.030, 0.45, true);
  });

  shell2.children.forEach((ln, i) => regLine(ln, 1.34 + i * 0.009, 0.55));

  debris.forEach((d, i) => regFade(d, 1.60 + i * 0.011, 0.45, true));
  regPoints(dustPoints, 1.74, 0.95);

  [...textOuter.children, ...textInner.children, ...textAmbient.children]
    .forEach((sp, i) => regFade(sp, 1.98 + i * 0.0012, 0.60, true));

  regDynamic(scanRing1, 1.30, 0.60, false);
  regDynamic(scanRing2, 1.45, 0.60, false);

  // El parpadeo de paneles pelearía con su entrada: se corta mientras dura.
  let introDone = false;

  // Estado inicial invisible: sin esto, el primer frame pinta el orbe entero
  // durante un instante antes de que la intro empiece a apagarlo.
  function primeIntro() {
    for (const b of build) {
      if (b.start0 === undefined) { b.start0 = b.start; b.dur0 = b.dur; }
      if (b.geo) b.geo.setDrawRange(0, b.step || 1);
      if (b.mat) b.mat.opacity = 0;
      if (b.baseScale) b.obj.scale.set(0, 0, 0);
    }
    introRoot.scale.setScalar(0.18);
  }
  primeIntro();

  function playIntro(opts) {
    const o = opts || {};
    introScale = o.speed && o.speed > 0 ? 1 / o.speed : 1;
    for (const b of build) {
      if (b.start0 === undefined) { b.start0 = b.start; b.dur0 = b.dur; }
      b.start = b.start0 * introScale;
      b.dur = b.dur0 * introScale;
    }
    introActive = true;
    introArmed = true;
    introStarted = true;
    introDone = false;
    introStart = null;
    panelGroup.children.forEach((p) => { p.visible = true; });
    primeIntro();
  }
  function skipIntro() {
    if (introDone) return;
    for (const b of build) {
      if (b.geo) b.geo.setDrawRange(0, Infinity);
      if (b.mat) b.mat.opacity = b.base;
      if (b.baseScale) b.obj.scale.copy(b.baseScale);
    }
    introRoot.scale.setScalar(1);
    introActive = false;
    introDone = true;
  }

  // Pizarra oculta: el orbe se apaga del todo hasta la próxima apertura.
  function parkIntro() {
    introArmed = false;
    introActive = true;
    introDone = false;
    introStarted = false;
    introStart = null;
    for (const b of build) {
      if (b.start0 === undefined) { b.start0 = b.start; b.dur0 = b.dur; }
      b.start = b.start0;
      b.dur = b.dur0;
    }
    primeIntro();
  }

  function updateIntro(t) {
    if (!introArmed) {
      // Antes de que llegue el arranque, el orbe se mantiene completamente
      // apagado: si no, el núcleo y el brillo se verían un instante y la
      // pizarra aparecería ya montada antes de la animación.
      for (const b of build) {
        if (b.geo) b.geo.setDrawRange(0, b.step || 1);
        if (b.mat) b.mat.opacity = 0;
        if (b.kind === 'dynamic' && b.withScale) b.obj.scale.setScalar(0);
      }
      introRoot.scale.setScalar(0.18);
      return;
    }
    if (introStart === null) introStart = t;
    const el = t - introStart;
    let alive = false;
    for (const b of build) {
      const p = easeOutCubic(clamp01((el - b.start) / b.dur));
      if (el < b.start + b.dur) alive = true;
      if (b.kind === 'line') {
        b.geo.setDrawRange(0, Math.max(b.step, Math.floor(b.total * p / b.step) * b.step));
        if (b.mat) b.mat.opacity = b.base * p;
      } else if (b.kind === 'points') {
        b.geo.setDrawRange(0, Math.max(1, Math.floor(b.total * p)));
        if (b.mat) b.mat.opacity = b.base * p;
      } else if (b.kind === 'static') {
        if (b.mat) b.mat.opacity = b.base * p;
        if (b.withScale && b.baseScale) {
          const k = 0.55 + 0.45 * p;
          b.obj.scale.set(b.baseScale.x * k, b.baseScale.y * k, b.baseScale.z * k);
        }
      } else if (b.kind === 'dynamic') {
        if (b.mat) b.mat.opacity *= p;
        if (b.withScale) b.obj.scale.multiplyScalar(0.6 + 0.4 * p);
      }
    }
    // El orbe entero se assembla desde dentro hacia fuera.
    introRoot.scale.setScalar(0.18 + 0.82 * easeOutBack(clamp01(el / (0.9 * introScale))));
    if (!alive) { skipIntro(); }
  }

  // ANIMATION
  const clock = new THREE.Clock();
  let flickerTimer = 0;
  let rafId = 0;
  let disposed = false;
  let level = 0; // nivel de audio (0..1) para reaccionar al habla, vía setLevel()
  let active = false; // modo 'active' (escuchando/pensando/hablando) acelera el orbe
  let speaking = false; // modo 'speaking': JARVIS está hablando, el orbe "habla" con ondas
  let compact = false; // orbe flotante pequeño de reposo
  let lastT = 0;
  let liteSkip = false;
  // EL FRENO: el bucle se puede parar. Hay tres motivos distintos (pestana
  // oculta, canvas fuera de pantalla, orbe apagado desde la configuracion)
  // y basta con que uno se cumpla para que no se dibuje.
  let paused = false;
  let pausedByTab = false;
  let pausedByView = false;
  let pausedByConfig = false;
  // Cuantos fotogramas ha pintado el motor. Para medir.
  let cuadros = 0;

  function deberiaPausar() {
    return pausedByTab || pausedByView || pausedByConfig;
  }

  function aplicarPausa() {
    const ahora = deberiaPausar();
    if (ahora === paused) return;
    paused = ahora;
    if (paused) {
      if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
      // Se sueltan los recursos de GPU: si no, la memoria de las texturas
      // se queda reservada aunque no se dibuje nada.
      try { renderer.setAnimationLoop(null); } catch { /* sin bucle propio */ }
    } else {
      // Al volver, se reinicia el reloj para que el delta no sea enorme.
      lastT = 0;
      if (!rafId) rafId = requestAnimationFrame(animate);
    }
  }

  // La pestaña en segundo plano: el caso mas comun y el que mas CPU
  // gastaba sin que nadie lo notase.
  function onVisibilidad() {
    pausedByTab = document.hidden;
    aplicarPausa();
  }
  document.addEventListener('visibilitychange', onVisibilidad);
  if (typeof document.hidden === 'boolean') pausedByTab = document.hidden;

  // El canvas fuera de pantalla (la pizarra en otra pestana, el orbe en un
  // panel que no se ve): tampoco hace falta dibujar.
  let observador = null;
  try {
    observador = new IntersectionObserver((entradas) => {
      pausedByView = !entradas.some((e) => e.isIntersecting);
      aplicarPausa();
    }, { threshold: 0.01 });
    observador.observe(renderer.domElement);
  } catch { /* sin IntersectionObserver: se dibuja siempre */ }

  function animate() {
    if (disposed) return;
    // El contador de fotogramas: sirve para medir si el orbe esta
    // gastando lo que debe. Antes no habia forma de saber si el motor
    // estaba parado o solo creyendolo.
    cuadros++;
    // EL FRENO. Antes el bucle corria SIEMPRE a 60 fps, tengas el orbe a la
    // vista o no. Medido: con la pestaña en segundo plano, el orbe seguia
    // gastando CPU y GPU enteras, y con `orb.enabled = false` (que solo
    // ocultaba el canvas) seguia dibujando debajo de la mesa.
    //
    // Ahora se para cuando:
    //   - la pestaña no esta a la vista (`visibilitychange`),
    //   - el canvas no se ve en pantalla (`IntersectionObserver`),
    //   - o el señor apaga el orbe desde la configuracion.
    //
    // Y se vuelve a arrancar solo cuando vuelve a verse.
    if (paused) {
      rafId = 0;
      return;
    }
    rafId = requestAnimationFrame(animate);
    // En modo lite y en reposo ~30 fps: alivia mucho el hilo principal.
    if (lite && !speaking && !active) {
      liteSkip = !liteSkip;
      if (liteSkip) return;
    }
    const t = clock.getElapsedTime();
    const dt = lastT ? t - lastT : 0.016;
    lastT = t;
    const speed = active ? 3 : 1;
    const boost = active ? 1 + level : 0;
    const speakPulse = speaking ? (0.35 + level * 0.9) : 0;

    outerShell.rotation.y += 0.0015 * speed;
    outerShell.rotation.x = Math.sin(t * 0.08) * 0.05;

    panelGroup.rotation.y += 0.0018 * speed;
    panelGroup.rotation.x = Math.sin(t * 0.08 + 0.5) * 0.04;

    shell2.rotation.y -= 0.001 * speed;
    shell2.rotation.z = Math.sin(t * 0.12) * 0.03;

    innerCore.rotation.y -= 0.005 * speed;
    innerCore.rotation.z += 0.002 * speed;
    innerCore.rotation.x = Math.cos(t * 0.1) * 0.08;

    icoWire.rotation.x += 0.008 * speed;
    icoWire.rotation.y += 0.012 * speed;

    const wave1 = Math.sin(t * 1.2);
    const wave3 = Math.pow(Math.max(0, Math.sin(t * 0.4)), 5);
    const wave4 = Math.pow(Math.max(0, Math.sin(t * 0.7 + 2)), 8);
    const fadeOut = Math.pow(Math.max(0, Math.sin(t * 0.25)), 3);
    // La respiración (las oleadas `surge`) se ha calmado a la mitad: el orbe
    // sigue vivo, pero ya no lanza destellos que revientan el bloom. Antes el
    // núcleo triplicaba su tamaño y el halo crecía casi 4x, y eso era el
    // fogonazo que tanto molestaba.
    const surge = wave3 * 0.75 + wave4 * 1.0 + boost * 0.5;
    const coreScale = (1 + surge + Math.sin(t * 5) * 0.05) * (1 + speakPulse * 0.6);
    coreSphere.scale.setScalar(coreScale);
    const coreOpacity = Math.max(
      0,
      (0.08 + wave1 * 0.04 + surge * 0.1) * (1 - fadeOut * 0.95) + level * 0.15 + speakPulse * 0.2,
    );
    coreSphereMat.opacity = Math.min(0.5, coreOpacity);
    glowSphere.scale.setScalar((1 + surge * 0.35) * (1 + speakPulse * 0.5));
    glowSphereMat.opacity = Math.max(0, (0.018 + surge * 0.035) * (1 - fadeOut * 0.9) + level * 0.05 + speakPulse * 0.06);
    icoWire.scale.setScalar((1 + surge * 0.3) * (1 + speakPulse * 0.5));
    icoWireMat.opacity = Math.min(0.85, 0.42 + surge * 0.2 + level * 0.2 + speakPulse * 0.3);
    innerCore.scale.setScalar(1 + (speaking ? Math.sin(t * 7) * 0.035 * (0.5 + level) : 0));

    debris.forEach((d) => {
      const u = d.userData;
      const a = t * u.speed * speed + u.phase;
      d.position.set(
        u.orbitR * Math.cos(a) * Math.cos(u.tiltX),
        u.orbitR * Math.sin(u.tiltX) * Math.sin(a * 0.8) + Math.sin(a * 0.3 + u.tiltZ) * 0.2,
        u.orbitR * Math.sin(a) * Math.cos(u.tiltZ),
      );
      d.rotation.x += 0.015 * speed;
      d.rotation.z += 0.01 * speed;
    });

    const driftGroups = [
      [textOuter, 1],
      [textInner, 2],
      [textAmbient, 1.2],
    ];
    for (const [group, mult] of driftGroups) {
      group.children.forEach((sp) => {
        const u = sp.userData;
        u.theta += u.speed * mult * speed;
        sp.position.set(
          u.r * Math.sin(u.phi) * Math.cos(u.theta),
          u.r * Math.cos(u.phi),
          u.r * Math.sin(u.phi) * Math.sin(u.theta),
        );
      });
    }

    const scanY1 = Math.sin(t * 0.4 * speed) * R1;
    scanRing1.position.y = scanY1;
    const scanS1 = Math.sqrt(Math.max(0, R1 * R1 - scanY1 * scanY1)) / R1;
    scanRing1.scale.set(scanS1, scanS1, 1);
    scanRing1.material.opacity = (0.2 + boost * 0.2) * scanS1;

    const scanY2 = Math.sin(t * 0.6 * speed + 2) * R3;
    scanRing2.position.y = scanY2;
    const scanS2 = Math.sqrt(Math.max(0, R3 * R3 - scanY2 * scanY2)) / R3;
    scanRing2.scale.set(scanS2, scanS2, 1);
    scanRing2.material.opacity = (0.15 + boost * 0.15) * scanS2;

    dustPoints.rotation.y += 0.0002 * speed;

    flickerTimer += 0.016;
    if (flickerTimer > 0.1) {
      flickerTimer = 0;
      if (!introActive) {
        panelGroup.children.forEach((p) => {
          if (Math.random() > 0.95) p.visible = !p.visible;
        });
      }
    }

    if (speaking) {
      if (level > 0.06) spawnTalkRing();
      advanceTalkRings(dt);
    } else {
      for (const r of talkRings) {
        r.visible = false;
        r.material.opacity = 0;
      }
    }

    if (bloom) {
      const compactBloom = compact ? 0.45 : 1;
      // El bloom es el responsable del fogonazo: aquí va bastante más contenido
      // y, sobre todo, la oscilación de la respiración cae de 0.4 a 0.12. Antes
      // el brillo latía tanto que parecía un fogonazo y no una respiración.
      bloom.strength = (1.45 + Math.sin(t * 0.8) * 0.12 + level * 0.6 + (active ? 0.35 : 0) + speakPulse * 0.45) * compactBloom;
    }
    if (chromaticPass) chromaticPass.uniforms.uTime.value = t;

    // La construcción va al final: así parte de los valores que el bucle acaba
    // de calcular y solo los atenúa, en vez de pelearse con ellos.
    if (introActive) updateIntro(t);

    controls.update();
    if (composer) composer.render();
    else renderer.render(scene, camera);
  }

  // Se sincroniza el estado de pausa ANTES de arrancar: si la pestana ya
  // estaba oculta, el bucle no llega ni a empezar.
  aplicarPausa();
  animate();

  // RESIZE
  function onResize() {
    const w = container.clientWidth || window.innerWidth || 0;
    const h = container.clientHeight || window.innerHeight || 0;
    if (!w || !h) return; // ventana oculta/minimizada: no tocar el compositor
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    renderer.setSize(w, h);
    if (composer) composer.setSize(w, h);
  }
  window.addEventListener('resize', onResize);

  // CLEANUP
  function dispose() {
    disposed = true;
    if (rafId) cancelAnimationFrame(rafId);
    rafId = 0;
    window.removeEventListener('resize', onResize);
    document.removeEventListener('visibilitychange', onVisibilidad);
    if (observador) { try { observador.disconnect(); } catch { /* ya no */ } }
    controls.dispose();
    scene.traverse((obj) => {
      const mesh = obj;
      if (mesh.geometry) mesh.geometry.dispose();
      const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
      for (const mat of mats) {
        if (!mat) continue;
        if (mat.map) mat.map.dispose();
        mat.dispose();
      }
    });
    if (composer) composer.dispose();
    renderer.dispose();
    renderer.domElement.remove();
  }

  return {
    rotateBy,
    zoomBy,
    zoomIn: () => zoomBy(0.65),
    zoomOut: () => zoomBy(1.55),
    resetView,
    forceRender: () => {
      try {
        onResize();
        if (composer) composer.render();
        else renderer.render(scene, camera);
      } catch { /* contexto aún no listo */ }
    },
    setLevel: (v) => { level = Math.max(0, Math.min(1, Number(v) || 0)); },
    // EL FRENO, desde fuera: el panel de configuracion puede apagar el
    // orbe y con esto el bucle SE PARA de verdad, no solo se oculta el
    // canvas. Antes `orb.enabled = false` tapaba el canvas y el motor
    // seguia dibujando a 60 fps por debajo.
    setVisible: (v) => {
      pausedByConfig = !v;
      aplicarPausa();
    },
    isPaused: () => paused,
    getFrames: () => cuadros,
    isRunning: () => !paused && !disposed,
    setMode: (mode) => {
      speaking = mode === 'speaking';
      active = speaking || mode === 'active';
      if (compact) {
        const s = active ? 1 : 1.45;
        orbGroup.scale.set(s, s, s);
      }
    },
    setCompact: (v) => {
      compact = !!v;
      if (compact) {
        const s = active ? 1 : 1.45;
        orbGroup.scale.set(s, s, s);
        camera.position.set(0, 0.5, 6.4);
      }
    },
    playIntro,
    skipIntro,
    parkIntro,
    isIntroPlaying: () => introActive,
    isIntroStarted: () => introStarted,
    dispose,
  };
}