/* Januzz Liquid Glass — real refraction for the UI, plus the sliding glass "lens" on tab bars.
 *
 * Refraction technique (SVG displacement map + backdrop-filter, physics-based bezel profile) adapted from
 * "Liquid Glass" by Archis Vaze — https://github.com/archisvaze/liquid-glass (MIT License).
 *
 * How it stays smooth:
 *  - every glass element gets a filter made for its exact size, cached and shared by same-size elements
 *  - big static panels (top bar, headers, editor, tab bars) are always glass;
 *  - the many cards (streams, moments, clips) are light tinted glass at rest and only turn into real
 *    refracting glass while you hover/focus them — one at a time, so scrolling stays at 60 fps
 *  - only Chromium browsers (Chrome / Edge) can refract; others get a plain frosted blur
 */
(function () {
  'use strict';
  const reduceMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const brands = (navigator.userAgentData && navigator.userAgentData.brands) || [];
  const chromium = brands.some((b) => /Chromium|Google Chrome|Microsoft Edge/.test(b.brand)) || /Chrome\//.test(navigator.userAgent);
  document.documentElement.classList.toggle('lg-refract', chromium);

  // ---------------------------------------------------------------- filter factory
  const NS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('width', '0'); svg.setAttribute('height', '0'); svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('color-interpolation-filters', 'sRGB');
  svg.style.cssText = 'position:absolute;width:0;height:0;overflow:hidden;pointer-events:none';
  const defs = document.createElementNS(NS, 'defs');
  svg.appendChild(defs);
  (document.body ? Promise.resolve() : new Promise((r) => addEventListener('DOMContentLoaded', r))).then(() => document.body.prepend(svg));

  const PRESETS = {
    // Like iOS: clear in the middle, the bending happens in a curved rim (bezel), a faint colour fringe
    // (chroma) where the light bends most, and a vibrancy boost (vib) of what's behind.
    // Subtle on purpose — strong values double the edges and fight the text.
    //        thickness  bezel px   IOR        blur        rim light   rim sat   bend     fringe       vibrancy
    panel: { thick: 12, bezel: 12, ior: 1.4,  blur: 3.0,  spec: 0.12, sat: 1.4, scale: 0.4, chroma: 0,    vib: 1.25 },
    bar:   { thick: 10, bezel: 10, ior: 1.45, blur: 1.4,  spec: 0.35, sat: 3,   scale: 0.55, chroma: 0.12, vib: 1.35 },
    lens:  { thick: 16, bezel: 9,  ior: 1.55, blur: 0.25, spec: 0.6,  sat: 5,   scale: 0.8, chroma: 0.2,  vib: 1.45 },
    card:  { thick: 16, bezel: 13, ior: 1.5,  blur: 0.9,  spec: 0.45, sat: 4,   scale: 0.6, chroma: 0.14, vib: 1.35 },
  };
  const squircle = (x) => Math.pow(1 - Math.pow(1 - x, 4), 0.25);
  const profiles = new Map();

  function profile(p) {
    const key = `${p.thick}|${p.bezel}|${p.ior}`;
    if (profiles.has(key)) return profiles.get(key);
    const S = 128, eta = 1 / p.ior, out = new Float64Array(S);
    for (let i = 0; i < S; i++) {
      const x = i / S, y = squircle(x), dx = 0.0001;
      const deriv = (squircle(x + dx) - y) / dx, mag = Math.sqrt(deriv * deriv + 1);
      const nx = -deriv / mag, ny = -1 / mag;
      const k = 1 - eta * eta * (1 - ny * ny);
      if (k < 0) { out[i] = 0; continue; }
      const sq = Math.sqrt(k), rx = -(eta * ny + sq) * nx, ry = eta - (eta * ny + sq) * ny;
      out[i] = rx * ((y * p.bezel + p.thick) / ry);
    }
    let max = 0;
    for (let i = 0; i < S; i++) max = Math.max(max, Math.abs(out[i]));
    const res = { prof: out, max: max || 1 };
    profiles.set(key, res);
    return res;
  }

  // One pass builds both the displacement map (R/G = x/y shift) and the specular rim light.
  function maps(w, h, r, bezel, pr) {
    const dc = document.createElement('canvas'), sc = document.createElement('canvas');
    dc.width = sc.width = w; dc.height = sc.height = h;
    const dctx = dc.getContext('2d'), sctx = sc.getContext('2d');
    const di = dctx.createImageData(w, h), si = sctx.createImageData(w, h);
    const d = di.data, s = si.data;
    for (let i = 0; i < d.length; i += 4) { d[i] = 128; d[i + 1] = 128; d[i + 3] = 255; }
    const rSq = r * r, r1 = r + 1, r1Sq = r1 * r1, rBSq = Math.max(r - bezel, 0) ** 2;
    const wB = w - r * 2, hB = h - r * 2, S = pr.prof.length, sb = bezel * 2.5;
    const lx = Math.cos(Math.PI / 3), ly = Math.sin(Math.PI / 3);
    for (let y1 = 0; y1 < h; y1++) {
      const y = y1 < r ? y1 - r : y1 >= h - r ? y1 - r - hB : 0;
      for (let x1 = 0; x1 < w; x1++) {
        const x = x1 < r ? x1 - r : x1 >= w - r ? x1 - r - wB : 0;
        const dSq = x * x + y * y;
        if (dSq > r1Sq || dSq < rBSq || dSq === 0) continue;
        const dist = Math.sqrt(dSq), from = r - dist;
        const op = dSq < rSq ? 1 : 1 - (dist - r) / (r1 - r);
        if (op <= 0) continue;
        const cos = x / dist, sin = y / dist, idx = (y1 * w + x1) * 4;
        const disp = pr.prof[Math.min(((from / bezel) * S) | 0, S - 1)] || 0;
        d[idx] = (128 + (-cos * disp / pr.max) * 127 * op + 0.5) | 0;
        d[idx + 1] = (128 + (-sin * disp / pr.max) * 127 * op + 0.5) | 0;
        if (from < sb) {
          const dot = Math.abs(cos * lx - sin * ly);
          const edge = Math.sqrt(Math.max(0, 1 - (1 - from / sb * 2) ** 2));
          const c = dot * edge, col = (255 * c) | 0;
          s[idx] = s[idx + 1] = s[idx + 2] = col;
          s[idx + 3] = (col * c * op) | 0;
        }
      }
    }
    dctx.putImageData(di, 0, 0); sctx.putImageData(si, 0, 0);
    return { disp: dc.toDataURL(), spec: sc.toDataURL(), scale: pr.max };
  }

  const filters = new Map();   // key -> id   (LRU-ish: oldest removed past 80)
  let seq = 0;
  function filterFor(w, h, r, kind) {
    const p = PRESETS[kind] || PRESETS.panel;
    const key = `${kind}:${w}x${h}r${r}`;
    if (filters.has(key)) return filters.get(key);
    const bezel = Math.max(1, Math.min(p.bezel, r - 1, Math.min(w, h) / 2 - 1));
    const pr = profile({ thick: p.thick, bezel, ior: p.ior });
    const m = maps(w, h, r, bezel, pr);
    const id = `lgf${++seq}`;
    const f = document.createElementNS(NS, 'filter');
    f.setAttribute('id', id); f.setAttribute('x', '0%'); f.setAttribute('y', '0%');
    f.setAttribute('width', '100%'); f.setAttribute('height', '100%');
    const s = m.scale * p.scale;
    // Chromatic aberration: bend red a little less and blue a little more than green, then recombine.
    // The map is neutral in the middle, so the fringe only appears in the rim — like real glass.
    const disp = (scale, res) => `<feDisplacementMap in="b" in2="dm" scale="${scale.toFixed(1)}" xChannelSelector="R" yChannelSelector="G" result="${res}"/>`;
    const bend = p.chroma > 0
      ? `${disp(s * (1 - p.chroma), 'dR')}${disp(s, 'dG')}${disp(s * (1 + p.chroma), 'dB')}
        <feColorMatrix in="dR" type="matrix" values="1 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0 0 0 1 0" result="cR"/>
        <feColorMatrix in="dG" type="matrix" values="0 0 0 0 0  0 1 0 0 0  0 0 0 0 0  0 0 0 1 0" result="cG"/>
        <feColorMatrix in="dB" type="matrix" values="0 0 0 0 0  0 0 0 0 0  0 0 1 0 0  0 0 0 1 0" result="cB"/>
        <feBlend in="cR" in2="cG" mode="screen" result="cRG"/><feBlend in="cRG" in2="cB" mode="screen" result="dsp0"/>`
      : disp(s, 'dsp0');
    f.innerHTML = `<feGaussianBlur in="SourceGraphic" stdDeviation="${p.blur}" result="b"/>
      <feImage href="${m.disp}" x="0" y="0" width="${w}" height="${h}" result="dm"/>
      ${bend}
      <feColorMatrix in="dsp0" type="saturate" values="${p.vib}" result="dsp"/>
      <feColorMatrix in="dsp" type="saturate" values="${p.sat}" result="sat"/>
      <feImage href="${m.spec}" x="0" y="0" width="${w}" height="${h}" result="sp"/>
      <feComposite in="sat" in2="sp" operator="in" result="spm"/>
      <feComponentTransfer in="sp" result="spf"><feFuncA type="linear" slope="${p.spec}"/></feComponentTransfer>
      <feBlend in="spm" in2="dsp" mode="normal" result="ws"/>
      <feBlend in="spf" in2="ws" mode="normal"/>`;
    defs.appendChild(f);
    filters.set(key, id);
    if (filters.size > 80) {
      const [oldKey, oldId] = filters.entries().next().value;
      filters.delete(oldKey);
      const node = defs.querySelector('#' + oldId);
      if (node && !document.querySelector(`[data-lgf="${oldId}"]`)) node.remove();
    }
    return id;
  }

  function apply(el, kind) {
    if (!chromium || !el.isConnected) return;
    const w = Math.round(el.offsetWidth), h = Math.round(el.offsetHeight);
    if (w < 8 || h < 8 || w * h > 2600 * 900) return;     // hidden, or absurdly large
    const cs = getComputedStyle(el);
    const r = Math.max(2, Math.min(Math.floor(parseFloat(cs.borderTopLeftRadius) || 0), Math.floor(Math.min(w, h) / 2)));
    const id = filterFor(w, h, r, kind || el.dataset.lgKind || 'panel');
    el.dataset.lgf = id;
    el.style.setProperty('--lg', `url(#${id})`);
  }

  // ---------------------------------------------------------------- auto glass for the app's elements
  const ALWAYS = [   // [selector, kind]
    ['.topbar', 'bar'], ['.channel', 'panel'], ['.phead', 'panel'], ['.modal-card', 'panel'],
    ['.edtabs', 'bar'], ['.toast', 'bar'], ['.toolbar .tabs', 'bar'],
  ];
  const HOVER = [['.scard', 'card'], ['.moment', 'card'], ['.clip', 'card'], ['.settings .card', 'panel'],
                 ['.btn:not(.primary)', 'card'], ['.lay', 'card'], ['.opt', 'card']];
  const SEGMENTS = [   // tab bars that get a sliding glass lens: [container, item, active item]
    ['.topbar nav', 'a', 'a.active'], ['#kindTabs', '.tab', '.tab.active'], ['.edtabs', '.edtab', '.edtab.on'],
    ['#mfilters', '.tab', '.tab.active'],
  ];

  const ro = new ResizeObserver((entries) => {
    for (const e of entries) {
      const el = e.target;
      clearTimeout(el._lgT);
      el._lgT = setTimeout(() => (el.classList.contains('lg-hover') && !el.classList.contains('lg-live')) || apply(el), 90);
    }
  });

  function initAlways(el, kind) {
    if (el._lg) return;
    el._lg = true;
    el.classList.add('lg');
    el.dataset.lgKind = kind;
    apply(el, kind);
    ro.observe(el);
  }

  function initHover(el, kind) {
    if (el._lg) return;
    el._lg = true;
    el.classList.add('lg', 'lg-hover');
    el.dataset.lgKind = kind;
    const on = () => { apply(el, kind); el.classList.add('lg-live'); };
    const off = () => el.classList.remove('lg-live');
    el.addEventListener('pointerenter', on);
    el.addEventListener('pointerleave', off);
    el.addEventListener('focusin', on);
    el.addEventListener('focusout', off);
  }

  function initSegment(box, itemSel, activeSel) {
    if (box._seg) return;
    box._seg = true;
    box.classList.add('seg');
    const lens = document.createElement('span');
    lens.className = 'lens lg';
    lens.dataset.lgKind = 'lens';
    lens.setAttribute('aria-hidden', 'true');
    box.prepend(lens);
    let first = true;
    const move = () => {
      const a = box.querySelector(activeSel);
      if (!a || !a.offsetWidth) { lens.style.opacity = '0'; return; }
      const x = a.offsetLeft, y = a.offsetTop, w = a.offsetWidth, h = a.offsetHeight;
      if (first) lens.style.transition = 'none';
      lens.style.opacity = '1';
      lens.style.width = w + 'px';
      lens.style.height = h + 'px';
      lens.style.transform = `translate(${x}px, ${y}px)`;
      if (first) { lens.offsetWidth; lens.style.transition = ''; first = false; }
      clearTimeout(lens._t);
      lens._t = setTimeout(() => apply(lens, 'lens'), reduceMotion ? 0 : 460);   // refraction map for the new size
      // a squash-and-stretch "liquid" wobble while it travels
      if (!reduceMotion && lens._lastX != null && Math.abs(lens._lastX - x) > 4) {
        lens.classList.remove('wobble'); lens.offsetWidth; lens.classList.add('wobble');
      }
      lens._lastX = x;
    };
    new MutationObserver((muts) => {
      if (lens.parentNode !== box) box.prepend(lens);   // the app redrew the bar (innerHTML): put the lens back
      if (muts.some((m) => m.target !== lens)) requestAnimationFrame(move);
    })
      .observe(box, { attributes: true, attributeFilter: ['class'], subtree: true, childList: true });
    new ResizeObserver(() => requestAnimationFrame(move)).observe(box);
    requestAnimationFrame(move);
  }

  let pending = false;
  function scan() {
    pending = false;
    for (const [sel, kind] of ALWAYS) document.querySelectorAll(sel).forEach((el) => initAlways(el, kind));
    for (const [sel, kind] of HOVER) document.querySelectorAll(sel).forEach((el) => initHover(el, kind));
    for (const [box, item, act] of SEGMENTS) document.querySelectorAll(box).forEach((el) => initSegment(el, item, act));
  }
  const schedule = () => { if (!pending) { pending = true; requestAnimationFrame(scan); } };
  const start = () => {
    scan();
    new MutationObserver(schedule).observe(document.body, { childList: true, subtree: true });
  };
  if (document.readyState === 'loading') addEventListener('DOMContentLoaded', start); else start();

  // ---------------------------------------------------------------- the face logo: tilt + glow on hover
  function initLogo() {
    const wrap = document.querySelector('.brand .logo-wrap');
    if (!wrap || wrap._tilt) return;
    wrap._tilt = true;
    const img = wrap.querySelector('img');
    if (img) {
      const fail = () => wrap.classList.add('no-face');
      img.addEventListener('error', fail);
      if (img.complete && !img.naturalWidth) fail();
    }
    if (reduceMotion) return;
    wrap.addEventListener('pointermove', (e) => {
      const r = wrap.getBoundingClientRect();
      const px = (e.clientX - r.left) / r.width - 0.5, py = (e.clientY - r.top) / r.height - 0.5;
      wrap.style.setProperty('--rx', `${(-py * 26).toFixed(1)}deg`);
      wrap.style.setProperty('--ry', `${(px * 26).toFixed(1)}deg`);
    });
    wrap.addEventListener('pointerleave', () => { wrap.style.setProperty('--rx', '0deg'); wrap.style.setProperty('--ry', '0deg'); });
  }
  if (document.readyState === 'loading') addEventListener('DOMContentLoaded', initLogo); else initLogo();

  // One light for all glass, following the mouse — on an iPhone the highlights follow the tilt of the phone.
  // Each piece's rim brightens on the side facing the light (CSS reads --la, the light angle).
  if (!reduceMotion) {
    let lx = innerWidth * 0.3, ly = -innerHeight * 0.2, queued = false;
    const root = document.documentElement.style;
    const paint = () => {
      queued = false;
      const ang = Math.atan2(ly - innerHeight * 0.5, lx - innerWidth * 0.5) * 180 / Math.PI + 90;
      root.setProperty('--la', `${ang.toFixed(1)}deg`);
    };
    addEventListener('pointermove', (e) => {
      lx = e.clientX; ly = e.clientY;
      if (!queued) { queued = true; requestAnimationFrame(paint); }
    }, { passive: true });
    paint();
  }

  // While scrolling, swap refraction for a cheap blur (re-filtering every frame is what makes glass lag).
  let scrollT = 0;
  addEventListener('scroll', () => {
    const html = document.documentElement;
    if (!html.classList.contains('scrolling')) html.classList.add('scrolling');
    clearTimeout(scrollT);
    scrollT = setTimeout(() => html.classList.remove('scrolling'), 140);
  }, { passive: true, capture: true });

  window.LiquidGlass = { apply, scan, chromium };
})();
