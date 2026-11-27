'use strict';
/* Januzz web UI — plain JavaScript, no build step. */

// ----------------------------------------------------------------------------- helpers
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const pad2 = (n) => String(n).padStart(2, '0');
const REDUCED = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

function fmt(t) {
  t = Math.max(0, Math.floor(Number(t) || 0));
  const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), s = t % 60;
  return h ? `${h}:${pad2(m)}:${pad2(s)}` : `${m}:${pad2(s)}`;
}
function fmtExact(t) {
  const r = Math.round(Math.max(0, Number(t) || 0) * 10) / 10;
  const whole = Math.floor(r);
  return `${fmt(whole)}.${Math.round((r - whole) * 10)}`;
}
function parseTime(str) {
  const s = String(str ?? '').trim();
  if (!s) return NaN;
  const parts = s.split(':').map(Number);
  if (parts.some((x) => Number.isNaN(x))) return NaN;
  return parts.reduce((acc, x) => acc * 60 + x, 0);
}
function ago(ts) {
  if (!ts) return '';
  const d = (Date.now() / 1000 - ts) / 86400;
  if (d < 1) return 'today';
  if (d < 2) return 'yesterday';
  if (d < 30) return `${Math.floor(d)} days ago`;
  if (d < 365) return `${Math.floor(d / 30)} months ago`;
  return `${Math.floor(d / 365)} years ago`;
}
function num(n) {
  if (n == null) return '';
  return n >= 1e6 ? (n / 1e6).toFixed(1) + 'M' : n >= 1e3 ? (n / 1e3).toFixed(1) + 'K' : String(n);
}
function opt(value, label, current, title) {
  const sel = String(value) === String(current) ? 'selected' : '';
  return `<option value="${esc(value)}" ${sel} ${title ? `title="${esc(title)}"` : ''}>${esc(label)}</option>`;
}
function chk(id, label, on) {
  return `<label class="check"><input type="checkbox" id="${id}" ${on ? 'checked' : ''}> ${esc(label)}</label>`;
}
function slider(id, label, val, min, max, step, f) {
  S.fmts[id] = f || ((v) => v);
  return `<label class="slider"><span>${esc(label)}</span><span class="val" id="${id}_v">${esc(S.fmts[id](Number(val)))}</span>
    <input type="range" id="${id}" min="${min}" max="${max}" step="${step}" value="${val}"></label>`;
}
function optgroup(name, choices, current) {
  return `<div class="opts" data-group="${name}">${choices.map(([v, label, sub]) =>
    `<div class="opt ${String(v) === String(current) ? 'on' : ''}" data-val="${esc(v)}"><b>${esc(label)}</b>${sub ? `<span class="tiny">${esc(sub)}</span>` : ''}</div>`).join('')}</div>`;
}
function groupVal(name, root = document) {
  const el = $(`[data-group="${name}"] .opt.on`, root);
  return el ? el.dataset.val : null;
}
function setHTML(el, html) {
  if (!el || el._html === html) return false;
  el.innerHTML = html;
  el._html = html;
  return true;
}
function deepMerge(base, over) {
  for (const [k, v] of Object.entries(over || {})) {
    if (v && typeof v === 'object' && !Array.isArray(v) && base[k] && typeof base[k] === 'object' && !Array.isArray(base[k])) deepMerge(base[k], v);
    else base[k] = v;
  }
  return base;
}
function luminance(hex) {
  const h = (hex || '#ffffff').replace('#', '');
  const r = parseInt(h.slice(0, 2), 16), g = parseInt(h.slice(2, 4), 16), b = parseInt(h.slice(4, 6), 16);
  return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255;
}
function countUp(el, to, ms = 700) {
  if (!el || REDUCED) { if (el) el.textContent = Math.round(to); return; }
  const t0 = performance.now();
  const step = (t) => {
    const p = Math.min(1, (t - t0) / ms);
    el.textContent = Math.round(to * (1 - Math.pow(1 - p, 3)));
    if (p < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

async function api(method, url, body) {
  const o = { method, headers: {} };
  if (body instanceof FormData) o.body = body;
  else if (body !== undefined) { o.headers['Content-Type'] = 'application/json'; o.body = JSON.stringify(body); }
  const r = await fetch(url, o);
  let data = null;
  try { data = await r.json(); } catch (_) { /* no body */ }
  if (!r.ok) {
    const d = data && data.detail;
    throw new Error(typeof d === 'string' ? d : (d ? JSON.stringify(d) : `HTTP ${r.status}`));
  }
  return data;
}
const GET = (u) => api('GET', u);
const POST = (u, b = {}) => api('POST', u, b);
const DEL = (u) => api('DELETE', u);

function toast(msg, kind = 'info', ms = 5000) {
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.textContent = msg;
  $('#toast').appendChild(el);
  setTimeout(() => { el.classList.add('out'); setTimeout(() => el.remove(), 320); }, ms);
}

// ripple on every button
document.addEventListener('pointerdown', (e) => {
  const b = e.target.closest('.btn');
  if (!b || b.disabled || REDUCED) return;
  const r = b.getBoundingClientRect();
  const s = document.createElement('span');
  const size = Math.max(r.width, r.height);
  s.className = 'ripple';
  s.style.cssText = `width:${size}px;height:${size}px;left:${e.clientX - r.left - size / 2}px;top:${e.clientY - r.top - size / 2}px`;
  b.appendChild(s);
  setTimeout(() => s.remove(), 650);
});

const STAGES = {
  queued: 'Waiting', probe: 'Reading stream info', download: 'Downloading (light)', transcribe: 'Transcribing',
  listen: 'Listening to the top moments',
  signals: 'Measuring signals', moments: 'Finding moments', judge: 'AI review', rank: 'Ranking',
  fetch: 'Downloading HD section', captions: 'Captions', voiceover: 'Voice-over', compose: 'Rendering video',
  thumbnail: 'Thumbnail',
};
const LANE_COLORS = {
  hype: '#ff6bd6', chat_rate: '#5ee7ff', chat_emotion: '#9b8cff', heatmap: '#ffd166', comments: '#4ef0a0',
  loudness: '#ff8a5c', motion: '#7dd3fc', speech: '#f9a8d4',
};
const LAYOUT_ICONS = { blur: '▣', gradient: '◧', split: '⬒', crop: '▮', fit: '▭' };
const LAYOUT_NAMES = { blur: 'Blur', gradient: 'Gradient', split: 'Split', crop: 'Crop', fit: 'Fit' };
const SWATCH_NAMES = { primary: 'Highlight', text: 'Text', outline: 'Outline', bg_top: 'Bg top', bg_bottom: 'Bg bottom' };
const FORMAT_NAMES = { '9:16': '9:16 — Shorts / Reels / TikTok', '4:5': '4:5 — Instagram feed', '1:1': '1:1 — Square', '16:9': '16:9 — YouTube' };

const S = {
  options: null, status: null, settings: null, channel: null, timer: null, pid: null, data: null, chart: null,
  selected: null, filter: 'all', showHidden: false, sigMoments: '', ed: null, winVoices: null, logOpen: false,
  seen: new Set(), fmts: {}, kind: 'all', q: '', chartAnim: 0,
};

// ----------------------------------------------------------------------------- boot & routing
window.addEventListener('DOMContentLoaded', boot);
window.addEventListener('hashchange', route);
window.addEventListener('resize', () => { drawChart(); if (S.ed) drawBox(); });
document.addEventListener('toggle', (e) => { if (e.target.matches && e.target.matches('[data-log]')) S.logOpen = e.target.open; }, true);
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeModal(); });

async function boot() {
  try {
    [S.options, S.status, S.settings] = await Promise.all([GET('/api/options'), GET('/api/status'), GET('/api/settings')]);
  } catch (e) {
    $('#app').innerHTML = `<div class="err">Can't reach the Januzz server. Is the Januzz window still open?\n\n${esc(e.message)}</div>`;
    return;
  }
  renderPills();
  route();
}

function route() {
  clearInterval(S.timer);
  S.timer = null;
  closeModal(true);
  window.scrollTo({ top: 0, behavior: REDUCED ? 'auto' : 'smooth' });
  const h = location.hash || '#/';
  $$('[data-nav]').forEach((a) => a.classList.toggle('active', (h.startsWith('#/settings') ? 'settings' : 'home') === a.dataset.nav));
  if (h.startsWith('#/p/')) return viewProject(decodeURIComponent(h.slice(4)));
  if (h.startsWith('#/settings')) return viewSettings();
  return viewHome();
}

function renderPills() {
  const st = S.status || {};
  const pill = (cls, label, title) => `<span class="pill ${cls}" title="${esc(title || '')}">${esc(label)}</span>`;
  $('#statusPills').innerHTML =
    pill(st.ffmpeg ? 'ok' : 'bad', (st.ffmpeg ? '● ' : '○ ') + 'FFmpeg', st.ffmpeg || 'missing') +
    pill(st.deno ? 'ok' : 'bad', (st.deno ? '● ' : '○ ') + 'Deno', st.deno || 'missing — needed for YouTube') +
    pill(st.ai_ready ? 'ok' : 'off', st.ai_ready ? `● AI: ${st.ai_model}` : '○ AI off (optional)', 'Settings → AI') +
    (st.encoder ? pill('ok', `⚡ ${st.encoder}`, 'Video encoder') : '');
}

function closeModal(instant) {
  const m = $('#modal');
  if (!m || m.classList.contains('hidden')) { S.ed = null; return; }
  const finish = () => { m.classList.add('hidden'); m.classList.remove('closing'); m.innerHTML = ''; };
  S.ed = null;
  if (instant || REDUCED) return finish();
  m.classList.add('closing');
  setTimeout(finish, 190);
}

function enterClass(id) {
  if (S.seen.has(id)) return '';
  S.seen.add(id);
  return 'rise';
}

// ----------------------------------------------------------------------------- home (the channel)
function loadOpts() {
  const d = Object.assign({}, (S.options && S.options.default_options) || {});
  try { Object.assign(d, JSON.parse(localStorage.getItem('januzz.opts') || '{}')); } catch (_) { /* ignore */ }
  return d;
}
function saveOpts(o) { try { localStorage.setItem('januzz.opts', JSON.stringify(o)); } catch (_) { /* ignore */ } }

function viewHome() {
  const ch = (S.options && S.options.channel) || { name: 'Kaustehh', handle: '@Kaustehh', url: '#' };
  const d = loadOpts();
  const st = S.status || {};
  const warns = [];
  if (!st.ffmpeg) warns.push('FFmpeg is missing — run <b>setup.bat</b> and restart Januzz.');
  if (!st.deno) warns.push('Deno is missing — YouTube downloads need it. Run <b>setup.bat</b> and restart.');
  $('#app').innerHTML = `<div class="view">
    <section class="card channel rise" id="chHero">
      <div class="banner" id="chBanner"></div>
      <div class="avatar" id="chAvatar">${esc(ch.name[0])}</div>
      <div style="min-width:0">
        <div class="small muted">Januzz is clipping for</div>
        <h1 class="gradtext">${esc(ch.name)}</h1>
        <div class="muted"><span class="stat"><b id="chSubs">—</b> subscribers</span><span class="stat"><b id="chCount">—</b> streams & videos</span></div>
      </div>
      <div class="acts">
        <a class="btn" href="${esc(ch.url)}" target="_blank" rel="noopener">Open channel ↗</a>
        <button class="btn" id="bRefresh">↻ Refresh list</button>
      </div>
    </section>
    ${warns.map((w) => `<div class="warn">${w}</div>`).join('')}
    <details class="card adv rise" style="--i:1;margin-top:16px">
      <summary>Clip settings for new analyses — length, how many, signals, AI</summary>
      <div style="margin-top:14px">
        <div class="grid3">
          <label>How many clips <input id="oClips" type="number" min="1" max="30" value="${d.clips}"></label>
          <label>Shortest clip (s) <input id="oMin" type="number" min="5" max="170" value="${d.min_len}"></label>
          <label>Longest clip (s) <input id="oMax" type="number" min="10" max="180" value="${d.max_len}"></label>
          <label>Ideal length (s) <input id="oTarget" type="number" min="5" max="180" value="${d.target_len}"></label>
          <label>Story spoilers <select id="oSpoil">${opt('flag', 'Show, with a warning', d.spoilers)}${opt('hide', 'Hide them', d.spoilers)}</select></label>
          <label>Moments for the AI (0 = Settings) <input id="oJudge" type="number" min="0" max="60" value="${d.judge_count}"></label>
        </div>
        <div class="checks">
          ${chk('oChat', 'Live chat replay', d.chat)} ${chk('oComments', 'Comments with timestamps', d.comments)}
          ${chk('oCaptions', 'Captions / transcript', d.captions)} ${chk('oVisual', 'On-screen action', d.visual)}
          ${chk('oAI', st.ai_ready ? `AI review (${st.ai_model})` : 'AI review — off until you add an AI in Settings', d.ai && st.ai_ready)}
        </div>
      </div>
    </details>
    <h2>Streams & videos <span class="tiny muted" id="fetchNote"></span></h2>
    <div class="toolbar">
      <div class="tabs" id="kindTabs">
        <button class="tab ${S.kind === 'all' ? 'active' : ''}" data-kind="all">All</button>
        <button class="tab ${S.kind === 'stream' ? 'active' : ''}" data-kind="stream">Past streams</button>
        <button class="tab ${S.kind === 'video' ? 'active' : ''}" data-kind="video">Videos</button>
        <button class="tab ${S.kind === 'done' ? 'active' : ''}" data-kind="done">Analyzed</button>
      </div>
      <input type="search" id="q" placeholder="Search titles…" value="${esc(S.q)}">
    </div>
    <div id="sgrid" class="sgrid">${Array.from({ length: 8 }, (_, i) => `<div class="card scard rise" style="--i:${i}"><div class="thumb skel"></div><div class="sbody"><div class="skel" style="height:16px"></div><div class="skel" style="height:16px;width:60%"></div></div></div>`).join('')}</div>
    <h2>Add a video by link or file</h2>
    <div class="card rise" style="--i:2">
      <div class="grid2">
        <form id="linkForm"><label>A ${esc(ch.name)} YouTube link <div class="row" style="margin-top:5px"><input id="inUrl" type="url" placeholder="https://www.youtube.com/watch?v=…" class="grow" style="flex:1"><button class="btn primary" type="submit">Analyze</button></div></label></form>
        <form id="fileForm"><label>…or a recording on this PC (full path) <div class="row" style="margin-top:5px"><input id="inPath" type="text" placeholder="C:\\Users\\you\\Videos\\stream.mp4" style="flex:1"><button class="btn" type="submit">Analyze</button></div></label></form>
      </div>
      <div class="tiny muted" style="margin-top:8px">Januzz only clips ${esc(ch.name)}'s channel — links from other channels are refused.</div>
    </div>
  </div>`;
  $('#bRefresh').addEventListener('click', () => loadChannel(true));
  $('#kindTabs').addEventListener('click', (e) => {
    const b = e.target.closest('[data-kind]');
    if (!b) return;
    S.kind = b.dataset.kind;
    $$('#kindTabs .tab').forEach((x) => x.classList.toggle('active', x === b));
    renderGrid(true);
  });
  $('#q').addEventListener('input', (e) => { S.q = e.target.value; renderGrid(true); });
  $('#sgrid').addEventListener('click', onStreamClick);
  $$('.adv input, .adv select').forEach((el) => el.addEventListener('change', () => saveOpts(collectOpts())));
  $('#linkForm').addEventListener('submit', (e) => { e.preventDefault(); analyze({ url: $('#inUrl').value.trim() }); });
  $('#fileForm').addEventListener('submit', (e) => { e.preventDefault(); analyze({ path: $('#inPath').value.trim() }); });
  loadChannel(false);
  S.timer = setInterval(() => loadChannel(false, true), 3000);
}

function collectOpts() {
  return {
    clips: +$('#oClips').value, min_len: +$('#oMin').value, max_len: +$('#oMax').value, target_len: +$('#oTarget').value,
    judge_count: +$('#oJudge').value, spoilers: $('#oSpoil').value, chat: $('#oChat').checked,
    comments: $('#oComments').checked, captions: $('#oCaptions').checked, visual: $('#oVisual').checked,
    ai: $('#oAI').checked, credit: '', permission: true,
  };
}

async function loadChannel(refresh, quiet) {
  if (!$('#sgrid')) return;
  if (refresh) { $('#bRefresh').disabled = true; $('#fetchNote').textContent = 'refreshing…'; }
  try {
    S.channel = await GET('/api/channel' + (refresh ? '?refresh=true' : ''));
  } catch (e) {
    if (!quiet) setHTML($('#sgrid'), `<div class="err" style="grid-column:1/-1">Couldn't load the channel: ${esc(e.message)}\n\nCheck your internet connection and press ↻ Refresh list.</div>`);
    return;
  } finally {
    if ($('#bRefresh')) $('#bRefresh').disabled = false;
  }
  if (!$('#sgrid')) return;
  const c = S.channel.channel || {};
  // Swap images in only once they've loaded, so the avatar never sits empty. A 176px avatar is ~20 KB
  // instead of the ~300 KB original ("=s0").
  const swapIn = (el, url) => {
    if (!el || el.dataset.img === url) return;
    el.dataset.img = url;
    const img = new Image();
    img.onload = () => { if (el.dataset.img === url) { el.style.backgroundImage = `url("${url}")`; if (el.id === 'chAvatar') el.textContent = ''; } };
    img.src = url;
  };
  if (c.avatar) swapIn($('#chAvatar'), c.avatar.replace(/=s\d+[^/]*$/, '=s176-c-k-c0x00ffffff-no-rj'));
  if (c.banner) swapIn($('#chBanner'), c.banner);
  const subs = $('#chSubs');
  if (subs && subs.textContent === '—' && c.followers != null) countUp(subs, c.followers);
  const cnt = $('#chCount');
  if (cnt && cnt.textContent === '—') countUp(cnt, (S.channel.streams || []).length);
  $('#fetchNote').textContent = S.channel.stale ? '(offline — showing the last list)' : `updated ${ago(S.channel.fetched)}`;
  renderGrid(false);
}

function visibleStreams() {
  const q = S.q.trim().toLowerCase();
  return ((S.channel && S.channel.streams) || []).filter((s) =>
    (S.kind === 'all' || (S.kind === 'done' ? !!s.project : s.kind === S.kind)) && (!q || s.title.toLowerCase().includes(q)));
}

function renderGrid(force) {
  const list = visibleStreams();
  const sig = JSON.stringify([S.kind, S.q, list.map((s) => [s.id, s.project && s.project.job, s.project && s.project.clip_count, s.project && s.project.counts])]);
  const g = $('#sgrid');
  if (!force && g._sig === sig) return;
  g._sig = sig;
  g.innerHTML = list.length ? list.map(streamCard).join('') : '<div class="empty" style="grid-column:1/-1">Nothing here yet.</div>';
}

function streamCard(s, i) {
  const p = s.project;
  const job = (p && p.job) || {};
  const live = s.live_status === 'is_live';
  let badge = '', btn = '';
  if (live) { badge = '<span class="badge fail">🔴 Live now</span>'; btn = '<button class="btn sm" disabled>Wait until it ends</button>'; }
  else if (!p) btn = '<button class="btn sm primary" data-act="analyze">✨ Find clips</button>';
  else {
    if (['queued', 'running'].includes(job.status)) badge = `<span class="badge work">Analyzing ${Math.round((job.progress || 0) * 100)}%</span>`;
    else if (job.status === 'error') badge = '<span class="badge fail">Failed</span>';
    else badge = `<span class="badge ready">✓ ${(p.counts && p.counts.moments) || 0} moments · ${p.clip_count} clips</span>`;
    btn = '<button class="btn sm" data-act="open">Open →</button>';
  }
  const bar = p && ['queued', 'running'].includes(job.status) ? `<div class="bar"><i style="width:${Math.round((job.progress || 0) * 100)}%"></i></div>` : '';
  return `<div class="card scard ${enterClass('s' + s.id)}" style="--i:${Math.min(i, 12)}" data-vid="${esc(s.id)}">
    <div class="thumb"><img src="${esc(s.thumbnail)}" alt="" loading="lazy">
      ${s.duration ? `<span class="dur">${fmt(s.duration)}</span>` : ''}<span class="kind">${s.kind === 'stream' ? '● Stream' : '▶ Video'}</span>
      <div class="play"><span>${p ? '→' : '✨'}</span></div></div>
    <div class="sbody">
      <div class="stitle">${esc(s.title)}</div>
      <div class="tiny muted">${[s.views != null ? num(s.views) + ' views' : '', ago(s.timestamp)].filter(Boolean).join(' · ')}</div>
      ${bar}
      <div class="sfoot">${badge}<div class="grow"></div>${btn}</div>
    </div></div>`;
}

function onStreamClick(e) {
  const card = e.target.closest('[data-vid]');
  if (!card || !S.channel) return;
  const s = S.channel.streams.find((x) => x.id === card.dataset.vid);
  if (!s || s.live_status === 'is_live') return;
  if (s.project) { location.hash = `#/p/${s.project.id}`; return; }
  analyze({ url: s.url, title: s.title });
}

async function analyze(body) {
  if (!body.url && !body.path) { toast('Paste a link or a file path first.', 'error'); return; }
  try {
    const p = await POST('/api/projects', Object.assign({ options: collectOpts() }, body));
    toast(p.existing ? 'Already analyzed — opening it.' : 'Analyzing… you can watch the progress.', 'ok');
    location.hash = `#/p/${p.id}`;
  } catch (e) {
    toast(e.message, 'error', 7000);
  }
}

// ----------------------------------------------------------------------------- project page
async function viewProject(pid) {
  Object.assign(S, { pid, data: null, chart: null, selected: null, sigMoments: '', filter: 'all', chartAnim: 0 });
  $('#app').innerHTML = `<div class="view">
    <div id="projHead" class="card phead rise"><div class="skel" style="height:60px;width:100%"></div></div>
    <div id="jobBox" class="jobbox"></div>
    <div class="pmain">
      <div class="left">
        <div class="card rise" style="--i:1"><div id="player" class="player-frame"><div class="muted">Pick a moment to preview it here</div></div>
          <div id="playerInfo" class="small muted" style="margin-top:8px"></div></div>
        <div class="card rise" style="--i:2">
          <div class="chart-head"><b>Hype timeline — the ups and downs</b><span class="small muted">Click to jump · shaded boxes are moments</span></div>
          <div class="chartwrap"><canvas id="chart" height="200"></canvas><div id="chartTip" class="tip hidden"></div></div>
          <div id="chartEmpty" class="small muted"></div>
        </div>
      </div>
      <div class="card mpanel rise" style="--i:3">
        <div class="mhead"><b>Moments</b><span id="mcount" class="small muted"></span><div class="grow"></div>
          <label class="check small"><input type="checkbox" id="showHidden"> show hidden</label></div>
        <div id="mfilters" class="filters"></div>
        <div id="mlist" class="mlist" style="margin-top:10px">${Array.from({ length: 4 }, () => '<div class="skel" style="height:120px"></div>').join('')}</div>
      </div>
    </div>
    <h2>Clips</h2>
    <div id="clist" class="cgrid"></div></div>`;
  bindChart();
  $('#projHead').addEventListener('click', onHeadClick);
  $('#mlist').addEventListener('click', onMomentClick);
  $('#mfilters').addEventListener('click', (e) => {
    const b = e.target.closest('[data-filter]');
    if (b) { S.filter = b.dataset.filter; renderMoments(true); drawChart(); }
  });
  $('#clist').addEventListener('click', onClipClick);
  $('#showHidden').addEventListener('change', (e) => { S.showHidden = e.target.checked; renderMoments(true); drawChart(); });
  await refreshProject();
  S.timer = setInterval(refreshProject, 2000);
}

async function refreshProject() {
  if (!S.pid) return;
  let d;
  try {
    d = await GET(`/api/projects/${encodeURIComponent(S.pid)}`);
  } catch (e) {
    clearInterval(S.timer);
    $('#app').innerHTML = `<div class="view"><div class="err">${esc(e.message)}</div><p><a href="#/">← Back</a></p></div>`;
    return;
  }
  if (location.hash !== `#/p/${S.pid}`) return;
  const prev = S.data;
  S.data = d;
  renderHead();
  renderJob();
  renderMoments(false);
  const was = prev && prev.project.job && prev.project.job.status;
  const now = d.project.job && d.project.job.status;
  if (!S.chart || (was !== now && now !== 'running')) loadChart();
  renderClips();
  if (!prev) showPoster();
}

function renderHead() {
  const p = S.data.project, src = p.source || {}, job = p.job || {};
  const running = ['queued', 'running'].includes(job.status);
  const link = src.url ? `<a href="${esc(src.url)}" target="_blank" rel="noopener">open on YouTube ↗</a>` : esc(src.path || '');
  const sig = p.signals || {};
  const labels = (S.options && S.options.signal_labels) || {};
  setHTML($('#projHead'), `
    <div style="min-width:0;flex:1">
      <div class="small"><a href="#/">← All streams</a></div>
      <h1>${esc(p.title || src.title || 'Stream')}</h1>
      <div class="meta">${esc(src.channel || '')}${src.channel ? ' · ' : ''}${fmt(src.duration)} · ${link}
        ${p.counts && p.counts.chat ? ` · ${p.counts.chat.toLocaleString()} chat messages` : ''}
        ${sig.chat_lag ? ` · chat delay ${sig.chat_lag}s` : ''}${p.ai_cost ? ` · AI spend $${p.ai_cost.toFixed(3)}` : ''}</div>
      ${sig.available ? `<div class="chips">${sig.available.map((k) => `<span class="chip">${esc(labels[k] || k)}</span>`).join('')}</div>` : ''}
      ${p.needs_reanalyze && !running ? `<div class="notice small">This stream was analyzed by an older version that picked up YouTube's wrong-language captions. They're hidden now — click <b>Re-analyze</b> to get Hinglish hooks &amp; captions.</div>` : ''}
    </div>
    <div class="acts">
      ${running ? '<button class="btn danger" data-act="cancel">■ Stop</button>' : `
        ${S.status && S.status.ai_ready ? '<button class="btn" data-act="judge" title="Ask the AI to review 10 more moments">🤖 AI review +10</button>' : ''}
        <button class="btn" data-act="rerank" title="Re-score with the signal weights in Settings">↻ Re-rank</button>
        <button class="btn" data-act="reanalyze">Re-analyze</button>`}
      <button class="btn danger" data-act="delete">Delete</button>
    </div>`);
}

async function onHeadClick(e) {
  const el = e.target.closest('[data-act]');
  if (!el) return;
  const act = el.dataset.act;
  const base = `/api/projects/${encodeURIComponent(S.pid)}`;
  try {
    if (act === 'cancel') { await POST(`${base}/cancel`); toast('Stopping…'); }
    if (act === 'judge') { await POST(`${base}/judge`, { count: 10 }); toast('AI is reviewing 10 more moments…'); }
    if (act === 'rerank') { const r = await POST(`${base}/rerank`); S.data.moments = r.moments; renderMoments(true); drawChart(); toast('Re-ranked.', 'ok'); }
    if (act === 'reanalyze') { if (confirm('Analyze this stream again? Existing clips are kept.')) { await POST(`${base}/reanalyze`); toast('Re-analyzing…'); } }
    if (act === 'delete') {
      if (!confirm('Delete this stream analysis and all its clips from this PC?')) return;
      await DEL(base);
      toast('Deleted.', 'ok');
      location.hash = '#/';
      return;
    }
    refreshProject();
  } catch (err) {
    toast(err.message, 'error');
  }
}

function renderJob() {
  const job = S.data.project.job || {};
  const box = $('#jobBox');
  const st = job.status;
  if (!st || st === 'done') { setHTML(box, ''); return; }
  const log = (job.log || []).slice(-60).join('\n');
  const logBlock = `<details data-log ${S.logOpen ? 'open' : ''}><summary class="small muted" style="cursor:pointer;margin-top:10px">Details</summary><div class="log">${esc(log)}</div></details>`;
  const pct = Math.round((job.progress || 0) * 100);
  if (st === 'running' || st === 'queued') {
    setHTML(box, `<div class="card"><div class="stage"><span><span class="dot running" style="display:inline-block;margin-right:8px"></span>${esc(STAGES[job.stage] || job.stage || 'Working')}</span>
      <span class="small muted">${pct}%</span></div>
      <div class="small muted" style="margin-bottom:8px">${esc(job.message || '')}</div>
      <div class="bar"><i style="width:${pct}%"></i></div>${logBlock}</div>`);
  } else if (st === 'error') {
    setHTML(box, `<div class="card"><div class="err"><b>Something went wrong:</b> ${esc(job.error || 'unknown error')}</div>${logBlock}</div>`);
  } else if (st === 'cancelled') {
    setHTML(box, `<div class="card small muted">Stopped. Click Re-analyze to run it again.${logBlock}</div>`);
  }
}

function catInfo(id) {
  const c = ((S.options && S.options.categories) || []).find((x) => x.id === id);
  return c || { id, emoji: '✨', label: id || 'Other' };
}
function momentTitle(m) { return (m.judge && m.judge.title) || m.auto_title || `Moment at ${fmt(m.peak)}`; }
function momentHook(m) { return (m.judge && m.judge.hook_text) || m.auto_hook || ''; }

function visibleMoments() {
  const ms = (S.data && S.data.moments) || [];
  return ms.filter((m) => (S.showHidden || !m.hidden) && (S.filter === 'all' || m.category === S.filter));
}

function renderMoments(force) {
  const ms = S.data.moments || [];
  const sig = JSON.stringify([S.filter, S.showHidden, S.selected, ms.map((m) => [m.id, m.score, m.start, m.end, !!m.judge, m.feedback, m.hidden, m.novelty, m.first_seen, m.judge_error, m.category])]);
  if (!force && sig === S.sigMoments) return;
  S.sigMoments = sig;
  const cats = {};
  ms.forEach((m) => { cats[m.category] = (cats[m.category] || 0) + 1; });
  $('#mfilters').innerHTML = [`<button class="tab ${S.filter === 'all' ? 'active' : ''}" data-filter="all">All ${ms.length}</button>`,
    ...Object.entries(cats).map(([c, n]) => `<button class="tab ${S.filter === c ? 'active' : ''}" data-filter="${esc(c)}">${catInfo(c).emoji} ${esc(catInfo(c).label)} ${n}</button>`)].join('');
  const vis = visibleMoments();
  $('#mcount').textContent = ms.length ? `${vis.length} shown` : '';
  const job = S.data.project.job || {};
  const busy = ['queued', 'running'].includes(job.status);
  const fresh = [];
  $('#mlist').innerHTML = vis.length ? vis.map((m, i) => {
    const cls = enterClass('m' + S.pid + m.id);
    if (cls) fresh.push(m.id);
    return momentCard(m, i, cls);
  }).join('') : `<div class="empty">${busy ? 'Analyzing… the best moments will appear here.' : 'No moments to show.'}</div>`;
  fresh.forEach((id) => {
    const m = ms.find((x) => x.id === id);
    countUp($(`.moment[data-mid="${CSS.escape(id)}"] .score`), Math.round(m.score));
  });
}

function momentCard(m, i, cls) {
  const j = m.judge || null;
  const cat = catInfo(m.category);
  const chips = (m.why || []).map((w) => `<span class="chip">${esc(w)}</span>`).join('');
  const flags = [];
  if (m.first_seen) flags.push('<span class="flag good">🆕 first seen</span>');
  if (j && j.spoiler) flags.push('<span class="flag warn">⚠ spoiler</span>');
  if (j && j.graphic_violence_in_opening) flags.push('<span class="flag warn" title="YouTube won\'t run ads if graphic violence is in the first 7 seconds">⚠ violent opening</span>');
  if (j && j.keep === false) flags.push('<span class="flag bad">AI: weak clip</span>');
  if (m.judge_error) flags.push(`<span class="flag bad" title="${esc(m.judge_error)}">AI error</span>`);
  if (m.hidden) flags.push('<span class="flag">hidden</span>');
  const hook = momentHook(m);
  return `<div class="moment ${cls} ${S.selected === m.id ? 'sel' : ''} ${m.hidden ? 'dim' : ''}" style="--i:${Math.min(i, 10)}" data-mid="${esc(m.id)}">
    <div class="mtop"><span class="rank">#${m.rank}</span><span class="cat">${cat.emoji} ${esc(cat.label)}</span><span class="score" title="Overall score (0–100)">${cls ? 0 : Math.round(m.score)}</span></div>
    <div class="mtitle">${esc(momentTitle(m))}</div>
    <div class="small muted">${fmt(m.start)} → ${fmt(m.end)} · ${Math.round(m.end - m.start)}s${j ? ` · AI ${j.virality}/100` : ''}</div>
    ${hook ? `<div class="hook">“${esc(hook)}”${j ? '' : ' <span class="tiny muted">— hook idea</span>'}</div>` : ''}
    <div class="chips">${chips}${flags.join('')}</div>
    ${j && j.why ? `<div class="why small muted">${esc(j.why)}</div>` : (m.snippet ? `<div class="why small muted">“${esc(m.snippet.slice(0, 150))}…”</div>` : '')}
    <div class="mact">
      <button class="btn sm" data-act="play">▶ Preview</button>
      <button class="btn sm primary" data-act="clip">✂ Make clip</button>
      <button class="btn sm ghost ${m.feedback === 'up' ? 'on' : ''}" data-act="up" title="Good pick">👍</button>
      <button class="btn sm ghost ${m.feedback === 'down' ? 'on' : ''}" data-act="down" title="Bad pick">👎</button>
    </div>
  </div>`;
}

function onMomentClick(e) {
  const card = e.target.closest('.moment');
  if (!card) return;
  const m = (S.data.moments || []).find((x) => x.id === card.dataset.mid);
  if (!m) return;
  const actEl = e.target.closest('[data-act]');
  const act = actEl && actEl.dataset.act;
  if (act === 'clip') return openEditor(m, null);
  if (act === 'up' || act === 'down') return vote(m, act);
  selectMoment(m.id, true);
}

async function vote(m, v) {
  try {
    const r = await POST(`/api/projects/${encodeURIComponent(S.pid)}/moments/${encodeURIComponent(m.id)}/feedback`, { vote: m.feedback === v ? null : v });
    S.data.moments = r.moments;
    renderMoments(true);
    drawChart();
  } catch (err) {
    toast(err.message, 'error');
  }
}

function selectMoment(id, playIt) {
  S.selected = id;
  renderMoments(true);
  drawChart();
  const m = S.data.moments.find((x) => x.id === id);
  if (m && playIt) play(m.start, m.end);
  const el = $(`.moment[data-mid="${CSS.escape(id)}"]`);
  if (el) el.scrollIntoView({ block: 'nearest', behavior: REDUCED ? 'auto' : 'smooth' });
}

function showPoster() {
  const src = S.data.project.source || {};
  const top = (S.data.moments || []).find((m) => !m.hidden);
  const thumb = src.thumbnail || (src.youtube_id ? `https://i.ytimg.com/vi/${src.youtube_id}/hqdefault.jpg` : '');
  if (!thumb || !$('#player')) return;
  $('#player').innerHTML = `<img src="${esc(thumb)}" alt="">${top ? '<button class="btn primary playbig" id="playTop">▶ Play the top moment</button>' : ''}`;
  if (top) $('#playTop').addEventListener('click', () => selectMoment(top.id, true));
}

function play(t0, t1, target = '#player') {
  const el = $(target);
  if (!el || !S.data) return;
  const src = S.data.project.source || {};
  const s = Math.max(0, Math.floor(t0));
  const e = t1 ? Math.ceil(t1) : null;
  if (src.youtube_id) {
    el.innerHTML = `<iframe src="https://www.youtube-nocookie.com/embed/${encodeURIComponent(src.youtube_id)}?start=${s}${e ? `&end=${e}` : ''}&autoplay=1&rel=0&modestbranding=1" allow="autoplay; encrypted-media; picture-in-picture; fullscreen" allowfullscreen></iframe>`;
  } else if (src.kind === 'local') {
    el.innerHTML = `<video controls autoplay src="/api/projects/${encodeURIComponent(S.pid)}/source#t=${s}${e ? ',' + e : ''}"></video>`;
  } else {
    el.innerHTML = `<div class="muted">No embedded preview — <a target="_blank" rel="noopener" href="${esc(src.url)}">open the stream</a> at ${fmt(s)}.</div>`;
  }
  if (target === '#player') $('#playerInfo').textContent = `Playing ${fmt(s)}${e ? ' → ' + fmt(e) : ''}`;
}

// ----------------------------------------------------------------------------- hype chart (animated draw-in)
async function loadChart() {
  try { S.chart = await GET(`/api/projects/${encodeURIComponent(S.pid)}/chart`); } catch (_) { S.chart = null; }
  if (S.chart && S.chart.lanes && !S.chartAnim && !REDUCED) {
    const t0 = performance.now();
    const step = (t) => {
      S.chartAnim = Math.min(1, (t - t0) / 900);
      drawChart();
      if (S.chartAnim < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  } else {
    S.chartAnim = 1;
    drawChart();
  }
}

function niceStep(dur, w) {
  const target = dur / Math.max(2, Math.floor(w / 90));
  return [10, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200].find((s) => s >= target) || 7200;
}

function drawChart() {
  const c = $('#chart');
  if (!c) return;
  const empty = $('#chartEmpty');
  if (!S.chart || !S.chart.lanes || !S.chart.lanes.length) {
    c.style.display = 'none';
    if (empty) empty.textContent = 'The timeline appears once the signals have been measured.';
    return;
  }
  c.style.display = 'block';
  if (empty) empty.textContent = '';
  const dpr = window.devicePixelRatio || 1;
  const W = c.clientWidth || c.parentElement.clientWidth;
  const lanes = S.chart.lanes;
  const hypeH = 72, laneH = 22, gap = 3, axisH = 18;
  const H = hypeH + (lanes.length - 1) * (laneH + gap) + axisH + 4;
  c.width = Math.round(W * dpr);
  c.height = Math.round(H * dpr);
  c.style.height = H + 'px';
  const ctx = c.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);
  const dur = S.chart.duration || 1;
  const X = (t) => (t / dur) * W;
  const reveal = (S.chartAnim || 1);
  const ease = 1 - Math.pow(1 - reveal, 3);
  for (const m of visibleMoments()) {
    const x0 = X(m.start), x1 = Math.max(x0 + 2, X(m.end));
    ctx.fillStyle = m.id === S.selected ? 'rgba(255,107,214,0.30)' : 'rgba(155,140,255,0.16)';
    ctx.fillRect(x0, 0, x1 - x0, H - axisH);
    ctx.fillStyle = m.id === S.selected ? '#ff6bd6' : '#c9c0ff';
    ctx.font = '700 10px Segoe UI';
    ctx.fillText('#' + m.rank, x0 + 2, 10);
  }
  ctx.save();
  ctx.beginPath();
  ctx.rect(0, 0, W * ease, H);
  ctx.clip();
  let y = 0;
  lanes.forEach((lane, i) => {
    const h = i === 0 ? hypeH : laneH;
    const vals = lane.values, n = vals.length, col = LANE_COLORS[lane.key] || '#aaaaaa';
    ctx.beginPath();
    ctx.moveTo(0, y + h);
    for (let k = 0; k < n; k++) ctx.lineTo((k / Math.max(1, n - 1)) * W, y + h - vals[k] * (h - 2) * (0.4 + 0.6 * ease));
    ctx.lineTo(W, y + h);
    ctx.closePath();
    if (i === 0) {
      const g = ctx.createLinearGradient(0, y, 0, y + h);
      g.addColorStop(0, col + 'ee');
      g.addColorStop(1, col + '10');
      ctx.fillStyle = g;
    } else {
      ctx.fillStyle = col + '99';
    }
    ctx.fill();
    y += h + gap;
  });
  ctx.restore();
  y = 0;
  lanes.forEach((lane, i) => {
    ctx.fillStyle = '#efedffcc';
    ctx.font = i === 0 ? '700 12px Segoe UI' : '11px Segoe UI';
    ctx.fillText(lane.label, 6, y + (i === 0 ? 24 : 14));
    y += (i === 0 ? hypeH : laneH) + gap;
  });
  ctx.fillStyle = '#a39fc9';
  ctx.font = '10.5px Segoe UI';
  const step = niceStep(dur, W);
  for (let t = 0; t <= dur; t += step) {
    const x = X(t);
    ctx.fillRect(x, H - axisH, 1, 4);
    ctx.fillText(fmt(t), Math.min(x + 2, W - 36), H - 3);
  }
}

function momentAt(t) { return visibleMoments().find((m) => t >= m.start && t <= m.end); }

function bindChart() {
  const c = $('#chart'), tip = $('#chartTip');
  c.addEventListener('mousemove', (e) => {
    if (!S.chart || !S.chart.lanes) return;
    const r = c.getBoundingClientRect();
    const x = e.clientX - r.left;
    const t = (x / r.width) * S.chart.duration;
    const n = S.chart.lanes[0].values.length;
    const idx = Math.min(n - 1, Math.max(0, Math.floor((t / S.chart.duration) * n)));
    const m = momentAt(t);
    tip.innerHTML = `<b>${fmt(t)}</b>${m ? ` · moment #${m.rank}` : ''}<br>` +
      S.chart.lanes.map((l) => `<span style="color:${LANE_COLORS[l.key] || '#aaa'}">■</span> ${esc(l.label)}: ${Math.round(l.values[idx] * 100)}`).join('<br>');
    tip.classList.remove('hidden');
    tip.style.left = Math.max(0, Math.min(x + 14, r.width - 190)) + 'px';
    tip.style.top = '6px';
  });
  c.addEventListener('mouseleave', () => tip.classList.add('hidden'));
  c.addEventListener('click', (e) => {
    if (!S.chart) return;
    const r = c.getBoundingClientRect();
    const t = ((e.clientX - r.left) / r.width) * S.chart.duration;
    const m = momentAt(t);
    if (m) selectMoment(m.id, true);
    else play(Math.max(0, t - 3));
  });
}

// ----------------------------------------------------------------------------- clips
function clipSig(c) {
  const j = c.job || {};
  return [j.status, j.stage, Math.round((j.progress || 0) * 40), j.error, c.outputs && c.outputs.video, c.title].join('|');
}

function renderClips() {
  const el = $('#clist');
  const clips = S.data.clips || [];
  if (!clips.length) {
    setHTML(el, '<div class="empty" style="grid-column:1/-1">No clips yet — click <b>✂ Make clip</b> on a moment.</div>');
    return;
  }
  if (el.querySelector('.empty')) { el.innerHTML = ''; el._html = null; }
  const seen = new Set();
  clips.forEach((c, i) => {
    seen.add(c.id);
    let node = el.querySelector(`[data-cid="${CSS.escape(c.id)}"]`);
    if (!node) {
      node = document.createElement('div');
      node.className = `card clip ${enterClass('c' + c.id)}`;
      node.dataset.cid = c.id;
      el.insertBefore(node, el.children[i] || null);
    }
    const sig = clipSig(c);
    if (node.dataset.sig !== sig) {
      node.innerHTML = clipCard(c);
      node.dataset.sig = sig;
    }
  });
  Array.from(el.children).forEach((n) => { if (n.dataset.cid && !seen.has(n.dataset.cid)) n.remove(); });
}

function fileName(c) {
  return (c.title || 'januzz-clip').replace(/[^\w\- ]+/g, '').trim().replace(/\s+/g, '_').slice(0, 60) || 'januzz-clip';
}

function clipCard(c) {
  const j = c.job || {};
  const out = c.outputs;
  const running = ['queued', 'running'].includes(j.status);
  const m = (S.data.moments || []).find((x) => x.id === c.moment_id);
  let body = '';
  if (running) {
    body = `<div class="status"><span class="dot running"></span><b class="small">${esc(STAGES[j.stage] || j.stage || 'Working')}</b></div>
      <div class="small muted">${esc(j.message || '')}</div><div class="bar"><i style="width:${Math.round((j.progress || 0) * 100)}%"></i></div>`;
  } else if (j.status === 'error') {
    body = `<div class="err small">${esc(j.error || 'Render failed')}</div>`;
  } else if (j.status === 'cancelled') {
    body = '<div class="small muted">Stopped.</div>';
  }
  if (out && out.video && !running) {
    body = `<video controls preload="metadata" ${out.thumb ? `poster="${esc(out.thumb)}"` : ''} src="${esc(out.video)}"></video>` + (j.status === 'error' ? body : '');
  }
  const acts = running
    ? '<button class="btn sm danger" data-act="cancel">■ Stop</button>'
    : `${out && out.video ? `<a class="btn sm primary" href="${esc(out.video)}" download="${esc(fileName(c))}.mp4">⬇ MP4</a>` : ''}
       <button class="btn sm" data-act="edit">✨ Fine-tune</button>
       ${out && out.thumb ? `<a class="btn sm" href="${esc(out.thumb)}" download="${esc(fileName(c))}.jpg">Thumbnail</a>` : ''}
       ${out && out.post ? `<a class="btn sm" href="${esc(out.post)}" target="_blank" rel="noopener">Post text</a>` : ''}
       <button class="btn sm danger" data-act="delete">Delete</button>`;
  const info = out ? ` · ${esc(out.size)} ${out.fps ? out.fps + 'fps' : ''} · ${esc(out.quality || '')} · source ${esc(out.source_size || '')}` : '';
  return `<div class="ctitle">${esc(c.title || (m ? momentTitle(m) : 'Clip'))}</div>
    <div class="tiny muted">${fmt(c.start)} → ${fmt(c.end)} · ${Math.round(c.end - c.start)}s · ${esc((c.edit && c.edit.layout) || '')}${info}</div>
    ${c.needs_rerender && !running ? '<div class="notice tiny">Old captions were in the wrong language — Fine-tune → Re-render to fix this video.</div>' : ''}
    ${body}<div class="cacts">${acts}</div>`;
}

async function onClipClick(e) {
  const node = e.target.closest('[data-cid]');
  const actEl = e.target.closest('[data-act]');
  if (!node || !actEl) return;
  const c = (S.data.clips || []).find((x) => x.id === node.dataset.cid);
  if (!c) return;
  const base = `/api/projects/${encodeURIComponent(S.pid)}/clips/${encodeURIComponent(c.id)}`;
  try {
    if (actEl.dataset.act === 'edit') return openEditor((S.data.moments || []).find((x) => x.id === c.moment_id) || null, c);
    if (actEl.dataset.act === 'cancel') { await POST(`${base}/cancel`); toast('Stopping…'); }
    if (actEl.dataset.act === 'delete') {
      if (!confirm('Delete this clip?')) return;
      await DEL(base);
      toast('Clip deleted.', 'ok');
    }
    refreshProject();
  } catch (err) {
    toast(err.message, 'error');
  }
}

// ----------------------------------------------------------------------------- clip editor
const ED_TABS = [['trim', '✂ Trim'], ['layout', '⬒ Layout'], ['captions', '💬 Captions'], ['text', 'Aa Text'],
  ['look', '🎨 Look'], ['audio', '🔊 Audio'], ['export', '⬇ Export']];

function openEditor(m, clip) {
  const o = S.options, p = S.data.project;
  const edit = deepMerge(structuredClone(o.default_edit), clip ? clip.edit : {});
  if (!clip) {
    edit.hook.text = momentHook(m).toUpperCase();
    if (p.options && p.options.credit) edit.credit = p.options.credit;
    edit.voiceover.text = (m.judge && m.judge.voiceover_line) || '';
    if (p.facecam) { edit.facecam = p.facecam; edit.layout = 'split'; }
  }
  const start = clip ? clip.start : m.start;
  const end = clip ? clip.end : m.end;
  S.fmts = {};
  S.ed = { m, clip, edit, start, end, title: clip ? (clip.title || '') : momentTitle(m), frameT: m ? m.peak : (start + end) / 2,
    drag: null, dragging: false, tab: 'trim', caps: null, capsChanged: false };
  renderEditor();
}

function nudges(which) {
  return [-5, -1, -0.5, 0.5, 1, 5].map((d) => `<button type="button" class="btn sm" data-nudge="${which}:${d}">${d > 0 ? '+' : ''}${d}s</button>`).join('');
}

function renderEditor() {
  const o = S.options, ed = S.ed, e = ed.edit;
  const t = Object.assign({}, o.themes[e.theme] || o.themes.januzz, e.colors || {});
  const m = ed.m;
  const rendered = ed.clip && ed.clip.outputs && ed.clip.outputs.source;
  const pct = (v) => `${Math.round(v * 100)}%`;
  const sec = (v) => `${Number(v).toFixed(1)}s`;
  const signed = (v) => (v > 0 ? '+' : '') + Number(v).toFixed(2);
  $('#modal').innerHTML = `<div class="modal-card">
    <div class="mtitlebar"><h3>${ed.clip ? '✨ Fine-tune clip' : '✂ Make a clip'}</h3>
      <span class="small muted">${m ? `Moment #${m.rank} · peak at ${fmt(m.peak)}` : ''}</span>
      <button class="btn sm x" data-ed="close">✕ Close</button></div>
    <div class="editor">
      <div>
        <div class="framewrap"><img id="e_frame" alt=""><canvas id="e_box"></canvas><div class="loading" id="e_load">Loading a frame…</div></div>
        <div class="row" style="margin-top:8px">
          <button class="btn sm" data-ed="fprev">◀ −5s</button><button class="btn sm" data-ed="fnext">+5s ▶</button>
          <div class="grow"></div>
          <button class="btn sm" data-ed="detect">🔍 Find facecam</button><button class="btn sm" data-ed="clearbox">Clear box</button>
        </div>
        <div class="tiny muted" style="margin-top:6px">Split layout: drag <b>inside</b> the box to move it, a <b>corner</b> to resize, or anywhere else to draw a new box. Keep the box tight around the webcam for the sharpest result.</div>
        <div class="previewrow">
          <div id="e_mock" class="mock"></div>
          <div class="srcplayer">
            ${rendered ? `<div class="small muted" style="margin-bottom:6px">HD section — scrub to the exact frame, then use the Trim tab buttons</div>
              <video id="e_src" controls preload="metadata" src="${esc(ed.clip.outputs.source)}"></video>`
              : '<div class="small muted">Live preview of your layout on the left. After the first render, the HD section appears here for frame-exact trimming.</div><div id="e_prev" class="player-frame hidden" style="margin-top:10px"></div>'}
          </div>
        </div>
      </div>
      <div>
        <div class="edtabs">${ED_TABS.map(([k, l]) => `<button class="edtab ${ed.tab === k ? 'on' : ''}" data-tab="${k}">${l}</button>`).join('')}</div>

        <div class="edpane ${ed.tab === 'trim' ? 'on' : ''}" data-pane="trim">
          <fieldset><legend>Start & end</legend>
            <div class="edtime">
              <label>Start <input id="e_start" type="text" value="${fmtExact(ed.start)}"><div class="nudge">${nudges('start')}</div></label>
              <label>End <input id="e_end" type="text" value="${fmtExact(ed.end)}"><div class="nudge">${nudges('end')}</div></label>
            </div>
            <div class="small muted" id="e_len" style="margin-top:8px"></div>
            ${rendered ? `<div class="row" style="margin-top:10px"><button class="btn sm" data-ed="setstart">⇤ Set start at playhead</button><button class="btn sm" data-ed="setend">Set end at playhead ⇥</button></div>
              <div class="tiny muted" style="margin-top:6px">Use the HD player on the left to find the exact frame. To go <i>beyond</i> the current section, use the ± buttons.</div>`
              : '<div class="row" style="margin-top:10px"><button class="btn sm" data-ed="preview">▶ Preview this range</button></div>'}
          </fieldset>
          <fieldset><legend>Fades</legend><div class="grid2">
            ${slider('e_fin', 'Fade in', e.fade.in, 0, 2, 0.1, sec)}${slider('e_fout', 'Fade out', e.fade.out, 0, 2, 0.1, sec)}</div></fieldset>
        </div>

        <div class="edpane ${ed.tab === 'layout' ? 'on' : ''}" data-pane="layout">
          <fieldset><legend>Layout</legend>
            <div class="layouts">${Object.entries(o.layouts).map(([k, d]) => `<div class="lay ${e.layout === k ? 'on' : ''}" data-layout="${k}" title="${esc(d)}"><span class="ico">${LAYOUT_ICONS[k] || '▣'}</span>${LAYOUT_NAMES[k] || k}</div>`).join('')}</div>
            <div class="small muted" id="e_laydesc" style="margin-top:6px">${esc(o.layouts[e.layout] || '')}</div>
          </fieldset>
          <fieldset><legend>Gameplay</legend><div class="grid2">
            ${slider('e_zoom', 'Zoom', e.zoom, 1, 2, 0.05, (v) => v.toFixed(2) + '×')}
            ${slider('e_focus', 'Follow left ↔ right', e.focus_x, 0, 1, 0.01, pct)}
            ${slider('e_blur', 'Background blur (Blur layout)', e.blur_strength, 0, 3, 0.1, (v) => v.toFixed(1))}</div></fieldset>
          <fieldset><legend>Streamer webcam (Split layout)</legend>
            ${slider('e_top', 'Webcam panel size', e.top_ratio, 0.25, 0.55, 0.01, pct)}
            <div class="small muted" style="margin:10px 0 6px">Webcam position</div>
            ${optgroup('campos', [['top', 'On top', 'webcam above gameplay'], ['bottom', 'At the bottom', 'gameplay above webcam']], e.facecam_position)}
            <div class="small muted" style="margin:10px 0 6px">Webcam clarity — cleans compression blocks and sharpens the enlarged webcam</div>
            ${optgroup('clarity', [[0, 'Off', 'plain enlarge'], [1, 'Normal', 'gentle clean-up'], [2, 'Strong', 'sharpest (default)']], e.facecam_clarity)}
          </fieldset>
        </div>

        <div class="edpane ${ed.tab === 'captions' ? 'on' : ''}" data-pane="captions">
          <fieldset><legend>Style</legend>
            <div class="row">${chk('e_cap', 'Show captions', e.captions.enabled)}${chk('e_upper', 'UPPERCASE', e.captions.uppercase)}</div>
            <div class="grid3" style="margin-top:8px">
              <label>Style <select id="e_cstyle">${Object.entries(o.caption_styles).map(([k, d]) => opt(k, k[0].toUpperCase() + k.slice(1), e.captions.style, d)).join('')}</select></label>
              <label>Words / line <select id="e_wpl">${[1, 2, 3, 4, 5].map((n) => opt(n, n, e.captions.words_per_line)).join('')}</select></label>
              <label>Position <select id="e_cpos">${['auto', 'top', 'middle', 'bottom'].map((v) => opt(v, v[0].toUpperCase() + v.slice(1), e.captions.position)).join('')}</select></label>
            </div>
            <div class="grid3" style="margin-top:10px">
              ${slider('e_cscale', 'Size', e.captions.scale, 0.6, 1.6, 0.05, pct)}
              ${slider('e_cy', 'Move up / down', e.captions.y, -20, 20, 1, (v) => (v > 0 ? '↑ ' : v < 0 ? '↓ ' : '') + Math.abs(v) + '%')}
              ${slider('e_coff', 'Timing (sync)', e.captions.offset, -2, 2, 0.05, (v) => signed(v) + 's')}
            </div>
            <label style="margin-top:8px">Words come from <select id="e_csrc">${opt('auto', 'Auto — Whisper in your caption language (Settings)', e.captions.source)}${opt('whisper', 'Whisper', e.captions.source)}${opt('youtube', 'YouTube captions', e.captions.source)}</select></label>
          </fieldset>
          <fieldset><legend>Caption text — fix any word <span class="tiny muted" id="e_capsrc"></span></legend>
            <div id="e_caplines" class="caplines"><div class="small muted">Loading…</div></div>
            <div class="row" style="margin-top:8px"><button class="btn sm" data-ed="capreload">↻ Reload</button><button class="btn sm" data-ed="capreset">Reset to automatic</button></div>
          </fieldset>
        </div>

        <div class="edpane ${ed.tab === 'text' ? 'on' : ''}" data-pane="text">
          <fieldset><legend>Hook — big text at the start</legend>
            <input id="e_hook" type="text" maxlength="80" value="${esc(e.hook.text)}" placeholder="e.g. HE DID NOT SEE THIS COMING">
            <div class="grid2" style="margin-top:10px">${slider('e_hookdur', 'Shows for', e.hook.duration, 1, 8, 0.5, sec)}${slider('e_hooksize', 'Size', e.hook.size, 0.6, 1.6, 0.05, pct)}</div>
            <div class="small muted" style="margin:10px 0 6px">Position</div>
            ${optgroup('hookpos', [['top', 'Top'], ['middle', 'Middle'], ['bottom', 'Bottom']], e.hook.position)}
          </fieldset>
          <fieldset><legend>Credit</legend>
            <input id="e_credit" type="text" value="${esc(e.credit)}">
            <div style="margin-top:8px">${optgroup('creditpos', [['top', 'Top'], ['bottom', 'Bottom'], ['off', 'Hidden']], e.credit_position)}</div>
          </fieldset>
          <fieldset><legend>End card — send viewers to the channel</legend>
            ${chk('e_outro', 'Show an end card', e.outro.enabled)}
            <input id="e_outrotext" type="text" style="margin-top:8px" value="${esc(e.outro.text)}">
            <div style="margin-top:8px">${slider('e_outrodur', 'Shows for (last seconds)', e.outro.duration, 1, 6, 0.5, sec)}</div>
          </fieldset>
          <fieldset><legend>Post title</legend><input id="e_title" type="text" maxlength="100" value="${esc(ed.title)}"></fieldset>
        </div>

        <div class="edpane ${ed.tab === 'look' ? 'on' : ''}" data-pane="look">
          <fieldset><legend>Theme</legend>
            <div class="grid2">
              <label>Theme <select id="e_theme">${Object.entries(o.themes).map(([k, th]) => opt(k, th.name, e.theme)).join('')}</select></label>
              <label>Font <select id="e_font">${opt('', 'Theme default', e.font)}${o.fonts.map((f) => opt(f, f, e.font)).join('')}</select></label>
            </div>
            <div class="swatches" id="e_swatches">${swatches(t)}</div>
            <div style="margin-top:8px">${chk('e_bar', 'Progress bar at the top', e.progress_bar)}</div>
          </fieldset>
          <fieldset><legend>Colour & detail</legend><div class="grid2">
            ${slider('e_bright', 'Brightness', e.adjust.brightness, -0.3, 0.3, 0.01, signed)}
            ${slider('e_contrast', 'Contrast', e.adjust.contrast, 0.6, 1.6, 0.01, pct)}
            ${slider('e_sat', 'Saturation', e.adjust.saturation, 0, 2, 0.01, pct)}
            ${slider('e_sharp', 'Gameplay sharpness', e.adjust.sharpness, 0, 1, 0.05, pct)}</div>
            <div style="margin-top:8px">${chk('e_vig', 'Vignette (darker edges)', e.adjust.vignette)}</div>
          </fieldset>
        </div>

        <div class="edpane ${ed.tab === 'audio' ? 'on' : ''}" data-pane="audio">
          <fieldset><legend>Stream audio</legend>
            ${slider('e_gvol', 'Stream volume', e.audio.game_volume, 0, 2, 0.05, pct)}
            <div style="margin-top:8px">${chk('e_loud', 'Even out loudness (−14 LUFS, the platform standard)', e.loudnorm)}</div>
          </fieldset>
          <fieldset><legend>Voice-over (optional)</legend>
            ${chk('e_vo', 'Add a narrator voice (stream audio ducks under it)', e.voiceover.enabled)}
            <label style="margin-top:8px">What the narrator says <textarea id="e_votext" rows="2">${esc(e.voiceover.text)}</textarea></label>
            <div class="grid2" style="margin-top:8px">
              <label>Engine <select id="e_voeng">${opt('', 'Settings default', e.voiceover.engine)}${opt('edge', 'Edge (free)', e.voiceover.engine)}${opt('elevenlabs', 'ElevenLabs', e.voiceover.engine)}${opt('windows', 'Windows (offline)', e.voiceover.engine)}</select></label>
              <label>Voice <select id="e_vovoice"></select></label>
            </div>
            <div class="grid3" style="margin-top:8px">
              ${slider('e_vostart', 'Starts at', e.voiceover.start, 0, 10, 0.1, sec)}
              ${slider('e_vovol', 'Voice volume', e.voiceover.volume, 0.2, 2, 0.05, pct)}
              <label>Lower stream audio <select id="e_voduck">${opt('low', 'A little', e.voiceover.duck)}${opt('medium', 'Medium', e.voiceover.duck)}${opt('high', 'A lot', e.voiceover.duck)}</select></label>
            </div>
          </fieldset>
        </div>

        <div class="edpane ${ed.tab === 'export' ? 'on' : ''}" data-pane="export">
          <fieldset><legend>Quality</legend>
            ${optgroup('quality', [['standard', 'Standard', 'smaller files'], ['high', 'High', 'great for all platforms'], ['max', 'Maximum', 'best picture, biggest file']], e.quality)}
            <div class="grid3" style="margin-top:12px">
              <label>Resolution <select id="e_res">${opt(720, '720p (fast)', e.resolution)}${opt(1080, '1080p (standard)', e.resolution)}${opt(1440, '1440p (sharper on YouTube)', e.resolution)}${opt(2160, '4K / 2160p', e.resolution)}</select></label>
              <label>Frame rate <select id="e_fps">${opt(30, '30 fps (fast, default)', e.fps)}${opt(60, '60 fps (smoother, ~2× slower)', e.fps)}</select></label>
              <label>Shape <select id="e_format">${o.formats.map((f) => opt(f, FORMAT_NAMES[f] || f, e.format)).join('')}</select></label>
            </div>
            <div class="tiny muted" style="margin-top:10px">Tip: <b>Maximum + 1440p</b> looks best on YouTube Shorts — YouTube gives higher-resolution uploads a better quality stream.
              The HD section is always taken at the best resolution the stream has and kept near-lossless until the final export.</div>
          </fieldset>
        </div>

        <div class="ed-actions"><button class="btn primary big" data-ed="render">🎬 ${ed.clip ? 'Re-render clip' : 'Render clip'}</button>
          <span class="small muted">Renders in the background — keep working meanwhile.</span></div>
      </div>
    </div></div>`;
  $('#modal').classList.remove('hidden', 'closing');
  bindEditor();
  fillVoices();
  loadFrame();
  updateLength();
  updateMock();
  loadCaptionLines(false);
}

function swatches(t) {
  return ['primary', 'text', 'outline', 'bg_top', 'bg_bottom'].map((k) =>
    `<label class="swatch"><input type="color" data-color="${k}" value="${esc(t[k])}">${SWATCH_NAMES[k]}</label>`).join('') +
    '<button type="button" class="btn sm ghost" data-ed="resetcolors">Reset colours</button>';
}

async function fillVoices() {
  const sel = $('#e_vovoice');
  if (!sel) return;
  const eng = $('#e_voeng').value || (S.settings && S.settings.tts_engine) || 'edge';
  const cur = S.ed.edit.voiceover.voice || '';
  let html = opt('', 'Settings default', cur);
  if (eng === 'edge') html += S.options.edge_voices.map(([id, label]) => opt(id, label, cur)).join('');
  if (eng === 'windows') {
    if (!S.winVoices) { try { S.winVoices = (await GET('/api/voices/windows')).voices; } catch (_) { S.winVoices = []; } }
    html += S.winVoices.map((v) => opt(v, v, cur)).join('');
  }
  sel.innerHTML = html;
}

// caption text editor ----------------------------------------------------------
function groupLines(words) {
  const lines = [];
  let cur = [];
  for (const w of words) {
    if (cur.length && (cur.length >= 6 || w[0] - cur[cur.length - 1][1] > 0.8 || /[.!?]$/.test(cur[cur.length - 1][2]))) { lines.push(cur); cur = []; }
    cur.push(w);
  }
  if (cur.length) lines.push(cur);
  return lines.map((ws) => ({ s: ws[0][0], e: ws[ws.length - 1][1], words: ws, text: ws.map((w) => w[2]).join(' ') }));
}

async function loadCaptionLines(force) {
  const box = $('#e_caplines');
  if (!box || !S.ed) return;
  if (S.ed.caps && !force) return renderCaptionLines();
  box.innerHTML = '<div class="skel" style="height:34px"></div><div class="skel" style="height:34px"></div>';
  readEditor();
  const ed = S.ed;
  try {
    const url = ed.clip
      ? `/api/projects/${encodeURIComponent(S.pid)}/clips/${encodeURIComponent(ed.clip.id)}/words`
      : `/api/projects/${encodeURIComponent(S.pid)}/words?start=${ed.start}&end=${ed.end}`;
    const r = await GET(url);
    if (!S.ed) return;
    ed.caps = groupLines(r.words || []);
    ed.capsSource = r.source;
    ed.capsChanged = false;
    renderCaptionLines();
  } catch (e) {
    box.innerHTML = `<div class="err small">${esc(e.message)}</div>`;
  }
}

function renderCaptionLines() {
  const ed = S.ed, box = $('#e_caplines');
  if (!box) return;
  $('#e_capsrc').textContent = ed.capsSource ? `(from ${ed.capsSource})` : '';
  if (!ed.caps || !ed.caps.length) {
    box.innerHTML = '<div class="small muted">No caption words yet. Whisper writes them during the first render — render once, then come back here to fix any word.</div>';
    return;
  }
  box.innerHTML = ed.caps.map((l, i) => `<div class="capline"><span>${fmtExact(l.s - ed.start)}</span>
    <input type="text" data-cap="${i}" value="${esc(l.edited ?? l.text)}" class="${l.edited != null && l.edited !== l.text ? 'changed' : ''}"></div>`).join('');
}

function captionOverride() {
  const ed = S.ed;
  if (!ed.caps || !ed.caps.length) return ed.edit.words_override || null;
  if (!ed.capsChanged && !ed.edit.words_override) return null;
  const out = [];
  for (const l of ed.caps) {
    const text = (l.edited ?? l.text).trim();
    if (l.edited == null || text === l.text) { out.push(...l.words); continue; }
    const parts = text.split(/\s+/).filter(Boolean);
    const step = (l.e - l.s) / Math.max(1, parts.length);
    parts.forEach((p, k) => out.push([+(l.s + k * step).toFixed(3), +(l.s + (k + 1) * step).toFixed(3), p]));
  }
  return out;
}

// editor events -------------------------------------------------------------------
function bindEditor() {
  const modal = $('#modal');
  modal.onclick = async (ev) => {
    if (ev.target === modal) return closeModal();
    const b = ev.target.closest('[data-ed]');
    const tab = ev.target.closest('[data-tab]');
    const nudge = ev.target.closest('[data-nudge]');
    const lay = ev.target.closest('[data-layout]');
    const optEl = ev.target.closest('.opt');
    if (tab) {
      S.ed.tab = tab.dataset.tab;
      $$('.edtab', modal).forEach((x) => x.classList.toggle('on', x === tab));
      $$('.edpane', modal).forEach((p) => p.classList.toggle('on', p.dataset.pane === S.ed.tab));
      updateMock();
      return;
    }
    if (optEl) {
      const grp = optEl.parentElement;
      $$('.opt', grp).forEach((x) => x.classList.toggle('on', x === optEl));
      updateMock();
      return;
    }
    if (nudge) {
      const [which, d] = nudge.dataset.nudge.split(':');
      const inp = $(which === 'start' ? '#e_start' : '#e_end');
      const v = parseTime(inp.value);
      inp.value = fmtExact(Math.max(0, (Number.isNaN(v) ? 0 : v) + Number(d)));
      updateLength();
      if (which === 'start') { S.ed.frameT = parseTime(inp.value) + 1; loadFrame(); }
      return;
    }
    if (lay) {
      S.ed.edit.layout = lay.dataset.layout;
      $$('.lay', modal).forEach((x) => x.classList.toggle('on', x === lay));
      $('#e_laydesc').textContent = S.options.layouts[S.ed.edit.layout] || '';
      if (S.ed.edit.layout === 'split' && !S.ed.edit.facecam) toast('Draw a box around the webcam on the picture (or press Find facecam).');
      updateMock();
      return;
    }
    if (!b) return;
    const act = b.dataset.ed;
    const srcV = $('#e_src');
    if (act === 'close') return closeModal();
    if (act === 'fprev' || act === 'fnext') { S.ed.frameT = Math.max(0, S.ed.frameT + (act === 'fnext' ? 5 : -5)); return loadFrame(); }
    if (act === 'clearbox') { S.ed.edit.facecam = null; drawBox(); updateMock(); return; }
    if (act === 'resetcolors') { S.ed.edit.colors = {}; refreshSwatches(); updateMock(); return; }
    if ((act === 'setstart' || act === 'setend') && srcV) {
      const abs = S.ed.clip.start + srcV.currentTime;
      $(act === 'setstart' ? '#e_start' : '#e_end').value = fmtExact(abs);
      updateLength();
      toast(`${act === 'setstart' ? 'Start' : 'End'} set to ${fmtExact(abs)}`, 'ok', 2500);
      return;
    }
    if (act === 'capreload') return loadCaptionLines(true);
    if (act === 'capreset') {
      S.ed.edit.words_override = null;
      S.ed.caps = null;
      S.ed.capsChanged = false;
      $('#e_caplines').innerHTML = '<div class="small muted">Captions will be made automatically on the next render.</div>';
      return;
    }
    if (act === 'preview') {
      readEditor();
      const pv = $('#e_prev');
      if (pv) { pv.classList.remove('hidden'); play(S.ed.start, S.ed.end, '#e_prev'); }
      return;
    }
    if (act === 'detect') {
      b.disabled = true;
      b.textContent = '🔍 Looking…';
      try {
        const r = await POST(`/api/projects/${encodeURIComponent(S.pid)}/facecam`);
        if (r.box) {
          S.ed.edit.facecam = r.box;
          S.ed.edit.layout = 'split';
          $$('.lay', modal).forEach((x) => x.classList.toggle('on', x.dataset.layout === 'split'));
          drawBox();
          updateMock();
          toast('Webcam found — adjust the box if needed.', 'ok');
        } else {
          toast('No webcam found — draw the box by hand.', 'error');
        }
      } catch (err) {
        toast(err.message, 'error');
      } finally {
        b.disabled = false;
        b.textContent = '🔍 Find facecam';
      }
      return;
    }
    if (act === 'render') return submitEditor(b);
  };
  modal.oninput = (ev) => {
    const c = ev.target.closest('[data-color]');
    if (c) S.ed.edit.colors = Object.assign({}, S.ed.edit.colors, { [c.dataset.color]: c.value });
    const cap = ev.target.closest('[data-cap]');
    if (cap) {
      const l = S.ed.caps[Number(cap.dataset.cap)];
      l.edited = cap.value;
      cap.classList.toggle('changed', cap.value.trim() !== l.text);
      S.ed.capsChanged = true;
      return;
    }
    if (ev.target.type === 'range' && S.fmts[ev.target.id]) {
      const v = $(`#${ev.target.id}_v`);
      if (v) v.textContent = S.fmts[ev.target.id](Number(ev.target.value));
    }
    if (ev.target.id === 'e_start' || ev.target.id === 'e_end') updateLength();
    updateMock();
  };
  modal.onchange = (ev) => {
    if (ev.target.id === 'e_theme') { S.ed.edit.theme = ev.target.value; S.ed.edit.colors = {}; refreshSwatches(); }
    if (ev.target.id === 'e_voeng') { S.ed.edit.voiceover.voice = ''; fillVoices(); }
    updateMock();
  };
  // facecam box: drag inside = move · corner = resize · elsewhere = draw a new box
  const cv = $('#e_box');
  const norm = (ev) => {
    const r = cv.getBoundingClientRect();
    return { x: Math.min(1, Math.max(0, (ev.clientX - r.left) / r.width)), y: Math.min(1, Math.max(0, (ev.clientY - r.top) / r.height)) };
  };
  const HANDLE = 12;
  const clamp01 = (v, max = 1) => Math.min(max, Math.max(0, v));
  const rectFrom = (a, b) => ({ x: Math.min(a.x, b.x), y: Math.min(a.y, b.y), w: Math.abs(b.x - a.x), h: Math.abs(b.y - a.y) });
  const hit = (ev) => {
    const bx = S.ed && S.ed.edit.facecam;
    if (!bx) return null;
    const r = cv.getBoundingClientRect();
    const x = ev.clientX - r.left, y = ev.clientY - r.top;
    const L = bx.x * r.width, T = bx.y * r.height, R = (bx.x + bx.w) * r.width, B = (bx.y + bx.h) * r.height;
    const corners = { nw: [L, T], ne: [R, T], sw: [L, B], se: [R, B] };
    for (const [k, [cx, cy]] of Object.entries(corners)) if (Math.abs(x - cx) <= HANDLE && Math.abs(y - cy) <= HANDLE) return k;
    return x >= L && x <= R && y >= T && y <= B ? 'move' : null;
  };
  let p0 = null, mode = null, orig = null;
  cv.onmousedown = (ev) => {
    ev.preventDefault();
    p0 = norm(ev);
    const h = hit(ev);
    orig = S.ed.edit.facecam ? Object.assign({}, S.ed.edit.facecam) : null;
    mode = h === 'move' ? 'move' : (h || 'draw');
    S.ed.dragging = true;
  };
  cv.onmousemove = (ev) => {
    if (!S.ed) return;
    if (!S.ed.dragging) {
      const h = hit(ev);
      cv.style.cursor = h === 'move' ? 'move' : (h === 'nw' || h === 'se') ? 'nwse-resize' : h ? 'nesw-resize' : 'crosshair';
      return;
    }
    const p1 = norm(ev);
    if (mode === 'draw' || !orig) S.ed.drag = rectFrom(p0, p1);
    else if (mode === 'move') S.ed.drag = { x: clamp01(orig.x + p1.x - p0.x, 1 - orig.w), y: clamp01(orig.y + p1.y - p0.y, 1 - orig.h), w: orig.w, h: orig.h };
    else S.ed.drag = rectFrom({ x: mode.includes('w') ? orig.x + orig.w : orig.x, y: mode.includes('n') ? orig.y + orig.h : orig.y }, p1);
    drawBox();
    updateMock();
  };
  window.onmouseup = () => {
    if (!S.ed || !S.ed.dragging) return;
    S.ed.dragging = false;
    const d = S.ed.drag;
    S.ed.drag = null;
    if (d && d.w > 0.03 && d.h > 0.03) {
      S.ed.edit.facecam = { x: +d.x.toFixed(4), y: +d.y.toFixed(4), w: +d.w.toFixed(4), h: +d.h.toFixed(4) };
      if (S.ed.edit.layout !== 'split') {
        S.ed.edit.layout = 'split';
        $$('.lay').forEach((x) => x.classList.toggle('on', x.dataset.layout === 'split'));
      }
    }
    drawBox();
    updateMock();
  };
}

function refreshSwatches() {
  const o = S.options, e = S.ed.edit;
  $('#e_swatches').innerHTML = swatches(Object.assign({}, o.themes[e.theme] || o.themes.januzz, e.colors || {}));
}

function loadFrame() {
  const img = $('#e_frame'), load = $('#e_load');
  if (!img) return;
  load.classList.remove('hidden');
  load.textContent = 'Loading a frame…';
  img.style.opacity = '0.4';
  img.onload = () => { load.classList.add('hidden'); img.style.opacity = '1'; drawBox(); updateMock(); };
  img.onerror = () => { load.textContent = "Couldn't load a frame (you can still render)."; };
  img.src = `/api/projects/${encodeURIComponent(S.pid)}/frame?t=${Math.round(S.ed.frameT * 10) / 10}`;
}

function drawBox() {
  const cv = $('#e_box');
  if (!cv || !S.ed) return;
  const r = cv.getBoundingClientRect();
  cv.width = Math.max(1, Math.round(r.width));
  cv.height = Math.max(1, Math.round(r.height));
  const ctx = cv.getContext('2d');
  ctx.clearRect(0, 0, cv.width, cv.height);
  const b = S.ed.drag || S.ed.edit.facecam;
  if (!b) return;
  const x = b.x * cv.width, y = b.y * cv.height, w = b.w * cv.width, h = b.h * cv.height;
  ctx.fillStyle = 'rgba(0,0,0,0.45)';
  ctx.fillRect(0, 0, cv.width, y);
  ctx.fillRect(0, y + h, cv.width, cv.height - y - h);
  ctx.fillRect(0, y, x, h);
  ctx.fillRect(x + w, y, cv.width - x - w, h);
  ctx.strokeStyle = '#5ee7ff';
  ctx.lineWidth = 2;
  ctx.setLineDash([6, 4]);
  ctx.strokeRect(x, y, w, h);
  ctx.setLineDash([]);
  ctx.fillStyle = '#5ee7ff';
  ctx.font = '700 12px Segoe UI';
  ctx.fillText('WEBCAM', x + 5, y + 15);
  for (const [cx, cy] of [[x, y], [x + w, y], [x, y + h], [x + w, y + h]]) {
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(cx - 5, cy - 5, 10, 10);
    ctx.strokeStyle = '#5ee7ff';
    ctx.strokeRect(cx - 5, cy - 5, 10, 10);
  }
}

function updateLength() {
  const s = parseTime($('#e_start').value), e = parseTime($('#e_end').value);
  const el = $('#e_len');
  if (Number.isNaN(s) || Number.isNaN(e)) { el.textContent = 'Use times like 1:23:45.5 or seconds.'; return; }
  const len = e - s;
  el.innerHTML = len >= 1 ? `Length: <b>${len.toFixed(1)}s</b>${len > 180 ? ' — longer than 3 min (too long for Shorts/Reels)' : ''}` : '<span style="color:var(--red)">End must be after start.</span>';
}

function readEditor() {
  const e = S.ed.edit;
  const val = (id) => $(id).value;
  const n = (id) => Number(val(id));
  S.ed.start = parseTime(val('#e_start'));
  S.ed.end = parseTime(val('#e_end'));
  S.ed.title = val('#e_title').trim();
  e.fade = { in: n('#e_fin'), out: n('#e_fout') };
  e.zoom = n('#e_zoom');
  e.focus_x = n('#e_focus');
  e.blur_strength = n('#e_blur');
  e.top_ratio = n('#e_top');
  e.facecam_position = groupVal('campos') || 'top';
  e.facecam_clarity = Number(groupVal('clarity') ?? 2);
  e.captions = {
    enabled: $('#e_cap').checked, uppercase: $('#e_upper').checked, style: val('#e_cstyle'), words_per_line: n('#e_wpl'),
    size: 'm', scale: n('#e_cscale'), y: n('#e_cy'), offset: n('#e_coff'), position: val('#e_cpos'), source: val('#e_csrc'),
  };
  e.hook = { text: val('#e_hook').trim(), duration: n('#e_hookdur'), size: n('#e_hooksize'), position: groupVal('hookpos') || 'top' };
  e.credit = val('#e_credit').trim();
  e.credit_position = groupVal('creditpos') || 'top';
  e.outro = { enabled: $('#e_outro').checked, text: val('#e_outrotext').trim(), duration: n('#e_outrodur') };
  e.theme = val('#e_theme');
  e.font = val('#e_font');
  e.progress_bar = $('#e_bar').checked;
  e.adjust = { brightness: n('#e_bright'), contrast: n('#e_contrast'), saturation: n('#e_sat'), sharpness: n('#e_sharp'), vignette: $('#e_vig').checked };
  e.audio = { game_volume: n('#e_gvol') };
  e.loudnorm = $('#e_loud').checked;
  e.voiceover = {
    enabled: $('#e_vo').checked, text: val('#e_votext').trim(), engine: val('#e_voeng'), voice: val('#e_vovoice'),
    start: n('#e_vostart'), volume: n('#e_vovol'), duck: val('#e_voduck'),
  };
  e.quality = groupVal('quality') || 'high';
  e.resolution = n('#e_res');
  e.fps = n('#e_fps');
  e.format = val('#e_format');
  return e;
}

function updateMock() {
  if (!S.ed || !$('#e_mock')) return;
  const e = readEditor();
  const o = S.options;
  const t = Object.assign({}, o.themes[e.theme] || o.themes.januzz, e.colors || {});
  const mock = $('#e_mock');
  mock.className = 'mock ' + ({ '4:5': 'r45', '1:1': 'r11', '16:9': 'r169' }[e.format] || '');
  const img = $('#e_frame');
  const url = img && img.complete && img.naturalWidth ? img.src : '';
  const bgImg = url ? `url("${url}")` : 'none';
  const filt = `brightness(${1 + e.adjust.brightness * 1.5}) contrast(${e.adjust.contrast}) saturate(${e.adjust.saturation})`;
  const box = S.ed.drag || e.facecam;
  let html = '';
  if (e.layout === 'blur') html += `<div class="mbg" style="background:${bgImg} center/cover;filter:blur(${2 + e.blur_strength * 4}px) brightness(.75)"></div>`;
  else if (e.layout === 'gradient') html += `<div class="mbg" style="background:linear-gradient(180deg, ${t.bg_top}, ${t.bg_bottom})"></div>`;
  else html += '<div class="mbg" style="background:#000"></div>';
  if (e.layout === 'blur' || e.layout === 'gradient') {
    html += `<div class="mfg" style="top:50%;transform:translateY(-50%);aspect-ratio:16/9;filter:${filt};background-image:${bgImg};background-size:${100 * e.zoom}% auto;background-position:${e.focus_x * 100}% center"></div>`;
  } else if (e.layout === 'split' && box) {
    const cam = e.top_ratio * 100;
    const camTop = e.facecam_position === 'bottom' ? 100 - cam : 0;
    const gameTop = e.facecam_position === 'bottom' ? 0 : cam;
    const posX = box.w < 1 ? (box.x / (1 - box.w)) * 100 : 0, posY = box.h < 1 ? (box.y / (1 - box.h)) * 100 : 0;
    html += `<div class="mfg" style="top:${camTop}%;height:${cam}%;filter:${filt};background-image:${bgImg};background-size:${100 / box.w}% ${100 / box.h}%;background-position:${posX}% ${posY}%"></div>`;
    html += `<div class="mfg" style="top:${gameTop}%;height:${100 - cam}%;filter:${filt};background-image:${bgImg};background-size:cover;background-position:${e.focus_x * 100}% center"></div>`;
    html += `<div style="position:absolute;left:0;right:0;top:calc(${e.facecam_position === 'bottom' ? 100 - cam : cam}% - 1px);height:2px;background:${t.primary}"></div>`;
  } else if (e.layout === 'crop' || e.layout === 'split') {
    html += `<div class="mfg" style="top:0;bottom:0;filter:${filt};background-image:${bgImg};background-size:cover;background-position:${e.focus_x * 100}% center"></div>`;
  } else {
    html += `<div class="mfg" style="top:0;bottom:0;filter:${filt};background-image:${bgImg};background-size:contain;background-repeat:no-repeat;background-position:center"></div>`;
  }
  if (e.adjust.vignette) html += '<div class="mbg" style="background:radial-gradient(circle, transparent 55%, rgba(0,0,0,.6))"></div>';
  if (e.progress_bar) html += `<div class="mbar" style="background:${t.primary}"></div>`;
  if (e.credit && e.credit_position !== 'off') html += `<div class="mcredit" style="${e.credit_position === 'bottom' ? 'bottom:20%' : 'top:6%'}">${esc(e.credit)}</div>`;
  if (e.hook.text) {
    const hp = { top: 'top:11%', middle: 'top:42%', bottom: 'bottom:22%' }[e.hook.position] || 'top:11%';
    html += `<div class="mhook" style="${hp};font-size:${11 * e.hook.size}px;background:${t.primary};color:${luminance(t.primary) > 0.55 ? '#000' : '#fff'}">${esc(e.hook.text)}</div>`;
  }
  if (e.captions.enabled) {
    const sample = ['THIS', 'IS', 'INSANE'].slice(0, Math.max(1, e.captions.words_per_line));
    const words = sample.map((w, i) => (i === 1 || sample.length === 1) && e.captions.style !== 'clean' ? `<span style="color:${t.primary}">${w}</span>` : w);
    const shift = e.captions.y;
    let pos;
    if (e.captions.position === 'top') pos = `top:${22 - shift}%`;
    else if (e.captions.position === 'middle') pos = `top:${46 - shift}%`;
    else if (e.captions.position === 'bottom') pos = `bottom:${22 + shift}%`;
    else if (e.layout === 'split' && box) pos = `top:calc(${(e.facecam_position === 'bottom' ? 100 - e.top_ratio * 100 : e.top_ratio * 100) - shift}% - 9px)`;
    else pos = `bottom:${27 + shift}%`;
    const bx = e.captions.style === 'boxed' ? 'background:#000a;padding:2px 4px;border-radius:4px;' : '';
    html += `<div class="mcap" style="${pos};font-size:${15 * e.captions.scale}px;color:${t.text};${bx}${e.captions.uppercase ? '' : 'text-transform:none;'}">${words.join(' ')}</div>`;
  }
  if (e.outro.enabled && e.outro.text && S.ed.tab === 'text') html += `<div class="mhook" style="top:44%;opacity:.55;font-size:9px;background:${t.primary};color:${luminance(t.primary) > 0.55 ? '#000' : '#fff'}">${esc(e.outro.text)}</div>`;
  mock.innerHTML = html;
}

async function submitEditor(btn) {
  readEditor();
  const ed = S.ed;
  if (Number.isNaN(ed.start) || Number.isNaN(ed.end) || ed.end - ed.start < 1) {
    toast('Check the start and end times — the clip must be at least 1 second.', 'error');
    return;
  }
  if (ed.edit.voiceover.enabled && !ed.edit.voiceover.text) {
    toast('Write what the narrator should say, or turn off the voice-over.', 'error');
    return;
  }
  ed.edit.words_override = captionOverride();
  const body = { moment_id: ed.m ? ed.m.id : null, start: ed.start, end: ed.end, title: ed.title, edit: ed.edit };
  btn.disabled = true;
  try {
    const base = `/api/projects/${encodeURIComponent(S.pid)}/clips`;
    if (ed.clip) await POST(`${base}/${encodeURIComponent(ed.clip.id)}/render`, body);
    else await POST(base, body);
    closeModal();
    toast('Rendering started — watch the Clips section.', 'ok');
    await refreshProject();
    const cl = $('#clist');
    if (cl) cl.scrollIntoView({ behavior: REDUCED ? 'auto' : 'smooth', block: 'start' });
  } catch (err) {
    toast(err.message, 'error');
    btn.disabled = false;
  }
}

// ----------------------------------------------------------------------------- settings
async function viewSettings() {
  $('#app').innerHTML = '<div class="view"><div class="skel" style="height:300px"></div></div>';
  let s, st;
  try {
    [s, st] = await Promise.all([GET('/api/settings'), GET('/api/status?refresh=true')]);
  } catch (e) {
    $('#app').innerHTML = `<div class="err">${esc(e.message)}</div>`;
    return;
  }
  S.settings = s;
  S.status = st;
  renderPills();
  const o = S.options;
  const w = s.weights || {};
  const labels = o.signal_labels;
  const presets = o.ai_presets || [];
  const curPreset = s.ai_preset && presets.some((p) => p.id === s.ai_preset) ? s.ai_preset : (s.ai_provider === 'anthropic' ? 'anthropic' : s.ai_provider === 'none' ? 'none' : 'custom');
  const yes = (v) => (v ? '<span style="color:var(--green)">✔ installed</span>' : '<span style="color:var(--muted)">not installed</span>');
  $('#app').innerHTML = `<div class="view">
  <h1>Settings</h1>
  <p class="muted">Saved on this PC (${esc((st.data_dir || '').replace(/[\\/]data$/, ''))}\\settings.json). Keys are only sent to the service they belong to.</p>
  <div class="settings">
    <div class="card rise"><h3>🤖 AI (optional)</h3>
      <div class="small muted">Januzz makes great clips without AI. Connect any AI here to also get titles, hooks, hashtags and smarter ranking.</div>
      <label>Connect <select id="s_preset">${presets.map((p) => opt(p.id, p.label, curPreset)).join('')}</select></label>
      <div data-prov="anthropic">
        <label>Anthropic API key <input id="s_akey" type="password" autocomplete="off" placeholder="${s.anthropic_api_key_set ? esc(s.anthropic_api_key) + ' saved — type to replace' : 'sk-ant-…'}"></label>
        <div class="tiny muted">From console.anthropic.com → API keys.${s.anthropic_api_key_set ? ' <a href="#" data-clear="anthropic_api_key">Remove saved key</a>' : ''}</div>
        <div class="grid2"><label>Model <select id="s_model">${o.claude_models.map((m) => opt(m.id, m.label, s.ai_model)).join('')}</select></label>
        <label>Effort <select id="s_effort">${opt('low', 'Low — fastest, cheapest', s.ai_effort)}${opt('medium', 'Medium (default)', s.ai_effort)}${opt('high', 'High — most careful', s.ai_effort)}</select></label></div>
      </div>
      <div data-prov="openai_compat">
        <label>API base URL <input id="s_obase" type="text" value="${esc(s.openai_base_url)}" placeholder="https://…/v1"></label>
        <label>API key <input id="s_okey" type="password" autocomplete="off" placeholder="${s.openai_api_key_set ? esc(s.openai_api_key) + ' saved — type to replace' : 'paste the key (not needed for local Ollama / LM Studio)'}"></label>
        <label>Model name <input id="s_omodel" type="text" value="${esc(s.openai_model)}" placeholder="the model id from your provider"></label>
        ${chk('s_ovision', 'This model can look at images (sends 8 frames per moment)', s.openai_vision)}
      </div>
      <div data-prov="anthropic openai_compat">
        <div class="grid2">
          <label>Moments reviewed per stream <input id="s_jcount" type="number" min="1" max="60" value="${s.judge_count}"></label>
          <label>Max AI spend per analysis ($) <input id="s_budget" type="number" min="0.1" step="0.1" value="${s.budget_usd}"></label>
        </div>
        <div class="row" style="margin-top:10px"><button class="btn" id="s_test">Save & test connection</button><span id="s_testres" class="small muted"></span></div>
      </div>
    </div>
    <div class="card rise" style="--i:1"><h3>🎙 Voice-over</h3>
      <label>Default engine <select id="s_tts">${opt('edge', 'Microsoft Edge voices — free, needs internet', s.tts_engine)}${opt('elevenlabs', 'ElevenLabs — best quality, paid', s.tts_engine)}${opt('windows', 'Windows voices — offline', s.tts_engine)}</select></label>
      <label>Default Edge voice <select id="s_voice">${o.edge_voices.map(([id, label]) => opt(id, label, s.tts_voice)).join('')}</select></label>
      <label>ElevenLabs API key <input id="s_elkey" type="password" autocomplete="off" placeholder="${s.elevenlabs_api_key_set ? esc(s.elevenlabs_api_key) + ' saved' : 'optional'}"></label>
      <label>ElevenLabs voice ID <input id="s_elvoice" type="text" value="${esc(s.elevenlabs_voice_id)}"></label>
    </div>
    <div class="card rise" style="--i:2"><h3>💬 Captions</h3>
      <label>Caption language <select id="s_clang">
        ${opt('hinglish', 'Hinglish in English letters — "arre bhai, kya mast hai" (default)', s.caption_language)}
        ${opt('english', 'English translation — everything translated to English', s.caption_language)}
        ${opt('original', 'Original script — Hindi in Devanagari, etc.', s.caption_language)}</select></label>
      <div class="tiny muted">Hindi, Marathi and English mixed together come out in English letters. YouTube's own auto-captions are only used when they are genuinely English.</div>
      <label>Whisper model <select id="s_wmodel">
        ${opt('tiny', 'tiny — fastest, rough', s.whisper_model)}${opt('base', 'base — fast', s.whisper_model)}
        ${opt('small', 'small — good balance (default)', s.whisper_model)}${opt('medium', 'medium — better, slower', s.whisper_model)}
        ${opt('large-v3-turbo', 'large-v3-turbo — best (GPU recommended)', s.whisper_model)}</select></label>
      <label>Run Whisper on <select id="s_wdev">${opt('cpu', 'CPU (works everywhere)', s.whisper_device)}${opt('cuda', 'NVIDIA GPU (CUDA)', s.whisper_device)}</select></label>
      <div class="tiny muted">Whisper ${st.faster_whisper ? 'is installed.' : 'is not installed — captions use YouTube captions.'} Hindi and Hinglish work too.</div>
    </div>
    <div class="card rise" style="--i:3"><h3>🎬 Rendering & downloads</h3>
      <label>Video encoder <select id="s_enc">${opt('auto', `Auto (detected: ${st.encoder || '—'})`, s.encoder)}${opt('libx264', 'CPU — libx264 (slowest, always works)', s.encoder)}${opt('h264_qsv', 'Intel Quick Sync', s.encoder)}${opt('h264_nvenc', 'NVIDIA NVENC', s.encoder)}${opt('h264_amf', 'AMD AMF', s.encoder)}</select></label>
      <label>If YouTube asks "confirm you're not a bot", use cookies from <select id="s_cookiesb">${opt('', 'nothing (default)', s.cookies_from_browser)}${opt('edge', 'Microsoft Edge', s.cookies_from_browser)}${opt('chrome', 'Google Chrome', s.cookies_from_browser)}${opt('firefox', 'Firefox', s.cookies_from_browser)}${opt('brave', 'Brave', s.cookies_from_browser)}</select></label>
      <label>…or a cookies.txt file <input id="s_cookiesf" type="text" value="${esc(s.cookies_file)}"></label>
    </div>
    <div class="card rise" style="--i:4"><h3>📈 What counts most when finding moments</h3>
      <div class="weights">${Object.keys(o.default_weights).map((k) => `
        <span>${esc(labels[k] || k)}</span><input type="range" min="0" max="2" step="0.1" data-w="${k}" value="${w[k] ?? o.default_weights[k]}"><span data-wv="${k}">${(w[k] ?? o.default_weights[k]).toFixed(1)}</span>`).join('')}</div>
      <div class="row" style="margin-top:10px"><button class="btn sm" id="s_wreset">Reset</button><span class="small muted">After saving, press ↻ Re-rank on a stream.</span></div>
    </div>
    <div class="card rise" style="--i:5"><h3>🧰 Tools on this PC</h3>
      <table class="kv">
        <tr><td>Python</td><td>${esc(st.python)}</td></tr>
        <tr><td>FFmpeg</td><td>${st.ffmpeg ? esc(st.ffmpeg.replace('ffmpeg version ', '').slice(0, 40)) : '<span style="color:var(--red)">missing</span>'}</td></tr>
        <tr><td>Deno (for YouTube)</td><td>${st.deno ? esc(st.deno) : '<span style="color:var(--red)">missing</span>'}</td></tr>
        <tr><td>yt-dlp</td><td>${esc(st.yt_dlp)}</td></tr>
        <tr><td>Video encoder</td><td>${esc(st.encoder)}</td></tr>
        <tr><td>Whisper captions</td><td>${yes(st.faster_whisper)}</td></tr>
        <tr><td>Facecam detection</td><td>${yes(st.opencv)}</td></tr>
        <tr><td>Data folder</td><td>${esc(st.data_dir)}</td></tr>
        <tr><td>Version</td><td>Januzz ${esc(st.version)}</td></tr>
      </table>
    </div>
  </div>
  <div class="sticky-save"><button class="btn primary big" id="s_save">Save settings</button></div></div>`;
  const applyPreset = (fill) => {
    const p = presets.find((x) => x.id === $('#s_preset').value) || presets[0];
    $$('[data-prov]').forEach((d) => d.classList.toggle('hidden', !d.dataset.prov.split(' ').includes(p.provider)));
    if (fill && p.provider === 'openai_compat') {
      if (p.base_url != null) $('#s_obase').value = p.base_url;
      if (p.model != null) $('#s_omodel').value = p.model;
      if (p.vision != null) $('#s_ovision').checked = p.vision;
    }
  };
  $('#s_preset').addEventListener('change', () => applyPreset(true));
  applyPreset(false);
  $$('[data-w]').forEach((r) => r.addEventListener('input', () => { $(`[data-wv="${r.dataset.w}"]`).textContent = Number(r.value).toFixed(1); }));
  $('#s_wreset').addEventListener('click', () => $$('[data-w]').forEach((r) => {
    r.value = o.default_weights[r.dataset.w];
    $(`[data-wv="${r.dataset.w}"]`).textContent = Number(r.value).toFixed(1);
  }));
  $$('[data-clear]').forEach((a) => a.addEventListener('click', async (ev) => {
    ev.preventDefault();
    await POST('/api/settings', { [a.dataset.clear]: '' });
    toast('Key removed.', 'ok');
    viewSettings();
  }));
  $('#s_save').addEventListener('click', () => saveSettings(false));
  $('#s_test').addEventListener('click', () => saveSettings(true));
}

function collectSettings() {
  const presets = S.options.ai_presets || [];
  const p = presets.find((x) => x.id === $('#s_preset').value) || { id: 'none', provider: 'none' };
  const body = {
    ai_preset: p.id, ai_provider: p.provider, ai_model: $('#s_model').value, ai_effort: $('#s_effort').value,
    openai_base_url: $('#s_obase').value.trim(), openai_model: $('#s_omodel').value.trim(), openai_vision: $('#s_ovision').checked,
    judge_count: Number($('#s_jcount').value) || 20, budget_usd: Number($('#s_budget').value) || 3,
    tts_engine: $('#s_tts').value, tts_voice: $('#s_voice').value, elevenlabs_voice_id: $('#s_elvoice').value.trim(),
    whisper_model: $('#s_wmodel').value, whisper_device: $('#s_wdev').value, caption_language: $('#s_clang').value,
    encoder: $('#s_enc').value,
    cookies_from_browser: $('#s_cookiesb').value, cookies_file: $('#s_cookiesf').value.trim(), weights: {},
  };
  $$('[data-w]').forEach((r) => { body.weights[r.dataset.w] = Number(r.value); });
  if ($('#s_akey').value.trim()) body.anthropic_api_key = $('#s_akey').value.trim();
  if ($('#s_okey').value.trim()) body.openai_api_key = $('#s_okey').value.trim();
  if ($('#s_elkey').value.trim()) body.elevenlabs_api_key = $('#s_elkey').value.trim();
  return body;
}

async function saveSettings(test) {
  try {
    S.settings = await POST('/api/settings', collectSettings());
    S.status = await GET('/api/status?refresh=true');
    renderPills();
    if (!test) { toast('Settings saved.', 'ok'); return; }
    $('#s_testres').textContent = 'Testing…';
    const r = await POST('/api/settings/test-ai');
    $('#s_testres').innerHTML = r.ok ? `<span style="color:var(--green)">✔ ${esc(r.message)}</span>` : `<span style="color:var(--red)">✖ ${esc(r.message)}</span>`;
  } catch (e) {
    toast(e.message, 'error');
  }
}
