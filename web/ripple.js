/* Januzz water ripples — the room photo behaves like still water that gets disturbed while something loads.
 *
 * A small height-field water simulation runs on the GPU (WebGL2, ~256 px wide, two ping-pong textures):
 * drops push the surface, waves spread and fade, and the photo is drawn through the moving surface with a
 * faint glint. It only runs while Januzz is loading (skeleton placeholders, slow requests, a running job);
 * when loading ends the water calms down and the GPU work stops completely.
 */
(function () {
  'use strict';
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;

  const canvas = document.createElement('canvas');
  canvas.className = 'ripples';
  canvas.setAttribute('aria-hidden', 'true');
  const gl = canvas.getContext('webgl2', { alpha: true, premultipliedAlpha: false, antialias: false, powerPreference: 'low-power' });
  if (!gl) return;
  const floatOK = gl.getExtension('EXT_color_buffer_float') || gl.getExtension('EXT_color_buffer_half_float');
  if (!floatOK) return;

  // ------------------------------------------------------------------ shaders
  const VS = `#version 300 es
  in vec2 p; out vec2 uv;
  void main() { uv = p * 0.5 + 0.5; gl_Position = vec4(p, 0.0, 1.0); }`;
  const DROP = `#version 300 es
  precision highp float; in vec2 uv; out vec4 o;
  uniform sampler2D s; uniform vec2 center; uniform float radius; uniform float strength; uniform float aspect;
  void main() {
    vec4 info = texture(s, uv);
    vec2 d = (center - uv) * vec2(aspect, 1.0);
    float drop = max(0.0, 1.0 - length(d) / radius);
    drop = 0.5 - cos(drop * 3.14159265) * 0.5;
    info.r += drop * strength;
    o = info;
  }`;
  const UPDATE = `#version 300 es
  precision highp float; in vec2 uv; out vec4 o;
  uniform sampler2D s; uniform vec2 delta; uniform float damping;
  void main() {
    vec4 info = texture(s, uv);
    float avg = (texture(s, uv - vec2(delta.x, 0.0)).r + texture(s, uv + vec2(delta.x, 0.0)).r +
                 texture(s, uv - vec2(0.0, delta.y)).r + texture(s, uv + vec2(0.0, delta.y)).r) * 0.25;
    info.g += (avg - info.r) * 2.0;   // velocity pulled toward the neighbours' height
    info.g *= damping;
    info.r += info.g;
    info.r *= 0.9995;
    o = info;
  }`;
  const RENDER = `#version 300 es
  precision highp float; in vec2 uv; out vec4 o;
  uniform sampler2D s; uniform sampler2D bg; uniform vec2 delta; uniform vec2 scale; uniform vec2 offset;
  uniform float fade;
  void main() {
    float h = texture(s, uv).r;
    float hx = texture(s, uv + vec2(delta.x, 0.0)).r - texture(s, uv - vec2(delta.x, 0.0)).r;
    float hy = texture(s, uv + vec2(0.0, delta.y)).r - texture(s, uv - vec2(0.0, delta.y)).r;
    vec3 n = normalize(vec3(-hx / (2.0 * delta.x), -hy / (2.0 * delta.y), 1.0));   // surface slope -> normal
    vec2 suv = vec2(uv.x, 1.0 - uv.y) + vec2(n.x, -n.y) * 0.03;      // look through the bent surface
    vec2 iuv = offset + suv * scale;
    vec3 col = texture(bg, iuv).rgb;
    float spec = pow(max(dot(n, normalize(vec3(-0.45, 0.6, 1.0))), 0.0), 60.0);
    col += vec3(1.0, 0.88, 1.0) * spec * 0.28;
    o = vec4(col, fade);
  }`;

  function prog(fs) {
    const p = gl.createProgram();
    for (const [type, src] of [[gl.VERTEX_SHADER, VS], [gl.FRAGMENT_SHADER, fs]]) {
      const sh = gl.createShader(type);
      gl.shaderSource(sh, src); gl.compileShader(sh);
      if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(sh));
      gl.attachShader(p, sh);
    }
    gl.bindAttribLocation(p, 0, 'p');
    gl.linkProgram(p);
    const u = {};
    const n = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS);
    for (let i = 0; i < n; i++) { const a = gl.getActiveUniform(p, i); u[a.name] = gl.getUniformLocation(p, a.name); }
    return { p, u };
  }
  let P;
  try { P = { drop: prog(DROP), update: prog(UPDATE), render: prog(RENDER) }; } catch (e) { return; }

  const quad = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, quad);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);

  // ------------------------------------------------------------------ simulation buffers
  let simW = 256, simH = 144, tex = [], fbo = [], cur = 0;
  function makeSim() {
    tex.forEach((t) => gl.deleteTexture(t)); fbo.forEach((f) => gl.deleteFramebuffer(f));
    tex = []; fbo = [];
    const aspect = innerWidth / Math.max(1, innerHeight);
    simW = 256; simH = Math.max(64, Math.round(256 / aspect));
    for (let i = 0; i < 2; i++) {
      const t = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, t);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, simW, simH, 0, gl.RGBA, gl.HALF_FLOAT, null);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      const f = gl.createFramebuffer();
      gl.bindFramebuffer(gl.FRAMEBUFFER, f);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, t, 0);
      gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
      tex.push(t); fbo.push(f);
    }
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  }
  function pass(pr, setup) {
    gl.useProgram(pr.p);
    gl.bindFramebuffer(gl.FRAMEBUFFER, fbo[1 - cur]);
    gl.viewport(0, 0, simW, simH);
    gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, tex[cur]);
    gl.uniform1i(pr.u.s, 0);
    setup(pr.u);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    cur = 1 - cur;
  }

  // ------------------------------------------------------------------ the photo, mapped exactly like the CSS background
  const bgTex = gl.createTexture();
  let img = null, imgURL = '', map = { scale: [1, 1], offset: [0, 0] };
  function loadPhoto() {
    const el = document.querySelector('.bgphoto');
    if (!el) return;
    const m = /url\(["']?([^"')]+)["']?\)/.exec(getComputedStyle(el).backgroundImage || '');
    if (!m || m[1] === imgURL) { measure(); return; }
    imgURL = m[1];
    const im = new Image();
    im.onload = () => {
      img = im;
      gl.bindTexture(gl.TEXTURE_2D, bgTex);
      gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, im);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      measure();
    };
    im.src = imgURL;
  }
  function measure() {
    const el = document.querySelector('.bgphoto');
    if (!el || !img) return;
    const r = el.getBoundingClientRect(), cs = getComputedStyle(el);
    const s = Math.max(r.width / img.width, r.height / img.height);
    const dw = img.width * s, dh = img.height * s;
    const pos = (cs.backgroundPosition || '50% 50%').split(' ').map((v) => (v.endsWith('%') ? parseFloat(v) / 100 : 0.5));
    const ox = r.left + (r.width - dw) * pos[0], oy = r.top + (r.height - dh) * (pos[1] ?? 0.5);
    map = { scale: [innerWidth / dw, innerHeight / dh], offset: [-ox / dw, -oy / dh] };
  }

  function resize() {
    const dpr = Math.min(devicePixelRatio || 1, 1.25);   // the photo is blurred by the glass anyway
    canvas.width = Math.round(innerWidth * dpr); canvas.height = Math.round(innerHeight * dpr);
    makeSim(); loadPhoto();
  }

  // ------------------------------------------------------------------ public: drops + loading state
  const queue = [];
  function drop(x, y, strength = 0.03, radius = 0.045) {           // x, y in 0..1 of the screen
    queue.push([x, 1 - y, radius, strength]);
    lastKick = performance.now();
    wake();
  }

  let running = false, raf = 0, fade = 0, busy = false, calmSince = 0, lastAuto = 0, ready = false, lastKick = -1e9;
  function frame(t) {
    raf = 0;
    if (!ready || !img) { if (running) raf = requestAnimationFrame(frame); return; }
    const aspect = simW / simH;
    while (queue.length) {
      const [x, y, r, st] = queue.shift();
      pass(P.drop, (u) => { gl.uniform2f(u.center, x, y); gl.uniform1f(u.radius, r); gl.uniform1f(u.strength, st); gl.uniform1f(u.aspect, aspect); });
    }
    // while busy: a fresh, gentle drop every so often somewhere on the water
    if (busy && t - lastAuto > 900 + Math.random() * 900) {
      lastAuto = t;
      queue.push([0.15 + Math.random() * 0.7, 0.2 + Math.random() * 0.6, 0.03 + Math.random() * 0.03, 0.018 + Math.random() * 0.016]);
    }
    const damping = busy || t - lastKick < 2200 ? 0.995 : 0.978;                       // calm down faster once loading is over
    for (let i = 0; i < 2; i++) pass(P.update, (u) => { gl.uniform2f(u.delta, 1 / simW, 1 / simH); gl.uniform1f(u.damping, damping); });
    const live = busy || t - lastKick < 2200;                    // loading, or a one-off drop (logo landing)
    fade = live ? Math.min(1, fade + 0.06) : (t - Math.max(calmSince, lastKick) > 1400 ? Math.max(0, fade - 0.03) : fade);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.useProgram(P.render.p);
    gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, tex[cur]);
    gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, bgTex);
    const u = P.render.u;
    gl.uniform1i(u.s, 0); gl.uniform1i(u.bg, 1);
    gl.uniform2f(u.delta, 1 / simW, 1 / simH);
    gl.uniform2f(u.scale, map.scale[0], map.scale[1]);
    gl.uniform2f(u.offset, map.offset[0], map.offset[1]);
    gl.uniform1f(u.fade, fade);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    canvas.style.opacity = fade > 0.01 ? '1' : '0';
    if (!live && fade <= 0) { sleep(); return; }
    raf = requestAnimationFrame(frame);
  }
  function wake() {
    if (!ready) return;
    document.documentElement.classList.add('rippling');
    if (!running) { running = true; raf = requestAnimationFrame(frame); }
  }
  function sleep() {
    running = false;
    document.documentElement.classList.remove('rippling');
    canvas.style.opacity = '0';
    makeSim();                                                  // flat water for next time
  }
  function setBusy(b) {
    if (b === busy) return;
    busy = b;
    if (b) {
      // the first disturbance of still water: a bigger drop in the middle
      queue.push([0.5, 0.55, 0.06, 0.05]);
      lastAuto = performance.now();
      wake();
    } else {
      calmSince = performance.now();
    }
  }

  // What counts as "loading": placeholder skeletons on screen or a request taking >300 ms.
  let slow = 0, forced = false;
  const realFetch = window.fetch.bind(window);
  // Only requests that start right after a page opens or changes count — not the background polling.
  let lastNav = performance.now();
  addEventListener('hashchange', () => { lastNav = performance.now(); });
  window.fetch = function (...args) {
    let counted = false;
    const pageLoad = performance.now() - lastNav < 1500;
    const tm = pageLoad ? setTimeout(() => { counted = true; slow++; }, 300) : 0;
    const done = () => { clearTimeout(tm); if (counted) slow--; };
    const pr = realFetch(...args);
    pr.then(done, done);
    return pr;
  };
  function checkBusy() {
    // only while a PAGE is loading: placeholder skeletons on screen or a slow request — not running jobs
    const loading = (slow > 0 || !!document.querySelector('#app .skel'))
      && !document.documentElement.classList.contains('intro-on');
    setBusy(loading || forced);
  }

  // While it's rippling, moving the mouse trails tiny ripples — like a finger in water.
  let lastMove = 0;
  addEventListener('pointermove', (e) => {
    if (!running || !busy || e.timeStamp - lastMove < 60) return;
    lastMove = e.timeStamp;
    queue.push([e.clientX / innerWidth, 1 - e.clientY / innerHeight, 0.018, 0.006]);
  }, { passive: true });

  function start() {
    document.body.insertBefore(canvas, document.querySelector('.bgshade'));
    resize();
    ready = true;
    addEventListener('resize', () => { clearTimeout(start._t); start._t = setTimeout(resize, 150); });
    matchMedia('(max-aspect-ratio: 4/5)').addEventListener('change', loadPhoto);
    setInterval(checkBusy, 350);
    checkBusy();
  }
  if (document.readyState === 'loading') addEventListener('DOMContentLoaded', start); else start();

  // for testing: is the water texture renderable, and how big are the waves right now?
  function debug() {
    gl.bindFramebuffer(gl.FRAMEBUFFER, fbo[cur]);
    const status = gl.checkFramebufferStatus(gl.FRAMEBUFFER) === gl.FRAMEBUFFER_COMPLETE;
    const px = new Float32Array(simW * simH * 4);
    gl.readPixels(0, 0, simW, simH, gl.RGBA, gl.FLOAT, px);
    let max = 0; for (let i = 0; i < px.length; i += 4) max = Math.max(max, Math.abs(px[i]));
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    return { complete: status, maxHeight: max, sim: [simW, simH], running, fade, img: !!img, err: gl.getError() };
  }
  window.Ripples = { drop, setBusy: (b) => { forced = !!b; checkBusy(); }, debug };
})();
