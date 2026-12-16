/* 3D humanlike avatar — Ready Player Me (CC BY-NC-SA 4.0), rendered in three.js.
 *
 * The scaffold model (Ada placeholder from RPM's animation library) has no face
 * blendshapes; a custom avatar downloaded from models.readyplayer.me with
 * ?morphTargets=ARKit,Oculus Visemes unlocks the full face automatically —
 * this driver detects whatever the loaded model offers:
 *
 *   viseme_aa/E/I/O/U/FF/TH/PP/... — Rhubarb viseme lip-sync (same track as before)
 *   eyeBlinkLeft/Right             — natural randomized blinking
 *   mouthSmile/browDown/...        — parametric emotion
 *
 * Always present (bone-driven, model-agnostic):
 *   idle animation retargeted from idle.glb, eye-bone gaze following the mouse,
 *   procedural head sway.
 */

const Avatar = (() => {
  const MODEL_PATH = '/static/models/rpm/ada.glb';
  const IDLE_PATH = '/static/models/rpm/idle.glb';
  let ready = false;

  let renderer, scene, camera, clock;
  let model = null, mixer = null;
  let headBone = null, neckBone = null, leftEye = null, rightEye = null, spineBone = null;
  // Every mesh carrying morphs (head, teeth, eyes in RPM exports share the
  // same target layout — drive them all or the teeth stay shut inside an
  // open mouth). Each entry: {dict, influences}.
  let morphMeshes = [];

  // live state
  const visemeCur = {};      // eased viseme weights
  let visemeTargets = null;  // rhubarb-driven, else null → amplitude fallback
  let ampTarget = 0, ampCur = 0;
  const emoCur = { smile: 0, browDown: 0, cheek: 0 };
  let emoTarget = { smile: 0, browDown: 0, cheek: 0 };
  const mouse = { x: 0, y: 0 };
  let blinkAt = 0, blinkT = -1;

  // ---- framing debug mode ----
  // arrows: shift · +/-: zoom · F: print values to console for baking in
  let frameBase = null;
  const frameAdj = { x: 0, y: 0, z: 0 };
  document.addEventListener('keydown', (ev) => {
    if (ev.target && ev.target.tagName === 'INPUT') return;
    const step = ev.shiftKey ? 0.05 : 0.01;
    let used = true;
    if (ev.key === 'ArrowUp') frameAdj.y += step;
    else if (ev.key === 'ArrowDown') frameAdj.y -= step;
    else if (ev.key === 'ArrowLeft') frameAdj.x -= step;
    else if (ev.key === 'ArrowRight') frameAdj.x += step;
    else if (ev.key === '+' || ev.key === '=') frameAdj.z -= step * 2; // closer
    else if (ev.key === '-' || ev.key === '_') frameAdj.z += step * 2; // farther
    else if (ev.key === 'f' || ev.key === 'F') {
      if (frameBase) console.log('FRAMING:', JSON.stringify({
        x: +(frameBase.x + frameAdj.x).toFixed(3),
        y: +(frameBase.y + frameAdj.y).toFixed(3),
        z: +(frameBase.z + frameAdj.z).toFixed(3),
      }));
    } else used = false;
    if (used) ev.preventDefault();
  });

  // Rhubarb shape → Oculus viseme blendshape (+ jaw fallback weight)
  const VISEME_MAP = {
    A: { viseme_PP: 1.0 },                          // closed (m/b/p)
    B: { viseme_kk: 0.7 },                          // slightly open consonants
    C: { viseme_E: 0.85 },                          // mid open (eh)
    D: { viseme_aa: 1.0 },                          // wide open (aa)
    E: { viseme_O: 0.95 },                          // rounded (oh)
    F: { viseme_U: 0.85 },                          // puckered (oo/w)
    G: { viseme_FF: 0.9 },                          // teeth-lip (f/v)
    H: { viseme_TH: 0.8 },                          // tongue (l/th)
    X: {},                                          // silence
  };

  function hasMorph(name) {
    return morphMeshes.some((m) => m.dict[name] !== undefined);
  }

  function setMorph(name, value) {
    for (const m of morphMeshes) {
      const idx = m.dict[name];
      if (idx !== undefined) m.influences[idx] = value;
    }
  }

  async function init() {
    const container = document.getElementById('avatar-stage');
    if (!container || typeof THREE === 'undefined') return;

    renderer = new THREE.WebGLRenderer({ alpha: true, antialias: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.outputEncoding = THREE.sRGBEncoding;
    container.appendChild(renderer.domElement);

    scene = new THREE.Scene();
    clock = new THREE.Clock();

    // head-and-shoulders portrait framing, like a video call.
    // Height guesses are wrong for every model sooner or later — the real
    // framing is computed from the mesh bounds after load (see frameModel).
    camera = new THREE.PerspectiveCamera(32, 1, 0.05, 20);
    camera.position.set(0, 1.52, 0.75);
    camera.lookAt(0, 1.48, 0);

    // soft studio light — warm key, cool fill
    scene.add(new THREE.HemisphereLight(0xfff5ee, 0x223344, 0.9));
    const key = new THREE.DirectionalLight(0xffffff, 1.1);
    key.position.set(1.2, 2.2, 1.5);
    scene.add(key);
    const rim = new THREE.DirectionalLight(0x8899ff, 0.4);
    rim.position.set(-1.5, 1.8, -1.2);
    scene.add(rim);

    function resize() {
      const w = container.clientWidth, h = container.clientHeight;
      renderer.setSize(w, h);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
    }
    new ResizeObserver(resize).observe(container);
    resize();

    const loader = new THREE.GLTFLoader();
    try {
      const gltf = await new Promise((res, rej) => loader.load(MODEL_PATH, res, undefined, rej));
      model = gltf.scene;
      scene.add(model);

      model.traverse((o) => {
        if (o.isBone) {
          // skeleton-agnostic: RPM uses bare names (Head, LeftEye), Avaturn and
          // Mixamo-derived rigs prefix (mixamorig:Head) — match by suffix
          const n = o.name.toLowerCase();
          if (n.endsWith('head')) headBone = o;
          else if (n.endsWith('neck')) neckBone = o;
          else if (n.endsWith('lefteye')) leftEye = o;
          else if (n.endsWith('righteye')) rightEye = o;
          else if (n.includes('spine')) spineBone = o;  // last match wins → upper chest
        }
        // collect every mesh that carries morph targets
        if (o.morphTargetDictionary && Object.keys(o.morphTargetDictionary).length) {
          morphMeshes.push({ dict: o.morphTargetDictionary, influences: o.morphTargetInfluences });
        }
        if (o.isMesh) o.frustumCulled = false; // skinned mesh bounds are unreliable
      });
    } catch (e) {
      console.error('3D model load failed:', e);
      container.innerHTML = '<div style="color:#777;font-style:italic;padding:40px">(the 3D model failed to load — check console)</div>';
      return;
    }

    // User-verified framing for the current avatar (dialled in live with the
    // control pad, 2026-12-14). If the model is ever swapped, re-tune with the
    // pad and replace these constants.
    frameBase = { x: 0.02, y: 1.482, z: 1.052 };

    // idle animation — retargeted clip. Only binds on the RPM skeleton; on
    // foreign rigs (Avaturn/Mixamo) it fails harmlessly and procedural
    // breathing + sway carry the idle life instead.
    try {
      const idleGltf = await new Promise((res, rej) => loader.load(IDLE_PATH, res, undefined, rej));
      if (idleGltf.animations.length) {
        mixer = new THREE.AnimationMixer(model);
        const action = mixer.clipAction(idleGltf.animations[0]);
        action.play();
      }
    } catch (e) { /* no idle — procedural sway still gives life */ }

    // ---- framing control pad: visible buttons, same adjustments ----
    const pad = document.createElement('div');
    pad.id = 'frame-pad';
    pad.innerHTML = `
      <button data-a="y+" title="up">↑</button>
      <div>
        <button data-a="x-" title="left">←</button>
        <button data-a="z-" title="zoom in">＋</button>
        <button data-a="z+" title="zoom out">－</button>
        <button data-a="x+" title="right">→</button>
      </div>
      <button data-a="y-" title="down">↓</button>
      <button data-a="print" title="print framing to console" style="width:auto;padding:2px 8px;font-size:10px">print</button>`;
    container.style.position = 'relative';
    container.appendChild(pad);
    pad.addEventListener('click', (ev) => {
      const a = ev.target && ev.target.dataset ? ev.target.dataset.a : null;
      if (!a) return;
      const step = 0.02;
      if (a === 'y+') frameAdj.y += step;
      else if (a === 'y-') frameAdj.y -= step;
      else if (a === 'x-') frameAdj.x -= step;
      else if (a === 'x+') frameAdj.x += step;
      else if (a === 'z-') frameAdj.z -= step * 2;
      else if (a === 'z+') frameAdj.z += step * 2;
      else if (a === 'print' && frameBase) {
        const v = {
          x: +(frameBase.x + frameAdj.x).toFixed(3),
          y: +(frameBase.y + frameAdj.y).toFixed(3),
          z: +(frameBase.z + frameAdj.z).toFixed(3),
        };
        console.log('FRAMING:', JSON.stringify(v));
        ev.target.textContent = JSON.stringify(v);
      }
    });

    document.addEventListener('mousemove', (ev) => {
      mouse.x = (ev.clientX / window.innerWidth) * 2 - 1;
      mouse.y = (ev.clientY / window.innerHeight) * 2 - 1;
    });

    renderer.setAnimationLoop(tick);
    ready = true;
  }

  function tick() {
    const dt = clock.getDelta();
    const t = clock.elapsedTime;
    if (mixer) mixer.update(dt);

    // live framing: computed base + keyboard adjustments (debug mode)
    if (frameBase) {
      camera.position.set(
        frameBase.x + frameAdj.x,
        frameBase.y + frameAdj.y,
        Math.max(0.2, frameBase.z + frameAdj.z)
      );
      camera.lookAt(frameBase.x + frameAdj.x, frameBase.y + frameAdj.y, 0);
    }

    // ---- gaze: eyes lead, head follows a little — quintessentially human
    const gazeX = mouse.x * 0.5, gazeY = -mouse.y * 0.3;
    for (const eye of [leftEye, rightEye]) {
      if (!eye) continue;
      eye.rotation.y += (gazeX * 0.6 - eye.rotation.y) * 0.12;
      eye.rotation.x += (gazeY * 0.4 - eye.rotation.x) * 0.12;
    }
    if (headBone) {
      headBone.rotation.y += (mouse.x * 0.22 - headBone.rotation.y) * 0.05;
      headBone.rotation.x += (-mouse.y * 0.10 - headBone.rotation.x) * 0.05;
      // micro-sway on top — never perfectly still
      headBone.rotation.z = Math.sin(t * 0.6) * 0.012;
    }
    // procedural breath — the chest rises slowly, ~14 times a minute at rest
    if (spineBone && !mixer) {
      spineBone.rotation.x = Math.sin(t * 1.5) * 0.008;
    }

    // ---- blinking: randomized intervals, ~140ms lid close-open
    if (blinkT < 0 && t > blinkAt) { blinkT = t; }
    if (blinkT >= 0) {
      const phase = (t - blinkT) / 0.14;
      if (phase >= 1) {
        blinkT = -1;
        blinkAt = t + 1.8 + Math.random() * 3.5;
        setMorph('eyeBlinkLeft', 0); setMorph('eyeBlinkRight', 0);
      } else {
        const w = Math.sin(phase * Math.PI);
        setMorph('eyeBlinkLeft', w); setMorph('eyeBlinkRight', w);
      }
    }

    // ---- lip-sync: viseme morphs if the model has them (custom RPM avatar),
    // else nothing — the scaffold model is faceless, honest degradation
    if (morphMeshes.length) {
      // decay all visemes toward zero, then raise active ones
      const targets = visemeTargets || {};
      ampCur += (ampTarget - ampCur) * 0.5; // loudness envelope — always tracked
      const amp = visemeTargets ? 0 : ampCur;
      for (const key of Object.keys(VISEME_MAP)) {
        for (const morph of Object.keys(VISEME_MAP[key])) {
          visemeCur[morph] = visemeCur[morph] || 0;
        }
      }
      const seen = new Set();
      if (visemeTargets) {
        for (const [morph, w] of Object.entries(visemeTargets)) {
          visemeCur[morph] = (visemeCur[morph] || 0) + (w - (visemeCur[morph] || 0)) * 0.75;
          seen.add(morph);
        }
      } else if (amp > 0.02 && hasMorph('viseme_aa')) {
        // amplitude fallback → open/close on aa
        visemeCur['viseme_aa'] = (visemeCur['viseme_aa'] || 0) + (amp - (visemeCur['viseme_aa'] || 0)) * 0.75;
        seen.add('viseme_aa');
      }
      // Articulation follows loudness: real mouths open wide only on stressed
      // vowels — soft consonants barely move the jaw. Playing visemes at full
      // weight regardless of volume is what made speech look like exaggerated
      // mush. ampCur is fed by the audio analyser every frame (fallback path),
      // reuse it as the articulation envelope.
      const envelope = 0.25 + 0.75 * Math.min(1, ampCur * 1.6);
      // measure how much the mouth is working right now — expressions yield to speech
      let mouthActivity = 0;
      for (const morph of Object.keys(visemeCur)) {
        if (!seen.has(morph)) visemeCur[morph] *= 0.4; // snap back to silence fast
        visemeCur[morph] = Math.max(0, Math.min(1, visemeCur[morph] * (visemeTargets ? envelope : 1)));
        if (visemeCur[morph] < 0.02) visemeCur[morph] = 0;
        setMorph(morph, visemeCur[morph]);
        mouthActivity = Math.max(mouthActivity, visemeCur[morph]);
      }

      // ---- parametric emotion, slow drift like feelings.
      // Speech reshapes the mouth every frame; a frozen grin ON TOP of that is
      // the uncanny part — so emotion yields to articulation, and even at rest
      // the smile stays soft. People smile between sentences, not through them.
      for (const k of ['smile', 'browDown']) {
        emoCur[k] += (emoTarget[k] - emoCur[k]) * 0.05;
      }
      const speechDamp = 1 - Math.min(0.75, mouthActivity * 1.2);
      const smile = Math.min(0.45, emoCur.smile) * speechDamp;
      setMorph('mouthSmileLeft', smile);
      setMorph('mouthSmileRight', smile);
      setMorph('browDownLeft', emoCur.browDown);
      setMorph('browDownRight', emoCur.browDown);
    }

    renderer.render(scene, camera);
  }

  // ---------- public API (identical to the Live2D driver) ----------

  function setExpression(expr) {
    if (!expr) return;
    const display = (expr.display || '').toLowerCase();
    const valence = expr.valence ?? 0;
    let tgt = { smile: 0, browDown: 0 };
    if (/angry|frustrat|irritat/.test(display)) tgt = { smile: 0, browDown: 0.8 };
    else if (/sad|hurt|grief|lonely|frown|disappoint/.test(display)) tgt = { smile: 0, browDown: 0.35 };
    else if (/smile|happy|joy|delight|excited|playful|grin|laugh|warm|love|grateful/.test(display)) tgt = { smile: 0.5, browDown: 0 };
    else if (valence > 0.35) tgt = { smile: 0.35, browDown: 0 };
    else if (valence < -0.35) tgt = { smile: 0, browDown: 0.3 };
    emoTarget = tgt;
  }

  function setMouthOpen(v) {
    ampTarget = Math.max(0, Math.min(1, v * 1.7));
  }

  function setViseme(shape) {
    visemeTargets = VISEME_MAP[shape] || VISEME_MAP.X;
  }
  function clearVisemes() { visemeTargets = null; }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  return { setExpression, setMouthOpen, setViseme, clearVisemes, get ready() { return ready; } };
})();
