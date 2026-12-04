/* Room mode — the 🛋 button hides the app and shows the room in HD, and the room is alive:
 * hover the ring light, the screens, the PC, the desk lamp, the poster… and click them.
 * Click empty space or press any key to come back.
 *
 * The photo and every interactive spot live in one "stage" sized like a cover background, so the spots stay
 * glued to the objects while the camera slowly drifts. Positions are % of the photo (2560×1440).
 */
(function () {
  'use strict';
  const html = document.documentElement;
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const IMG = '/assets/room-hd.jpg', IW = 2560, IH = 1440;

  // [id, label, left%, top%, width%, height%]
  const SPOTS = [
    ['lamp', '💡 Ring light — click to switch it off / on', 36.6, 33.6, 7.6, 10.4],
    ['screen1', '📺 Main monitor — click for another stream', 36.7, 44.2, 18.8, 19.8],
    ['screen2', '🖥 Second monitor — click for another clip', 56.7, 45.4, 18.6, 19.4],
    ['pc', '🖥 Gaming PC — click for turbo RGB', 16.4, 48.5, 14.8, 27.5],
    ['desklamp', '🏮 Desk lamp — click to switch it off / on', 78.6, 48.5, 7.4, 17.5],
    ['poster', '🗡 Zoro poster', 15.5, 0, 22.5, 33],
    ['frame', '🖼 Photo frame', 62.4, 28.4, 15.2, 16.6],
    ['ledL', '✨ LED strip', 0, 64.5, 20, 7],
  ];

  let scene, stage, label, dust, built = false, active = false, lightsOff = false, deskOff = false;
  let streams = null, clips = null, raf = 0;

  // ---------------------------------------------------------------- build once
  function build() {
    if (built) return;
    built = true;
    scene = document.createElement('div');
    scene.id = 'roomScene';
    scene.className = 'roomscene';
    scene.innerHTML = `<div class="stage"><img class="roomimg" src="${IMG}" alt="" draggable="false">
      <div class="roomlight"></div><div class="roomdark"></div><div class="roomwarm"></div>
      ${SPOTS.map(([id, lab, l, t, w, h]) => `<div class="hot hot-${id}" data-id="${id}" data-label="${lab}"
        style="left:${l}%;top:${t}%;width:${w}%;height:${h}%"><i class="fx"></i><i class="fx2"></i>
        ${id.startsWith('screen') ? '<div class="scr"><div class="noise"></div></div>' : ''}</div>`).join('')}
      ${leds()}
      <canvas class="dust"></canvas></div><div class="roomlabel"></div>`;
    document.body.insertBefore(scene, document.querySelector('.bgshade'));
    stage = scene.querySelector('.stage');
    label = scene.querySelector('.roomlabel');
    dust = scene.querySelector('.dust');
    scene.querySelectorAll('.hot').forEach((el) => {
      el.addEventListener('pointerenter', () => hover(el, true));
      el.addEventListener('pointerleave', () => hover(el, false));
      el.addEventListener('click', (e) => { e.stopPropagation(); press(el); });
    });
    scene.addEventListener('pointermove', (e) => {
      label.style.transform = `translate(${e.clientX + 16}px, ${e.clientY + 18}px)`;
    });
    addEventListener('resize', layout);
  }

  // the LED strip dots along the left wall, glowing in a slow colour chase
  function leds() {
    const pts = [];
    for (let i = 0; i < 18; i++) {
      const t = i / 17;
      pts.push(`<b style="left:${(0.6 + t * 18.6).toFixed(2)}%;top:${(69.8 - t * 3.3).toFixed(2)}%;--d:${(i * 0.14).toFixed(2)}s"></b>`);
    }
    for (let i = 0; i < 8; i++) {
      const t = i / 7;
      pts.push(`<b style="left:${(86.4 + t * 1.6).toFixed(2)}%;top:${(74.5 + t * 9).toFixed(2)}%;--d:${(i * 0.18 + 1).toFixed(2)}s"></b>`);
    }
    return `<div class="leds">${pts.join('')}</div>`;
  }

  // cover-fit the stage like a background image (with a little extra so the drift never shows an edge)
  function layout() {
    if (!stage) return;
    const vw = innerWidth, vh = innerHeight;
    const s = Math.max(vw / IW, vh / IH) * 1.04;
    const w = IW * s, h = IH * s;
    Object.assign(stage.style, { width: `${w}px`, height: `${h}px`, left: `${(vw - w) / 2}px`, top: `${(vh - h) * 0.42}px` });
    dust.width = Math.round(w / 2); dust.height = Math.round(h / 2);
  }

  // ---------------------------------------------------------------- hover / click
  function hover(el, on) {
    const id = el.dataset.id;
    el.classList.toggle('on', on);
    label.textContent = on ? el.dataset.label : '';
    label.classList.toggle('show', on);
    html.classList.toggle('room-hovering', on);
    if (id === 'lamp' && !lightsOff) scene.classList.toggle('lamp-glow', on);
    if (id === 'desklamp' && !deskOff) scene.classList.toggle('desk-glow', on);
    if (id === 'screen1') on ? playStream(el) : stopScreen(el);
    if (id === 'screen2') on ? playClip(el) : stopScreen(el);
  }

  function press(el) {
    const id = el.dataset.id;
    if (id === 'lamp') {
      lightsOff = !lightsOff;
      scene.classList.toggle('lights-off', lightsOff);
      scene.classList.toggle('lamp-glow', !lightsOff && el.classList.contains('on'));
    } else if (id === 'desklamp') {
      deskOff = !deskOff;
      scene.classList.toggle('desk-off', deskOff);
      scene.classList.toggle('desk-glow', !deskOff && el.classList.contains('on'));
    } else if (id === 'screen1') {
      stopScreen(el, true); playStream(el);
    } else if (id === 'screen2') {
      stopScreen(el, true); playClip(el);
    } else if (id === 'pc') {
      scene.classList.toggle('pc-turbo');
    } else {
      el.classList.remove('flash'); el.offsetWidth; el.classList.add('flash');
    }
  }

  // ---------------------------------------------------------------- the screens
  async function getStreams() {
    if (streams) return streams;
    try {
      const r = await fetch('/api/channel').then((x) => x.json());
      streams = (r.streams || []).filter((s) => s.id && s.id.length === 11 && s.live_status !== 'is_live');
    } catch (e) { streams = []; }
    return streams;
  }

  async function getClips() {
    if (clips) return clips;
    clips = [];
    try {
      const ps = await fetch('/api/projects').then((x) => x.json());
      for (const p of ps.filter((x) => x.clip_count > 0).slice(0, 8)) {
        const d = await fetch(`/api/projects/${encodeURIComponent(p.id)}`).then((x) => x.json());
        (d.clips || []).forEach((c) => c.outputs && c.outputs.video && clips.push({ url: c.outputs.video, title: c.title || p.title }));
      }
    } catch (e) { /* no clips yet */ }
    return clips;
  }

  function showOnScreen(el, node, title) {
    const scr = el.querySelector('.scr');
    scr.querySelectorAll('iframe, video').forEach((n) => n.remove());
    scr.appendChild(node);
    el.classList.add('playing');
    if (title) label.textContent = `▶ ${title}`;
  }

  async function playStream(el) {
    const list = await getStreams();
    if (!el.classList.contains('on')) return;
    if (!list.length) { label.textContent = '📺 No streams found (offline?)'; return; }
    const s = list[Math.floor(Math.random() * list.length)];
    const start = s.duration ? Math.floor(s.duration * (0.15 + Math.random() * 0.6)) : 60;
    const f = document.createElement('iframe');
    f.src = `https://www.youtube-nocookie.com/embed/${s.id}?autoplay=1&mute=1&controls=0&playsinline=1&rel=0&modestbranding=1&iv_load_policy=3&disablekb=1&start=${start}`;
    f.allow = 'autoplay; encrypted-media';
    f.tabIndex = -1;
    f.addEventListener('load', () => setTimeout(() => f.classList.add('ready'), 900));
    showOnScreen(el, f, s.title);
  }

  async function playClip(el) {
    const list = await getClips();
    if (!el.classList.contains('on')) return;
    if (!list.length) {                       // no rendered clips yet: show a stream instead
      return playStream(el);
    }
    const c = list[Math.floor(Math.random() * list.length)];
    const v = document.createElement('video');
    Object.assign(v, { src: c.url, muted: true, autoplay: true, loop: true, playsInline: true });
    v.addEventListener('playing', () => v.classList.add('ready'));
    showOnScreen(el, v, c.title);
  }

  function stopScreen(el, instant) {
    el.classList.remove('playing');
    const nodes = el.querySelectorAll('.scr iframe, .scr video');
    nodes.forEach((n) => n.classList.remove('ready'));
    setTimeout(() => nodes.forEach((n) => n.remove()), instant ? 0 : 500);
  }

  // ---------------------------------------------------------------- floating dust in the light
  const motes = Array.from({ length: 46 }, () => ({ x: Math.random(), y: Math.random(), r: 0.6 + Math.random() * 1.6,
    vx: (Math.random() - 0.5) * 0.00012, vy: -0.00004 - Math.random() * 0.00012, a: 0.2 + Math.random() * 0.6, p: Math.random() * 6.28 }));
  function drawDust(t) {
    raf = 0;
    if (!active) return;
    const ctx = dust.getContext('2d'), W = dust.width, H = dust.height;
    ctx.clearRect(0, 0, W, H);
    const lx = 0.40, ly = 0.39;                          // the ring light: motes near it shine brighter
    for (const m of motes) {
      m.x += m.vx; m.y += m.vy;
      if (m.y < -0.02) { m.y = 1.02; m.x = Math.random(); }
      if (m.x < -0.02 || m.x > 1.02) m.x = Math.random();
      const near = Math.max(0, 1 - Math.hypot(m.x - lx, (m.y - ly) * 0.7) / 0.35);
      const tw = 0.6 + 0.4 * Math.sin(t / 900 + m.p);
      const a = m.a * tw * (0.25 + (lightsOff ? 0.1 : 1) * near * 1.6);
      ctx.beginPath();
      ctx.fillStyle = `rgba(225,230,255,${Math.min(0.9, a).toFixed(3)})`;
      ctx.arc(m.x * W, m.y * H, m.r * (1 + near), 0, 6.283);
      ctx.fill();
    }
    raf = requestAnimationFrame(drawDust);
  }

  // ---------------------------------------------------------------- enter / leave room mode
  window.RoomScene = {
    preload() { const i = new Image(); i.src = IMG; },
    enter() {
      build();
      layout();
      active = true;
      scene.classList.add('in');
      if (!reduce && !raf) raf = requestAnimationFrame(drawDust);
      getStreams(); getClips();                             // warm up so the screens start quickly
    },
    exit() {
      active = false;
      if (!scene) return;
      scene.classList.remove('in');
      scene.querySelectorAll('.hot.on').forEach((el) => hover(el, false));
      html.classList.remove('room-hovering');
    },
  };
})();
