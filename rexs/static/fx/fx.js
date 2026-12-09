'use strict';
/** REXS FX — original shake / motes / sparkles / flash+CRT. ASCII palette. */
(function (global) {
  const PARTICLE_RGB = '180,220,180';
  const SPARKLE_HEX = '#c8ffc8';
  const FLASH_RGBA = 'rgba(180,255,180,.55)';

  function root() {
    return document.querySelector('.fx-root');
  }

  function reducedMotion() {
    return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  }

  function lowPower() {
    const r = root();
    return !!(r && r.getAttribute('data-low-power') === 'true');
  }

  function particleScale() {
    if (reducedMotion()) return 0;
    if (lowPower()) return 0.4;
    return 1;
  }

  function bumpShake(stage) {
    if (!stage || reducedMotion()) return;
    stage.classList.remove('is-shake');
    void stage.offsetWidth;
    stage.classList.add('is-shake');
  }

  function bumpZap(crt) {
    if (!crt || reducedMotion()) return;
    crt.classList.remove('zap');
    void crt.offsetWidth;
    crt.classList.add('zap');
  }

  function flash(color, count, dur) {
    const el = document.querySelector('.fx-flash');
    if (!el) return;
    if (reducedMotion()) {
      el.style.transition = 'none';
      el.style.background = color || FLASH_RGBA;
      el.style.opacity = '0.18';
      requestAnimationFrame(() => {
        el.style.transition = 'opacity 200ms ease-out';
        el.style.opacity = '0';
      });
      return;
    }
    const n = Math.max(1, count || 1);
    const d = dur || 130;
    let i = 0;
    const pulse = () => {
      el.style.transition = 'none';
      el.style.background = color || FLASH_RGBA;
      el.style.opacity = '0.42';
      requestAnimationFrame(() => {
        requestAnimationFrame(() => {
          el.style.transition = 'opacity ' + d + 'ms ease-out';
          el.style.opacity = '0';
          i += 1;
          if (i < n) setTimeout(pulse, Math.round(d * 2.1));
        });
      });
    };
    pulse();
  }

  function setDimHole(xPct, yPct) {
    const dim = document.querySelector('.fx-dim');
    if (!dim) return;
    const x = xPct == null ? 50 : xPct;
    const y = yPct == null ? 40 : yPct;
    dim.style.background =
      'radial-gradient(ellipse at ' + x + '% ' + y + '%, transparent 0%, transparent 38%, rgba(0,0,0,.62) 100%)';
  }

  function impact(kind) {
    const stage = document.querySelector('.stage');
    const crt = document.querySelector('.fx-crt');
    bumpShake(stage);
    bumpZap(crt);
    if (kind === 'hard') flash(FLASH_RGBA, 3, 120);
    else if (kind === 'hit') flash('rgba(200,255,200,.45)', 2, 100);
    else if (kind === 'miss') flash('rgba(255,140,140,.4)', 2, 110);
    else flash('rgba(200,200,200,.35)', 1, 90);
    setDimHole(50, 35);
  }

  function pixelBadge(label, { hard, miss, watch } = {}) {
    const span = document.createElement('span');
    span.className = 'pixel-badge'
      + (watch ? ' watch' : '')
      + (hard ? ' hard' : '')
      + (miss ? ' miss' : '');
    span.textContent = label;
    return span;
  }

  // --- particles ---
  let motes = [];
  let nearMotes = [];
  let sparkles = [];
  let raf = 0;
  let lastSparkle = 0;
  let burstUntil = 0;
  let motesCanvas;
  let sparkCanvas;
  let dpr = 1;

  function resize() {
    const scale = particleScale();
    dpr = Math.min(lowPower() ? 1 : 2, window.devicePixelRatio || 1);
    for (const c of [motesCanvas, sparkCanvas]) {
      if (!c) continue;
      const w = window.innerWidth;
      const h = window.innerHeight;
      c.width = Math.floor(w * dpr);
      c.height = Math.floor(h * dpr);
      c.style.width = w + 'px';
      c.style.height = h + 'px';
      const ctx = c.getContext('2d');
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }
    const areaFactor = Math.min((window.innerWidth * window.innerHeight) / 304500, 2.4);
    const mCount = Math.round(70 * scale * areaFactor);
    const nCount = Math.round(26 * scale * areaFactor);
    motes = [];
    nearMotes = [];
    for (let i = 0; i < mCount; i++) {
      motes.push({
        x: Math.random() * window.innerWidth,
        y: Math.random() * window.innerHeight,
        par: 0.35 + Math.random() * 0.5,
        r: 0.6 + Math.random() * 1.4,
        a: 0.08 + Math.random() * 0.18,
        ph: Math.random() * Math.PI * 2,
      });
    }
    for (let i = 0; i < nCount; i++) {
      nearMotes.push({
        x: Math.random() * window.innerWidth,
        y: Math.random() * window.innerHeight,
        par: 1.15 + Math.random() * 0.45,
        r: 0.8 + Math.random() * 1.8,
        a: 0.12 + Math.random() * 0.22,
        ph: Math.random() * Math.PI * 2,
      });
    }
  }

  function drawMotes(t) {
    if (!motesCanvas) return;
    const ctx = motesCanvas.getContext('2d');
    const w = window.innerWidth;
    const h = window.innerHeight;
    ctx.clearRect(0, 0, w, h);
    const all = motes.concat(nearMotes);
    for (const m of all) {
      const drift = Math.sin(t * 0.0004 + m.ph) * 8 * m.par;
      const x = (m.x + drift + w) % w;
      const y = (m.y + Math.cos(t * 0.0003 + m.ph) * 4 * m.par + h) % h;
      ctx.beginPath();
      ctx.fillStyle = 'rgba(' + PARTICLE_RGB + ',' + m.a + ')';
      ctx.arc(x, y, m.r, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  function drawSparkles(dt) {
    if (!sparkCanvas) return;
    const ctx = sparkCanvas.getContext('2d');
    const w = window.innerWidth;
    const h = window.innerHeight;
    ctx.clearRect(0, 0, w, h);
    sparkles = sparkles.filter((s) => s.life > 0);
    for (const s of sparkles) {
      s.x += s.vx * dt;
      s.y += s.vd * dt;
      s.life -= dt * 1.1;
      const a = Math.max(0, s.life);
      ctx.fillStyle = SPARKLE_HEX;
      ctx.globalAlpha = a;
      ctx.fillRect(s.x, s.y, 2, 2);
    }
    ctx.globalAlpha = 1;
  }

  function loop(t) {
    const scale = particleScale();
    if (scale <= 0) {
      raf = requestAnimationFrame(loop);
      return;
    }
    const steady = lowPower() ? 15 : 30;
    const targetFps = t < burstUntil ? (lowPower() ? 30 : 60) : steady;
    // Simple throttle via last-frame skip isn't needed; keep light draws.
    drawMotes(t);
    drawSparkles(1 / targetFps);
    raf = requestAnimationFrame(loop);
  }

  function onPointer(e) {
    if (particleScale() <= 0) return;
    const now = performance.now();
    if (now - lastSparkle < 50) return;
    lastSparkle = now;
    burstUntil = now + 1500;
    for (let i = 0; i < 3; i++) {
      if (sparkles.length >= 250) sparkles.shift();
      sparkles.push({
        x: e.clientX + (Math.random() - 0.5) * 8,
        y: e.clientY + (Math.random() - 0.5) * 8,
        vx: (Math.random() - 0.5) * 40,
        vd: -20 - Math.random() * 40,
        life: 0.9,
      });
    }
  }

  function start() {
    const r = root();
    if (!r) return;
    r.setAttribute('data-reduced-motion', reducedMotion() ? 'true' : 'false');
    motesCanvas = r.querySelector('.fx-motes');
    sparkCanvas = r.querySelector('.fx-sparkles');
    resize();
    window.addEventListener('resize', resize);
    window.addEventListener('pointermove', onPointer, { passive: true });
    if (window.matchMedia) {
      window.matchMedia('(prefers-reduced-motion: reduce)').addEventListener('change', () => {
        r.setAttribute('data-reduced-motion', reducedMotion() ? 'true' : 'false');
        resize();
      });
    }
    raf = requestAnimationFrame(loop);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();

  global.RexsFX = { bumpShake, bumpZap, flash, impact, setDimHole, pixelBadge, start };
})(window);
