/* Januzz tile water — hovering a tile (stream card, moment, clip, settings box, layout/option tile) sends a
 * water ring across it from the point where the mouse came in, so you always see which tile you're on.
 * Moving across the tile adds smaller rings, like a finger in water.
 *
 * How: one SVG filter per child of the hovered tile (feDisplacementMap driven by a pre-drawn ring map that is
 * positioned at the mouse). Ring maps are drawn once at start; each frame only swaps which ring is shown
 * and lowers the strength, so it is cheap and only ever runs on the one tile under the mouse.
 */
(function () {
  'use strict';
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;

  const TILES = '.scard, .moment, .clip, .settings .card, .lay, .opt';
  const FRAMES = 26, MAP = 192, DURATION = 950, MAX_CHILDREN = 7;
  const NS = 'http://www.w3.org/2000/svg';

  // ---------------------------------------------------------------- ring maps (R/G = push x/y), drawn once
  function ringFrames() {
    const out = [];
    const c = document.createElement('canvas');
    c.width = c.height = MAP;
    const ctx = c.getContext('2d');
    for (let k = 0; k < FRAMES; k++) {
      const img = ctx.createImageData(MAP, MAP), d = img.data;
      const lead = 0.06 + 0.94 * (k / (FRAMES - 1));            // leading ring radius (0..1 of the map)
      const rings = [[lead, 1.0], [lead - 0.2, 0.55], [lead - 0.38, 0.28]];   // a train of 3 fading rings
      for (let y = 0; y < MAP; y++) {
        for (let x = 0; x < MAP; x++) {
          const dx = (x + 0.5) / MAP * 2 - 1, dy = (y + 0.5) / MAP * 2 - 1;
          const r = Math.hypot(dx, dy), i = (y * MAP + x) * 4;
          let amp = 0;
          for (const [rc, a] of rings) {
            if (rc <= 0) continue;
            const w = (r - rc) / 0.11;
            if (Math.abs(w) < 1) amp += Math.sin(w * Math.PI) * (1 - Math.abs(w)) * a;
          }
          amp *= Math.max(0, 1 - r) ** 0.5;                         // calmer towards the far edge
          const ux = r > 0 ? dx / r : 0, uy = r > 0 ? dy / r : 0;
          d[i] = 128 + Math.round(127 * Math.max(-1, Math.min(1, ux * amp)));
          d[i + 1] = 128 + Math.round(127 * Math.max(-1, Math.min(1, uy * amp)));
          d[i + 2] = 0; d[i + 3] = 255;
        }
      }
      ctx.putImageData(img, 0, 0);
      out.push(c.toDataURL());
    }
    return out;
  }

  // ---------------------------------------------------------------- one filter per child slot
  let frames = null, svg = null;
  const slots = [];
  function ensureSvg() {
    if (svg) return;
    frames = ringFrames();
    svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('color-interpolation-filters', 'sRGB');
    svg.style.cssText = 'position:absolute;width:0;height:0;overflow:hidden;pointer-events:none';
    const defs = document.createElementNS(NS, 'defs');
    for (let i = 0; i < MAX_CHILDREN; i++) {
      const f = document.createElementNS(NS, 'filter');
      f.id = `tw${i}`;
      f.setAttribute('x', '-5%'); f.setAttribute('y', '-5%'); f.setAttribute('width', '110%'); f.setAttribute('height', '110%');
      f.innerHTML = `<feFlood flood-color="rgb(128,128,0)" result="flat"/>
        <feImage href="${frames[0]}" x="0" y="0" width="10" height="10" preserveAspectRatio="none" result="ring"/>
        <feComposite in="ring" in2="flat" operator="over" result="map"/>
        <feDisplacementMap in="SourceGraphic" in2="map" scale="0" xChannelSelector="R" yChannelSelector="G"/>`;
      defs.appendChild(f);
      slots.push({ img: f.querySelector('feImage'), disp: f.querySelector('feDisplacementMap') });
    }
    svg.appendChild(defs);
    document.body.appendChild(svg);
  }

  // ---------------------------------------------------------------- the wave on one tile
  let active = null;   // { el, kids, t0, x, y, R, strength, raf }
  function stop() {
    if (!active) return;
    cancelAnimationFrame(active.raf);
    active.kids.forEach((k) => { k.style.filter = ''; k.style.willChange = ''; });
    active = null;
  }

  function wave(el, clientX, clientY, strength) {
    ensureSvg();
    if (active && active.el !== el) stop();
    const box = el.getBoundingClientRect();
    const x = clientX - box.left, y = clientY - box.top;
    const R = Math.max(Math.hypot(x, y), Math.hypot(box.width - x, y), Math.hypot(x, box.height - y),
                       Math.hypot(box.width - x, box.height - y)) * 1.05;
    const kids = active ? active.kids : [...el.children].filter((k) => !k.classList.contains('lens') && k.offsetWidth > 0).slice(0, MAX_CHILDREN);
    kids.forEach((k, i) => {
      const kb = k.getBoundingClientRect();
      const s = slots[i];
      s.img.setAttribute('x', (clientX - kb.left - R).toFixed(1));
      s.img.setAttribute('y', (clientY - kb.top - R).toFixed(1));
      s.img.setAttribute('width', (2 * R).toFixed(1));
      s.img.setAttribute('height', (2 * R).toFixed(1));
      k.style.willChange = 'filter';
      k.style.filter = `url(#tw${i})`;
    });
    if (active) cancelAnimationFrame(active.raf);
    active = { el, kids, t0: performance.now(), strength };
    const tick = (now) => {
      if (!active || active.el !== el) return;
      // the frame's timestamp can be a hair earlier than the hover started → clamp, or frames[-1] is undefined
      const t = Math.max(0, Math.min(1, (now - active.t0) / DURATION));
      const f = Math.min(FRAMES - 1, Math.floor(t * FRAMES));
      const sc = (active.strength * Math.pow(1 - t, 1.6)).toFixed(2);
      active.kids.forEach((_, i) => { slots[i].img.setAttribute('href', frames[f]); slots[i].disp.setAttribute('scale', sc); });
      if (t < 1) active.raf = requestAnimationFrame(tick);
      else { active.kids.forEach((k) => { k.style.filter = ''; k.style.willChange = ''; }); active = null; }
    };
    active.raf = requestAnimationFrame(tick);
  }

  // ---------------------------------------------------------------- hover wiring (works for tiles added later)
  let last = { el: null, x: 0, y: 0, t: 0 };
  document.addEventListener('pointerover', (e) => {
    if (e.pointerType !== 'mouse') return;
    const el = e.target.closest && e.target.closest(TILES);
    if (!el || el === last.el || (e.relatedTarget && el.contains(e.relatedTarget))) return;
    last = { el, x: e.clientX, y: e.clientY, t: performance.now() };
    wave(el, e.clientX, e.clientY, 30);
  }, { passive: true });
  document.addEventListener('pointermove', (e) => {
    if (!last.el || e.pointerType !== 'mouse') return;
    if (!last.el.contains(e.target)) { last.el = null; return; }
    const now = performance.now();
    if (now - last.t > 420 && Math.hypot(e.clientX - last.x, e.clientY - last.y) > 70) {
      last.x = e.clientX; last.y = e.clientY; last.t = now;
      wave(last.el, e.clientX, e.clientY, 16);                 // a smaller ring while moving across the tile
    }
  }, { passive: true });
  document.addEventListener('pointerout', (e) => {
    if (last.el && !last.el.contains(e.relatedTarget)) last.el = null;
  }, { passive: true });
  addEventListener('scroll', stop, { passive: true, capture: true });
})();
