/* Live2D anime avatar — real Japanese character animation.
 *
 * Model: Mao (Live2D Inc. sample, Cubism 4) rendered via pixi-live2d-display.
 * Lip-sync: ParamMouthOpenY driven by the WebAudio analyser RMS each frame.
 * Emotion: broadcast expression channel maps to Mao's expression slots:
 *   exp_02 smile · exp_05/07 sad · exp_08 angry · exp_06 blush · exp_01 neutral
 * Gaze follows the mouse automatically (pixi-live2d-display default).
 * Idle motion plays continuously — she breathes, sways, lives.
 */

const Avatar = (() => {
  const MODEL_PATH = '/static/models/Mao/Mao.model3.json';
  let model = null;
  let mouthOpen = 0;
  let mouthTarget = 0;
  let ready = false;
  let currentExpression = null;

  const EXPRESSION_MAP = [
    [/angry|frustrat|irritat/, 'exp_08'],
    [/sad|hurt|grief|lonely|frown|disappoint/, 'exp_05'],
    [/blush|shy|embarrass|love|grateful|touched|warm/, 'exp_06'],
    [/smile|happy|joy|delight|excited|playful|grin|laugh/, 'exp_02'],
    [/neutral|calm|neutral|thinking|curious/, 'exp_01'],
  ];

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
    //
    // Geometry: with anchor (0.5, 0.5), the model's center sits at (x, y).
    // We zoom so total body height ≈ 2.2× stage height, then push the model
    // center down so the head region (top ~12% of body) lands center-frame.
    const cw = container.clientWidth, ch = container.clientHeight;
    const naturalH = model.height || 1400;
    const scale = (ch * 2.2) / naturalH;
    model.scale.set(scale);
    model.anchor.set(0.5, 0.5);
    const scaledH = naturalH * scale; // = 2.2 * ch
    model.x = cw / 2;
    model.y = ch * 0.45 + scaledH * 0.38;
    app.stage.addChild(model);

    // continuous idle motion — breathing, hair physics, life
    try { model.motion('Idle'); } catch (e) {}

    // lip-sync: Mao's rig has no ParamMouthOpenY — her mouth is driven by
    // vowel params (ParamA = open "ah"). And writes must happen after the
    // motion system updates each frame, or idle motion overwrites them.
    // current vowel state, eased per frame toward targets
    const vowelCur = { a: 0, i: 0, e: 0, o: 0 };
    model.internalModel.on('afterMotionUpdate', () => {
      // viseme mode (rhubarb) when available, else amplitude fallback
      const tv = visemeTargets || {
        a: (mouthOpen += (mouthTarget - mouthOpen) * 0.5, mouthOpen),
        i: mouthOpen * 0.25, e: mouthOpen * 0.15, o: 0,
      };
      try {
        const core = model.internalModel.coreModel;
        for (const [k, param] of [['a', 'ParamA'], ['i', 'ParamI'], ['e', 'ParamE'], ['o', 'ParamU']]) {
          vowelCur[k] += ((tv[k] || 0) - vowelCur[k]) * 0.45;
          core.setParameterValueById(param, vowelCur[k]);
        }
      } catch (e) {}
    });

    // resize centering — keep the portrait crop
    new ResizeObserver(() => {
      model.x = container.clientWidth / 2;
      model.y = container.clientHeight * 0.45 + scaledH * 0.38;
    }).observe(container);

    ready = true;
  }

  function setExpression(expr) {
    if (!model || !expr) return;
    const display = (expr.display || '').toLowerCase();
    const valence = expr.valence ?? 0;
    let name = 'exp_01';
    for (const [re, exp] of EXPRESSION_MAP) {
      if (re.test(display)) { name = exp; break; }
    }
    if (name === 'exp_01' && valence > 0.35) name = 'exp_02';
    if (name === 'exp_01' && valence < -0.35) name = 'exp_05';
    if (name !== currentExpression) {
      currentExpression = name;
      try { model.expression(name); } catch (e) {}
    }
  }

  function setMouthOpen(v) {
    mouthTarget = Math.max(0, Math.min(1, v * 1.7));
  }

  // Rhubarb viseme shapes → Mao's vowel rig (Megaplan SS6 v2)
  const VISEME_MAP = {
    A: { a: 0.0, i: 0.0, e: 0.0, o: 0.0 },   // closed (m/b/p)
    B: { a: 0.3, i: 0.2, e: 0.0, o: 0.0 },   // slightly open (k/s/t/n)
    C: { a: 0.4, i: 0.0, e: 0.7, o: 0.0 },   // mid open (eh)
    D: { a: 1.0, i: 0.0, e: 0.0, o: 0.0 },   // wide open (aa)
    E: { a: 0.1, i: 0.0, e: 0.0, o: 0.9 },   // rounded (oh)
    F: { a: 0.0, i: 0.0, e: 0.0, o: 0.6 },   // puckered (oo/w) — U-like
    G: { a: 0.1, i: 0.5, e: 0.0, o: 0.0 },   // teeth-lip (f/v)
    H: { a: 0.5, i: 0.0, e: 0.3, o: 0.0 },   // tongue (l/th)
    X: { a: 0.0, i: 0.0, e: 0.0, o: 0.0 },   // idle/closed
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
