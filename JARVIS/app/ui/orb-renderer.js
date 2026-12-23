/* Orbe de orb.html: la misma escena que la pizarra y el HUD. */
import { createOrbScene } from './ultron-orb.js';

const orb = createOrbScene(document.getElementById('orbContainer'), { transparent: true, lite: true });
orb.setCompact(true);
orb.skipIntro();
