/* Procedural anime avatar (Megaplan SS6): an Indian character drawn in code.
 *
 * Anime construction: oversized eyes with detailed irises and catchlights,
 * small nose hinted by shadow, small expressive mouth, pointed-chin face,
 * black hair with bangs and face-framing strands, bindi, gold earring studs.
 * Blush appears with positive valence; happy expressions close the eyes
 * into the classic anime ^_^ arc.
 *
 * Exposes Avatar.setExpression(expr) and Avatar.setMouthOpen(v); the audio
 * analyser drives lip-sync (Megaplan SS6 v1, amplitude-gated).
 */

const Avatar = (() => {
  const canvas = document.getElementById('avatar');
  const ctx = canvas.getContext('2d');
  const W = canvas.width, H = canvas.height;
  const cx = W / 2, cy = H / 2 + 8;

  const cur = {
    openness: 0, smile: 0, browRaise: 0, browFurrow: 0,
    lidOpen: 1, gazeX: 0, gazeY: 0, tint: 0, energy: 0.3, blush: 0,
  };
  const target = { ...cur };

  let blinkTimer = 2 + Math.random() * 3;
  let gazeTimer = 1.5;
  let last = performance.now();

  function setExpression(expr) {
    if (!expr) return;
    const v = clamp(expr.valence ?? 0, -1, 1);
    const a = clamp(expr.arousal ?? 0.3, 0, 1);
    target.smile = v * 0.9;
    target.tint = v * 0.6;
    target.energy = 0.25 + a * 0.6;
    target.blush = Math.max(0, v) * 0.8;
    target.browRaise = a > 0.55 ? (a - 0.55) * 1.6 : 0;
    const display = (expr.display || 'neutral').toLowerCase();
    target.browFurrow = /sad|worr|ang|frustr|confus|frown/.test(display) ? 0.7 : 0;
    if (/smile|happy|joy|grin/.test(display)) target.smile = Math.max(target.smile, 0.7);
    if (/sad|frown/.test(display)) target.smile = Math.min(target.smile, -0.5);
  }

  function setMouthOpen(v) { target.openness = clamp(v * 1.6, 0, 1); }
  function clamp(x, lo, hi) { return Math.max(lo, Math.min(hi, x)); }
  function lerp(a, b, t) { return a + (b - a) * t; }

  function frame(now) {
    const dt = Math.min(0.05, (now - last) / 1000);
    last = now;
    const t = now / 1000;

    blinkTimer -= dt;
    if (blinkTimer < 0) {
      target.lidOpen = target.lidOpen > 0.5 ? 0.04 : 1;
      blinkTimer = target.lidOpen === 1 ? 2 + Math.random() * 3.5 : 0.12;
    }
    gazeTimer -= dt;
    if (gazeTimer < 0) {
      target.gazeX = (Math.random() - 0.5) * 7;
      target.gazeY = (Math.random() - 0.5) * 4;
      gazeTimer = 0.8 + Math.random() * 2;
    }
    for (const k of Object.keys(cur)) {
      const rate = k === 'openness' ? 0.55 : k === 'lidOpen' ? 0.7 : 0.06;
      cur[k] = lerp(cur[k], target[k], rate);
    }
    draw(t);
    requestAnimationFrame(frame);
  }

  // palette — warm brown skin, black hair, gold accents
  const SKIN = '#c98d5f';
  const SKIN_SHADE = '#b07a4e';
  const HAIR = '#1c1712';
  const HAIR_SHINE = '#3a2f24';
  const IRIS = '#4a2c14';
  const LIP = '#a34a3e';
  const BLUSH = 'rgba(226, 110, 90, 0.35)';

  function draw(t) {
    ctx.clearRect(0, 0, W, H);
    const sway = Math.sin(t * 1.4) * 2 * cur.energy;
    const swayX = Math.sin(t * 0.7) * 1.4 * cur.energy;
    ctx.save();
    ctx.translate(swayX, sway);

    // ambient glow tinted by valence
    const glow = ctx.createRadialGradient(cx, cy, 30, cx, cy, 210);
    glow.addColorStop(0, cur.tint >= 0 ? 'rgba(180, 120, 150, 0.15)' : 'rgba(90, 100, 140, 0.13)');
    glow.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = glow;
    ctx.fillRect(0, 0, W, H);

    const headW = 118, headH = 138;

    // ---- hair behind (long fall past the face) ----
    ctx.fillStyle = HAIR;
    ctx.beginPath();
    ctx.ellipse(cx, cy - 10, headW / 2 + 22, headH / 2 + 34, 0, 0, Math.PI * 2);
    ctx.fill();
    // hair tips at the shoulders
    ctx.beginPath();
    ctx.ellipse(cx - headW / 2 - 14, cy + 60, 16, 46, 0.12, 0, Math.PI * 2);
    ctx.ellipse(cx + headW / 2 + 14, cy + 60, 16, 46, -0.12, 0, Math.PI * 2);
    ctx.fill();

    // neck + shoulders hint
    ctx.fillStyle = SKIN_SHADE;
    ctx.fillRect(cx - 14, cy + headH / 2 - 16, 28, 34);
    ctx.fillStyle = '#5a3a52';  // top/shoulders — deep plum
    ctx.beginPath();
    ctx.ellipse(cx, cy + headH / 2 + 30, 62, 26, 0, Math.PI, Math.PI * 2);
    ctx.fill();

    // ---- face: pointed-chin anime shape ----
    ctx.fillStyle = SKIN;
    ctx.beginPath();
    ctx.moveTo(cx - headW / 2, cy - 20);
    // left jaw curving to chin
    ctx.quadraticCurveTo(cx - headW / 2 + 2, cy + 34, cx - 16, cy + headH / 2 - 6);
    ctx.quadraticCurveTo(cx, cy + headH / 2 + 2, cx + 16, cy + headH / 2 - 6);
    ctx.quadraticCurveTo(cx + headW / 2 - 2, cy + 34, cx + headW / 2, cy - 20);
    // skull top
    ctx.quadraticCurveTo(cx + headW / 2, cy - headH / 2 - 8, cx, cy - headH / 2 - 8);
    ctx.quadraticCurveTo(cx - headW / 2, cy - headH / 2 - 8, cx - headW / 2, cy - 20);
    ctx.closePath();
    ctx.fill();

    // ---- bangs: anime fringe across the forehead ----
    ctx.fillStyle = HAIR;
    ctx.beginPath();
    ctx.moveTo(cx - headW / 2 - 6, cy - 28);
    ctx.quadraticCurveTo(cx - headW / 2 - 10, cy - headH / 2 - 14, cx, cy - headH / 2 - 14);
    ctx.quadraticCurveTo(cx + headW / 2 + 10, cy - headH / 2 - 14, cx + headW / 2 + 6, cy - 28);
    // fringe zigzag edge
    const fringeY = cy - 30;
    ctx.lineTo(cx + headW / 2 + 4, fringeY);
    const spikes = 7;
    for (let i = 0; i <= spikes; i++) {
      const fx = cx + headW / 2 - (i / spikes) * headW;
      const fy = fringeY + 8 + ((i % 2) ? 9 : 0);
      ctx.lineTo(fx, fy);
    }
    ctx.closePath();
    ctx.fill();
    // hair shine — anime cel highlight band
    ctx.strokeStyle = HAIR_SHINE;
    ctx.lineWidth = 5;
    ctx.lineCap = 'round';
    ctx.beginPath();
    ctx.arc(cx, cy - 40, headW / 2 + 6, Math.PI * 1.15, Math.PI * 1.55);
    ctx.stroke();

    // face-framing strands
    ctx.fillStyle = HAIR;
    ctx.beginPath();
    ctx.ellipse(cx - headW / 2 + 1, cy + 6, 9, 42, 0.1, 0, Math.PI * 2);
    ctx.ellipse(cx + headW / 2 - 1, cy + 6, 9, 42, -0.1, 0, Math.PI * 2);
    ctx.fill();

    // ---- bindi ----
    ctx.fillStyle = '#b3242e';
    ctx.beginPath();
    ctx.arc(cx, cy - 26, 3.2, 0, Math.PI * 2);
    ctx.fill();

    // ---- gold earring studs ----
    ctx.fillStyle = '#d9a833';
    for (const side of [-1, 1]) {
      ctx.beginPath();
      ctx.arc(cx + side * (headW / 2 - 1), cy + 16, 3, 0, Math.PI * 2);
      ctx.fill();
    }

    // ---- eyes: big anime eyes ----
    const eyeY = cy - 2;
    const eyeDX = 24;
    const eyeW = 13, eyeH = 15;
    // anime smile-eyes: happy + high smile overrides open eyes
    const happyEyes = cur.smile > 0.55 && cur.lidOpen > 0.5;
    for (const side of [-1, 1]) {
      const ex = cx + side * eyeDX;

      if (happyEyes) {
        // ^_^ closed happy arc
        ctx.strokeStyle = '#241610';
        ctx.lineWidth = 3.2;
        ctx.lineCap = 'round';
        ctx.beginPath();
        ctx.arc(ex, eyeY + 4, eyeW - 2, Math.PI * 1.15, Math.PI * 1.85);
        ctx.stroke();
      } else if (cur.lidOpen > 0.1) {
        const openH = eyeH * cur.lidOpen;
        // white
        ctx.fillStyle = '#fff';
        ctx.beginPath();
        ctx.ellipse(ex, eyeY, eyeW, openH, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.save();
        ctx.beginPath();
        ctx.ellipse(ex, eyeY, eyeW, openH, 0, 0, Math.PI * 2);
        ctx.clip();
        // iris — big, dark brown, gradient
        if (cur.lidOpen > 0.3) {
          const irisR = 8.5;
          const grad = ctx.createRadialGradient(
            ex + cur.gazeX, eyeY + cur.gazeY, 1, ex + cur.gazeX, eyeY + cur.gazeY, irisR);
          grad.addColorStop(0, '#2a1608');
          grad.addColorStop(0.55, IRIS);
          grad.addColorStop(1, '#6b4423');
          ctx.fillStyle = grad;
          ctx.beginPath();
          ctx.arc(ex + cur.gazeX, eyeY + cur.gazeY + 1, irisR, 0, Math.PI * 2);
          ctx.fill();
          // pupil
          ctx.fillStyle = '#120a05';
          ctx.beginPath();
          ctx.arc(ex + cur.gazeX, eyeY + cur.gazeY + 1, 3.6, 0, Math.PI * 2);
          ctx.fill();
          // catchlights — the anime sparkle
          ctx.fillStyle = 'rgba(255,255,255,0.95)';
          ctx.beginPath();
          ctx.arc(ex + cur.gazeX - 2.5, eyeY + cur.gazeY - 2, 2.4, 0, Math.PI * 2);
          ctx.fill();
          ctx.fillStyle = 'rgba(255,255,255,0.5)';
          ctx.beginPath();
          ctx.arc(ex + cur.gazeX + 2.8, eyeY + cur.gazeY + 3.2, 1.3, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.restore();
        // upper lash line — thick anime stroke
        ctx.strokeStyle = '#241610';
        ctx.lineWidth = 3;
        ctx.lineCap = 'round';
        ctx.beginPath();
        ctx.moveTo(ex - eyeW, eyeY - openH * 0.55);
        ctx.quadraticCurveTo(ex, eyeY - openH - 4, ex + eyeW, eyeY - openH * 0.55);
        ctx.stroke();
        // outer lash flick
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(ex + side * eyeW, eyeY - openH * 0.55);
        ctx.lineTo(ex + side * (eyeW + 4), eyeY - openH * 0.75);
        ctx.stroke();
      } else {
        // blink — closed lash curve
        ctx.strokeStyle = '#241610';
        ctx.lineWidth = 2.8;
        ctx.lineCap = 'round';
        ctx.beginPath();
        ctx.moveTo(ex - eyeW + 2, eyeY);
        ctx.quadraticCurveTo(ex, eyeY + 4, ex + eyeW - 2, eyeY);
        ctx.stroke();
      }

      // brows — thin, high, expressive
      const browY = eyeY - 24 - cur.browRaise * 5;
      const furrow = cur.browFurrow * 4;
      ctx.strokeStyle = '#2a1c10';
      ctx.lineWidth = 2.6;
      ctx.lineCap = 'round';
      ctx.beginPath();
      ctx.moveTo(ex - 10, browY + (side === -1 ? furrow : 0) + (cur.browFurrow ? 2 : 0));
      ctx.quadraticCurveTo(ex, browY - 3 - cur.browRaise * 2, ex + 10, browY + (side === 1 ? furrow : 0));
      ctx.stroke();
    }

    // blush — anime cheek marks scale with positive feeling
    if (cur.blush > 0.05) {
      ctx.fillStyle = BLUSH;
      ctx.globalAlpha = cur.blush;
      for (const side of [-1, 1]) {
        ctx.beginPath();
        ctx.ellipse(cx + side * 30, eyeY + 22, 9, 5, 0, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.globalAlpha = 1;
    }

    // nose — anime hint: small shadow tick
    ctx.strokeStyle = SKIN_SHADE;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(cx - 1, eyeY + 20);
    ctx.lineTo(cx - 3, eyeY + 26);
    ctx.stroke();

    // ---- mouth: small, expressive, lip-synced ----
    const mouthY = cy + 38;
    const open = cur.openness;
    const curve = cur.smile * 7;
    const mw = 15 + cur.smile * 4;

    if (open < 0.06) {
      ctx.strokeStyle = LIP;
      ctx.lineWidth = 3;
      ctx.lineCap = 'round';
      ctx.beginPath();
      ctx.moveTo(cx - mw, mouthY - curve * 0.4);
      // smile lifts corners; frown inverts
      ctx.quadraticCurveTo(cx, mouthY + curve, cx + mw, mouthY - curve * 0.4);
      ctx.stroke();
      // anime open-smile: big smile slightly opens the mouth even without speech
      if (cur.smile > 0.6) {
        ctx.fillStyle = '#8e3a34';
        ctx.beginPath();
        ctx.ellipse(cx, mouthY + curve * 0.35 + 2, mw * 0.55, 3 + cur.smile * 2, 0, 0, Math.PI);
        ctx.fill();
      }
    } else {
      const openH = 3 + open * 16;
      ctx.fillStyle = '#8e3a34';
      ctx.beginPath();
      ctx.ellipse(cx, mouthY + curve * 0.3, mw, openH / 2 + 2, 0, 0, Math.PI * 2);
      ctx.fill();
      if (open > 0.3) {
        ctx.fillStyle = '#d98f85';  // tongue/interior warmth
        ctx.beginPath();
        ctx.ellipse(cx, mouthY + curve * 0.3 + openH / 4, mw * 0.6, openH / 5, 0, 0, Math.PI);
        ctx.fill();
      }
      ctx.strokeStyle = LIP;
      ctx.lineWidth = 2.2;
      ctx.beginPath();
      ctx.ellipse(cx, mouthY + curve * 0.3, mw, openH / 2 + 2, 0, 0, Math.PI * 2);
      ctx.stroke();
    }

    ctx.restore();
  }

  requestAnimationFrame(frame);
  return { setExpression, setMouthOpen, state: cur };
})();
