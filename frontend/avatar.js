/* Procedural 2D avatar (Megaplan SS6): a face drawn in code.
 *
 * No art assets — the face is parametric geometry: head shape, eyes with
 * blinking and gaze drift, brows with expression angle, mouth with openness
 * (lip-sync) and curvature (smile/frown). Ambient tint follows her valence.
 *
 * The avatar module exposes: Avatar.state targets set from expression
 * messages, Avatar.setMouthOpen(v) driven by the audio analyser, and a
 * render loop with idle life (breathing sway, blink timer, micro-saccades).
 */

const Avatar = (() => {
  const canvas = document.getElementById('avatar');
  const ctx = canvas.getContext('2d');
  const W = canvas.width, H = canvas.height;
  const cx = W / 2, cy = H / 2;

  // --- mutable expression state, eased toward targets each frame ---
  const cur = {
    openness: 0,        // mouth open 0..1 (lip-sync)
    smile: 0,           // -1 frown .. +1 smile
    browRaise: 0,       // 0 neutral .. 1 raised (surprise/curiosity)
    browFurrow: 0,      // 0 .. 1 furrowed (worry/anger)
    lidOpen: 1,         // eyelid 0 closed .. 1 open (blink)
    gazeX: 0, gazeY: 0,
    tint: 0,            // ambient valence tint -1..1
    energy: 0.3,        // arousal — sway amplitude & eye brightness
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

    // blink logic
    blinkTimer -= dt;
    if (blinkTimer < 0) {
      target.lidOpen = target.lidOpen > 0.5 ? 0.05 : 1;
      if (target.lidOpen === 1) blinkTimer = 2 + Math.random() * 3.5;
      else blinkTimer = 0.12;
    }
    // gaze drift — micro-saccades, signs of a living eye
    gazeTimer -= dt;
    if (gazeTimer < 0) {
      target.gazeX = (Math.random() - 0.5) * 8;
      target.gazeY = (Math.random() - 0.5) * 4;
      gazeTimer = 0.8 + Math.random() * 2;
    }
    // ease everything toward targets
    for (const k of Object.keys(cur)) {
      const rate = k === 'openness' ? 0.55 : k === 'lidOpen' ? 0.7 : 0.06;
      cur[k] = lerp(cur[k], target[k], rate);
    }

    draw(t);
    requestAnimationFrame(frame);
  }

  function draw(t) {
    ctx.clearRect(0, 0, W, H);

    // breathing sway — the subtle vertical bob of a living body
    const sway = Math.sin(t * 1.4) * 2.2 * cur.energy;
    const swayX = Math.sin(t * 0.7) * 1.5 * cur.energy;
    ctx.save();
    ctx.translate(swayX, sway);

    // ambient background glow tinted by valence
    const glow = ctx.createRadialGradient(cx, cy, 30, cx, cy, 200);
    const posTint = `rgba(140, 110, 160, 0.14)`;
    const negTint = `rgba(90, 100, 130, 0.12)`;
    glow.addColorStop(0, cur.tint >= 0 ? posTint : negTint);
    glow.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = glow;
    ctx.fillRect(0, 0, W, H);

    const skin = '#e8c39e';
    const skinShade = '#d4a97f';
    const headW = 130, headH = 155;

    // neck
    ctx.fillStyle = skinShade;
    ctx.fillRect(cx - 18, cy + headH / 2 - 12, 36, 40);

    // head — soft rounded shape
    ctx.fillStyle = skin;
    ctx.beginPath();
    ctx.ellipse(cx, cy, headW / 2, headH / 2, 0, 0, Math.PI * 2);
    ctx.fill();

    // hair — simple swept shape
    ctx.fillStyle = '#4a3626';
    ctx.beginPath();
    ctx.ellipse(cx, cy - headH * 0.28, headW / 2 + 6, headH * 0.42, 0, Math.PI, Math.PI * 2);
    ctx.fill();
    ctx.beginPath();
    ctx.ellipse(cx - headW / 2 + 2, cy - headH * 0.05, 12, 40, 0.15, 0, Math.PI * 2);
    ctx.ellipse(cx + headW / 2 - 2, cy - headH * 0.05, 12, 40, -0.15, 0, Math.PI * 2);
    ctx.fill();

    // --- eyes ---
    const eyeY = cy - 14;
    const eyeDX = 26;
    for (const side of [-1, 1]) {
      const ex = cx + side * eyeDX;
      // white
      ctx.fillStyle = '#fff';
      ctx.beginPath();
      ctx.ellipse(ex, eyeY, 11, 9 * cur.lidOpen, 0, 0, Math.PI * 2);
      ctx.fill();
      // iris + pupil with gaze
      if (cur.lidOpen > 0.3) {
        const brightness = 0.25 + cur.energy * 0.3;
        ctx.fillStyle = `rgb(${60 + brightness * 60}, ${90 + brightness * 80}, ${110 + brightness * 60})`;
        ctx.beginPath();
        ctx.arc(ex + cur.gazeX, eyeY + cur.gazeY, 5.5, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = '#1a1a1a';
        ctx.beginPath();
        ctx.arc(ex + cur.gazeX, eyeY + cur.gazeY, 2.6, 0, Math.PI * 2);
        ctx.fill();
        // catchlight
        ctx.fillStyle = 'rgba(255,255,255,0.85)';
        ctx.beginPath();
        ctx.arc(ex + cur.gazeX - 1.5, eyeY + cur.gazeY - 1.5, 1.2, 0, Math.PI * 2);
        ctx.fill();
      }
      // upper lid line when blinking
      if (cur.lidOpen < 0.95) {
        ctx.strokeStyle = skinShade;
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(ex - 10, eyeY - 8 * cur.lidOpen);
        ctx.quadraticCurveTo(ex, eyeY + 2 - 10 * cur.lidOpen, ex + 10, eyeY - 8 * cur.lidOpen);
        ctx.stroke();
      }
      // brow — raise/furrow
      const browY = eyeY - 22 - cur.browRaise * 6;
      const furrow = cur.browFurrow * 5;
      ctx.strokeStyle = '#3d2b1c';
      ctx.lineWidth = 4;
      ctx.lineCap = 'round';
      ctx.beginPath();
      ctx.moveTo(ex - 12, browY + (side === -1 ? furrow : 0));
      ctx.quadraticCurveTo(ex, browY - 4, ex + 12, browY + (side === 1 ? furrow : 0));
      ctx.stroke();
    }

    // nose — minimal
    ctx.strokeStyle = skinShade;
    ctx.lineWidth = 2.5;
    ctx.beginPath();
    ctx.moveTo(cx, eyeY + 8);
    ctx.quadraticCurveTo(cx - 2, eyeY + 22, cx - 5, eyeY + 26);
    ctx.stroke();

    // --- mouth: openness for lip-sync, curvature for expression ---
    const mouthY = cy + 44;
    const mouthW = 34;
    const open = cur.openness;
    const curve = cur.smile * 10;

    if (open < 0.06) {
      // closed lips — a curved line
      ctx.strokeStyle = '#a2544a';
      ctx.lineWidth = 3.5;
      ctx.lineCap = 'round';
      ctx.beginPath();
      ctx.moveTo(cx - mouthW / 2, mouthY - curve * 0.4);
      ctx.quadraticCurveTo(cx, mouthY + curve, cx + mouthW / 2, mouthY - curve * 0.4);
      ctx.stroke();
    } else {
      // open mouth — ellipse scaled by openness, smile offsets corners
      const openH = 4 + open * 22;
      ctx.fillStyle = '#7a3535';
      ctx.beginPath();
      ctx.ellipse(cx, mouthY + curve * 0.3, mouthW / 2, openH / 2, 0, 0, Math.PI * 2);
      ctx.fill();
      // teeth when well open
      if (open > 0.35) {
        ctx.fillStyle = '#fff';
        ctx.beginPath();
        ctx.ellipse(cx, mouthY + curve * 0.3 - openH / 4, mouthW / 2 - 5, openH / 6, 0, 0, Math.PI);
        ctx.fill();
      }
      // lip outline
      ctx.strokeStyle = '#a2544a';
      ctx.lineWidth = 2.5;
      ctx.beginPath();
      ctx.ellipse(cx, mouthY + curve * 0.3, mouthW / 2, openH / 2, 0, 0, Math.PI * 2);
      ctx.stroke();
    }

    ctx.restore();
    requestAnimationFrame;
  }

  requestAnimationFrame(frame);
  return { setExpression, setMouthOpen, state: cur };
})();
