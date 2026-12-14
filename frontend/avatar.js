/* Live2D anime avatar — real Japanese character animation.
 *
 * Model: Haru, receptionist version (Live2D Inc. sample) — an adult professional
 * woman. Rendered via pixi-live2d-display.
 * Lip-sync: Rhubarb visemes → mouth rig. Rigs differ per model:
 *   - Haru/Hiyori: standard ParamMouthOpenY (openness) + ParamMouthForm (wide↔rounded)
 *   - Mao:    vowel params ParamA/I/E/U (kept as a one-line swap below)
 * Writes happen in afterMotionUpdate so idle motion can't overwrite them.
 * Emotion: Haru has no expression files, so affect is parametric —
 *   ParamEyeLSmile/EyeRSmile (joy), ParamCheek (blush), ParamMouthForm bias.
 * Gaze follows the mouse automatically (pixi-live2d-display default).
 * Idle motion plays continuously — she breathes, sways, lives.
 */

const Avatar = (() => {
  const MODEL_PATH = '/static/models/Haru/haru_greeter_t05.model3.json';
  const RIG = 'standard'; // 'standard' (Haru/Hiyori) | 'vowel' (Mao)
  let model = null;
  let mouthOpen = 0;
  let mouthTarget = 0;
  let ready = false;

  // parametric emotion state, eased each frame
  const emoCur = { eyeSmile: 0, cheek: 0, formBias: 0 };
  let emoTarget = { eyeSmile: 0, cheek: 0, formBias: 0 };

  async function init() {
    const container = document.getElementById('avatar-stage');
    if (!container || typeof PIXI === 'undefined') return;

    const app = new PIXI.Application({
      backgroundAlpha: 0,
      resizeTo: container,
      autoStart: true,
    });
    container.appendChild(app.view);

    try {
      model = await PIXI.live2d.Live2DModel.from(MODEL_PATH);
    } catch (e) {
      console.error('Live2D model load failed:', e);
      container.innerHTML = '<div style="color:#777;font-style:italic;padding:40px">(the model failed to load — check console)</div>';
      return;
    }

    // Portrait framing: we want her FACE big — head-and-shoulders crop, like a
    // video call. Full-body in a small stage makes the face unreadably tiny.
    const cw = container.clientWidth, ch = container.clientHeight;
    const naturalH = model.height || 1400;
    const scale = (ch * 2.2) / naturalH;
    model.scale.set(scale);
    model.anchor.set(0.5, 0.5);
    const scaledH = naturalH * scale; // = 2.2 * ch
    model.x = cw / 2;
    model.y = ch * 0.45 + scaledH * 0.38;
    app.stage.addChild(model);

    // Haru's motions all live in the unnamed '' group (27 greeting gestures —
    // bows, tilts, waves). Breathing and blinking are automatic (CubismBreath /
    // EyeBlink are wired by the framework), so gestures are layered on top as
    // occasional life: a random one every so often, like a real person shifting.
    let motionIndex = 0;
    const playGesture = () => {
      try { model.motion('', Math.floor(Math.random() * 27)); } catch (e) {
        try { model.motion('', motionIndex++ % 27); } catch (e2) {}
      }
    };
    setTimeout(playGesture, 1500); // a hello gesture shortly after she appears
    setInterval(() => { if (Math.random() < 0.55) playGesture(); }, 26000);

    const vowelCur = { a: 0, i: 0, e: 0, o: 0 };
    const stdCur = { open: 0, form: 0 };
    model.internalModel.on('afterMotionUpdate', () => {
      const core = model.internalModel.coreModel;
      try {
        if (RIG === 'vowel') {
          const tv = visemeTargets || {
            a: (mouthOpen += (mouthTarget - mouthOpen) * 0.5, mouthOpen),
            i: mouthOpen * 0.25, e: mouthOpen * 0.15, o: 0,
          };
          for (const [k, param] of [['a', 'ParamA'], ['i', 'ParamI'], ['e', 'ParamE'], ['o', 'ParamU']]) {
            vowelCur[k] += ((tv[k] || 0) - vowelCur[k]) * 0.45;
            core.setParameterValueById(param, vowelCur[k]);
          }
        } else {
          // standard rig: openY = how open, form = wide smile (+) ↔ rounded narrow (−)
          const tv = visemeTargets || {
            open: (mouthOpen += (mouthTarget - mouthOpen) * 0.5, mouthOpen),
            form: 0,
          };
          stdCur.open += ((tv.open || 0) - stdCur.open) * 0.5;
          stdCur.form += ((tv.form || 0) - stdCur.form) * 0.5;
          core.setParameterValueById('ParamMouthOpenY', stdCur.open);
          core.setParameterValueById('ParamMouthForm', clamp1(stdCur.form + emoCur.formBias));
        }

        // parametric emotion — Hiyori has no expression files, so her feelings
        // are written directly into eye-smile, blush, and mouth-shape bias.
        for (const k of ['eyeSmile', 'cheek', 'formBias']) {
          emoCur[k] += (emoTarget[k] - emoCur[k]) * 0.06; // slow ease — feelings drift, not snap
        }
        core.setParameterValueById('ParamEyeLSmile', emoCur.eyeSmile);
        core.setParameterValueById('ParamEyeRSmile', emoCur.eyeSmile);
        core.setParameterValueById('ParamCheek', emoCur.cheek);
      } catch (e) {}
    });

    // resize centering — keep the portrait crop
    new ResizeObserver(() => {
      model.x = container.clientWidth / 2;
      model.y = container.clientHeight * 0.45 + scaledH * 0.38;
    }).observe(container);

    ready = true;
  }

  function clamp1(v) { return Math.max(-1, Math.min(1, v)); }

  function setExpression(expr) {
    if (!expr) return;
    const display = (expr.display || '').toLowerCase();
    const valence = expr.valence ?? 0;

    let t = { eyeSmile: 0, cheek: 0, formBias: 0 };
    if (/angry|frustrat|irritat/.test(display)) {
      t = { eyeSmile: 0, cheek: 0, formBias: -0.5 };
    } else if (/sad|hurt|grief|lonely|frown|disappoint/.test(display)) {
      t = { eyeSmile: 0, cheek: 0, formBias: -0.35 };
    } else if (/blush|shy|embarrass|love|grateful|touched|warm/.test(display)) {
      t = { eyeSmile: 0.5, cheek: 0.9, formBias: 0.25 };
    } else if (/smile|happy|joy|delight|excited|playful|grin|laugh/.test(display)) {
      t = { eyeSmile: 0.9, cheek: 0.2, formBias: 0.45 };
    }
    // valence fallback when the display word matches nothing
    if (t.eyeSmile === 0 && t.cheek === 0 && t.formBias === 0) {
      if (valence > 0.35) t = { eyeSmile: 0.6, cheek: 0.1, formBias: 0.3 };
      else if (valence < -0.35) t = { eyeSmile: 0, cheek: 0, formBias: -0.3 };
    }
    emoTarget = t;
  }

  function setMouthOpen(v) {
    mouthTarget = Math.max(0, Math.min(1, v * 1.7));
  }

  // Rhubarb viseme shapes → mouth rig (Megaplan SS6 v2).
  // standard: {open, form}   vowel: {a, i, e, o}
  const VISEME_MAP = RIG === 'vowel' ? {
    A: { a: 0.0, i: 0.0, e: 0.0, o: 0.0 },   // closed (m/b/p)
    B: { a: 0.3, i: 0.2, e: 0.0, o: 0.0 },   // slightly open (k/s/t/n)
    C: { a: 0.4, i: 0.0, e: 0.7, o: 0.0 },   // mid open (eh)
    D: { a: 1.0, i: 0.0, e: 0.0, o: 0.0 },   // wide open (aa)
    E: { a: 0.1, i: 0.0, e: 0.0, o: 0.9 },   // rounded (oh)
    F: { a: 0.0, i: 0.0, e: 0.0, o: 0.6 },   // puckered (oo/w) — U-like
    G: { a: 0.1, i: 0.5, e: 0.0, o: 0.0 },   // teeth-lip (f/v)
    H: { a: 0.5, i: 0.0, e: 0.3, o: 0.0 },   // tongue (l/th)
    X: { a: 0.0, i: 0.0, e: 0.0, o: 0.0 },   // idle/closed
  } : {
    A: { open: 0.0, form: 0.0 },    // closed (m/b/p)
    B: { open: 0.3, form: 0.15 },   // slightly open (k/s/t/n)
    C: { open: 0.45, form: 0.35 },  // mid open, slightly wide (eh)
    D: { open: 1.0, form: 0.05 },   // wide open (aa)
    E: { open: 0.6, form: -0.7 },   // rounded (oh)
    F: { open: 0.4, form: -0.9 },   // puckered (oo/w)
    G: { open: 0.2, form: 0.5 },    // teeth-lip (f/v) — wide with teeth
    H: { open: 0.55, form: 0.1 },   // tongue (l/th)
    X: { open: 0.0, form: 0.0 },    // idle/closed
  };
  let visemeTargets = null; // when set, overrides amplitude mode

  function setViseme(shape) {
    visemeTargets = VISEME_MAP[shape] || VISEME_MAP.X;
  }
  function clearVisemes() { visemeTargets = null; }

  // init when DOM ready
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  return { setExpression, setMouthOpen, setViseme, clearVisemes, get ready() { return ready; } };
})();
