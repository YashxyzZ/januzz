/* Januzz opening animation — plays every time the app opens (click or any key skips it).
 * Light beams burst out, the face logo zooms in out of a blur, JANUZZ lights up letter by letter,
 * then the logo flies into its place in the top bar. */
(function () {
  'use strict';
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const LOGO = '/assets/logo-face.png';
  const COLORS = ['#7c5cff', '#ff6bd6', '#ffd166', '#5ee7ff', '#ff5c7a', '#b18cff'];

  const root = document.createElement('div');
  root.id = 'intro';
  root.setAttribute('aria-hidden', 'true');
  const beams = Array.from({ length: 16 }, (_, i) => {
    const side = i % 2 ? 1 : -1;
    const spread = (Math.floor(i / 2) + 0.5) * (5.5 + (i % 3));            // vw from the centre
    const w = 0.6 + ((i * 7) % 5) * 0.9;                                     // vw
    return `<i style="--x:${side * spread}vw;--w:${w}vw;--c:${COLORS[i % COLORS.length]};--d:${(i * 0.035).toFixed(3)}s"></i>`;
  }).join('');
  const word = 'JANUZZ'.split('').map((ch, i) => `<span style="--d:${(1.25 + i * 0.075).toFixed(3)}s">${ch}</span>`).join('');
  root.innerHTML = `<div class="ibeams">${beams}</div><div class="iflare"></div>
    <div class="imark"><div class="iring"></div><img src="${LOGO}" alt=""></div>
    <div class="iword">${word}</div><div class="isub">clips for Kaustehh</div>`;

  const mount = () => {
    document.body.appendChild(root);
    document.documentElement.classList.add('intro-on');
    const img = root.querySelector('img');
    img.addEventListener('error', () => root.classList.add('no-face'));
    timers.push(setTimeout(fly, 2350), setTimeout(done, 3150));
  };
  const timers = [];
  let finished = false;

  function fly() {
    const target = document.querySelector('.brand .logo-wrap');
    const mark = root.querySelector('.imark');
    root.classList.add('leaving');
    if (!target || !mark) return;
    const a = mark.getBoundingClientRect(), b = target.getBoundingClientRect();
    if (!b.width) return;
    const dx = b.left + b.width / 2 - (a.left + a.width / 2);
    const dy = b.top + b.height / 2 - (a.top + a.height / 2);
    mark.style.animation = 'none';          // release the zoom-in animation so the flight can take over
    mark.style.opacity = '1';
    mark.style.transform = 'none';
    mark.offsetWidth;
    mark.style.transition = 'transform .75s cubic-bezier(.7,0,.2,1), opacity .2s .62s';
    mark.style.transform = `translate(${dx}px, ${dy}px) scale(${b.width / a.width})`;
    mark.style.opacity = '0';
  }

  function done() {
    if (finished) return;
    finished = true;
    timers.forEach(clearTimeout);
    document.documentElement.classList.remove('intro-on');
    const logo = document.querySelector('.brand .logo-wrap');
    if (logo) { logo.classList.remove('landed'); logo.offsetWidth; logo.classList.add('landed'); }
    root.classList.add('gone');
    // the logo lands on the water: one ring spreads out from the top bar
    const lw = document.querySelector('.brand .logo-wrap');
    if (window.Ripples && lw) {
      const r = lw.getBoundingClientRect();
      window.Ripples.drop((r.left + r.width / 2) / innerWidth, (r.top + r.height / 2) / innerHeight, 0.06, 0.07);
      setTimeout(() => window.Ripples.drop(0.5, 0.5, 0.05, 0.04), 260);
    }
    setTimeout(() => root.remove(), 450);
    removeEventListener('keydown', skip, true);
  }

  function skip(e) {
    if (e && e.type === 'keydown' && ['Shift', 'Control', 'Alt', 'Meta'].includes(e.key)) return;
    done();
  }
  root.addEventListener('pointerdown', skip);
  addEventListener('keydown', skip, true);

  if (document.body) mount(); else addEventListener('DOMContentLoaded', mount);
})();
