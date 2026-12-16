/* Cognitive Construct — frontend app: chat, voice loop, avatar wiring.
 *
 * Voice loop: mic captured as raw PCM (AudioWorklet), energy-based VAD
 * endpoints utterances in the browser, complete PCM utterance sent over
 * the websocket as a binary frame. Her replies arrive as JSON followed by
 * a WAV binary frame; playback runs through an analyser node whose RMS
 * amplitude drives the avatar's mouth (lip-sync v1, Megaplan SS6).
 */

const messagesEl = document.getElementById('messages');
const thinkingEl = document.getElementById('thinking');
const inputEl = document.getElementById('input');
const formEl = document.getElementById('input-form');
const sleepBtn = document.getElementById('sleep-btn');
const micBtn = document.getElementById('mic-btn');
const micStatus = document.getElementById('mic-status');
const pauseBtn = document.getElementById('pause-btn');

// Hush control: stop current speech immediately and tell the server to
// suppress unprompted idle speech. She still answers when spoken to.
pauseBtn.addEventListener('click', () => {
  paused = !paused;
  pauseBtn.textContent = paused ? '▶ resume' : '⏸ hush';
  pauseBtn.classList.toggle('active', paused);
  if (paused) stopPlayback();
  if (ws.readyState === 1) ws.send(JSON.stringify({ type: 'pause', paused }));
});

const ws = new WebSocket(`ws://${location.host}/ws`);
ws.binaryType = 'arraybuffer';
let waiting = false;
let paused = false; // user hushed her — no unprompted speech, audio dropped

// ---------- audio playback + lip-sync ----------
// Speech arrives sentence by sentence: an {type:'audio', utt, seq, cues}
// header followed by its WAV frame. Chunks queue and play back-to-back, so
// her first sentence starts while later ones are still being synthesized.
const audioCtx = new (window.AudioContext || window.webkitAudioContext)();
let currentSource = null;
let analyser = null;
let playing = false;

let audioHeader = null;      // header awaiting its wav frame
const audioQueue = [];       // [{utt, cues, decoded: Promise<AudioBuffer>}]
const droppedUtts = new Set();
let currentUtt = null;
let startedUtts = new Set(); // utterances whose first chunk has begun

function enqueueAudio(header, arraybuffer) {
  if (droppedUtts.has(header.utt)) return;
  audioQueue.push({
    utt: header.utt,
    cues: header.cues || [],
    decoded: audioCtx.decodeAudioData(arraybuffer.slice(0)),
  });
  if (!playing) playNext();
}

async function playNext() {
  if (playing || !audioQueue.length) return;
  const item = audioQueue.shift();
  playing = true;   // claim the channel while decoding
  let buffer;
  try { buffer = await item.decoded; } catch (e) { playing = false; playNext(); return; }
  if (droppedUtts.has(item.utt)) { playing = false; playNext(); return; }

  const src = audioCtx.createBufferSource();
  src.buffer = buffer;
  analyser = audioCtx.createAnalyser();
  analyser.fftSize = 512;
  src.connect(analyser);
  analyser.connect(audioCtx.destination);
  src.start();
  currentSource = src;
  currentUtt = item.utt;

  // her words appear exactly when her voice begins
  if (!startedUtts.has(item.utt)) { startedUtts.add(item.utt); flushPendingSay(); }

  // amplitude sampling ALWAYS runs — even in viseme mode the 3D driver
  // uses the loudness envelope to modulate articulation intensity
  lipSyncLoop();
  if (item.cues.length) visemePlayback(item.cues, audioCtx.currentTime, src);
  else if (Avatar.clearVisemes) Avatar.clearVisemes();

  src.onended = () => {
    if (currentSource !== src) return; // stopped/replaced
    currentSource = null;
    playing = false;
    Avatar.setMouthOpen(0);
    if (Avatar.setViseme) Avatar.setViseme('X');
    playNext();
  };
}

// Drive the mouth from the timed viseme track, using the audio clock
function visemePlayback(cues, startTime, src) {
  function step() {
    if (!playing || currentSource !== src) return;
    const t = audioCtx.currentTime - startTime;
    let shape = 'X';
    for (const c of cues) {
      if (t >= c.start && t < c.end) { shape = c.shape; break; }
      if (c.start > t) break;
    }
    Avatar.setViseme(shape);
    requestAnimationFrame(step);
  }
  step();
}

// Silence her: stop the current clip and drop everything still queued or in
// flight for those utterances. notifyServer=true also cancels synthesis.
function stopPlayback(notifyServer = false) {
  if (currentUtt != null) droppedUtts.add(currentUtt);
  for (const item of audioQueue) droppedUtts.add(item.utt);
  if (audioHeader) droppedUtts.add(audioHeader.utt);
  audioQueue.length = 0;
  if (currentSource) {
    const src = currentSource;
    currentSource = null;
    try { src.stop(); } catch (e) {}
  }
  playing = false;
  Avatar.setMouthOpen(0);
  if (Avatar.setViseme) Avatar.setViseme('X');
  if (notifyServer && ws.readyState === 1) ws.send(JSON.stringify({ type: 'interrupt' }));
}

const timeBuf = new Uint8Array(512);
function lipSyncLoop() {
  if (!playing || !analyser) { Avatar.setMouthOpen(0); return; }
  analyser.getByteTimeDomainData(timeBuf);
  let sum = 0;
  for (let i = 0; i < timeBuf.length; i++) {
    const v = (timeBuf[i] - 128) / 128;
    sum += v * v;
  }
  const rms = Math.sqrt(sum / timeBuf.length);
  Avatar.setMouthOpen(Math.min(1, rms * 5));
  requestAnimationFrame(lipSyncLoop);
}

// ---------- text/voice synchronization ----------
// Her words are generated seconds before the voice finishes synthesizing.
// Hold the text bubble back until the audio actually arrives, so reading
// and hearing happen together — like watching a person speak.
let pendingSay = null;   // {msg, unprompted, timer}

function flushPendingSay() {
  if (!pendingSay) return;
  hideThinking();
  clearTimeout(pendingSay.timer);
  const { msg, unprompted } = pendingSay;
  pendingSay = null;
  if (msg.say || msg.inner) addHerMessage(msg.say, msg.inner, unprompted);
  if (msg.expression) Avatar.setExpression(msg.expression);
  if (msg.whiteboard) Whiteboard.render(msg.whiteboard);
}

function holdSayUntilVoice(msg, unprompted) {
  if (pendingSay) flushPendingSay(); // never let two utterances queue up
  const voiceExpected = msg.say && !paused;
  if (!voiceExpected) {
    hideThinking();
    // silence-only inner life, or hushed audio — nothing to wait for
    if (msg.say) addHerMessage(msg.say, msg.inner, unprompted);
    else if (msg.inner) addSystem(`⟨her mind wanders⟩ ${msg.inner}`);
    if (msg.expression) Avatar.setExpression(msg.expression);
    if (msg.whiteboard) Whiteboard.render(msg.whiteboard);
    return;
  }
  pendingSay = msg ? { msg, unprompted, timer: setTimeout(flushPendingSay, 12000) } : null;
}

// ---------- websocket ----------
ws.onmessage = (ev) => {
  if (ev.data instanceof ArrayBuffer) {
    const header = audioHeader;
    audioHeader = null;
    if (header && !paused) enqueueAudio(header, ev.data);
    else flushPendingSay();
    return;
  }
  const msg = JSON.parse(ev.data);

  if (msg.type === 'say') {
    holdSayUntilVoice(msg, false);
  } else if (msg.type === 'idle') {
    holdSayUntilVoice(msg, true);
  } else if (msg.type === 'audio') {
    audioHeader = msg;
  } else if (msg.type === 'error') {
    hideThinking();
    addSystem(`⟨${escapeHtml(msg.error || 'something went wrong')}⟩`);
  } else if (msg.type === 'hearing') {
    micStatus.textContent = 'she is listening…';
  } else if (msg.type === 'heard') {
    micStatus.textContent = '';
    if (msg.text) addUserMessage(msg.text, true);
  } else if (msg.type === 'stt_error') {
    micStatus.textContent = '';
    addSystem(`⟨she couldn't quite hear that⟩`);
  } else if (msg.type === 'state') {
    renderState(msg.state);
    if (msg.state && msg.state.affect) {
      // affect-colored expression even between utterances
    }
  } else if (msg.type === 'sleeping') {
    addSystem('she closes her eyes… consolidation may take a minute or two — deep, slow thinking');
  } else if (msg.type === 'slept') {
    sleepBtn.disabled = false;
    addSystem(`she wakes after ${msg.duration}s of sleep — ${msg.facts_added} facts distilled, ` +
              `${msg.routines_learned} routines learned, ${msg.episodes} memories consolidated`);
    if (msg.trait_drift && Object.values(msg.trait_drift).some(v => Math.abs(v) > 0.001)) {
      addSystem(`⟨her personality shifted in the night⟩ ${JSON.stringify(msg.trait_drift)}`);
    }
    if (msg.dream) addSystem(`⟨she dreamed⟩ <span class="dream">${escapeHtml(msg.dream)}</span>`, true);
  }
};

ws.onclose = () => addSystem('connection lost — she has gone quiet. reload the page.');

formEl.onsubmit = (e) => {
  e.preventDefault();
  const text = inputEl.value.trim();
  if (!text || waiting) return;
  stopPlayback(true);
  if (pendingSay) flushPendingSay();
  addUserMessage(text);
  inputEl.value = '';
  showThinking();
  ws.send(JSON.stringify({ type: 'message', text }));
};

sleepBtn.onclick = () => {
  sleepBtn.disabled = true;
  ws.send(JSON.stringify({ type: 'sleep' }));
};

// ---------- microphone: PCM capture + energy VAD ----------
let micOn = false;
let micStream = null;
let micNode = null;
let speechBuf = [];
let inSpeech = false;
let silenceFrames = 0;
let speechFrames = 0;

const VAD_START_RMS = 0.02;   // speech onset threshold
const VAD_END_RMS = 0.012;    // lower release threshold (hysteresis)
const SILENCE_FRAMES_END = 18; // ~0.8s of silence ends the utterance
const MIN_SPEECH_FRAMES = 8;  // ignore clicks shorter than ~0.35s

const workletSrc = `
class PCMWorklet extends AudioWorkletProcessor {
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (ch) port.postMessage(ch.slice(0));
    return true;
  }
}
registerProcessor('pcm-worklet', PCMWorklet);
`;

async function startMic() {
  micStream = await navigator.mediaDevices.getUserMedia({ audio: true });
  const ctx = new AudioContext({ sampleRate: 16000 });
  const blob = new Blob([workletSrc], { type: 'application/javascript' });
  await ctx.audioWorklet.addModule(URL.createObjectURL(blob));
  const src = ctx.createMediaStreamSource(micStream);
  micNode = new AudioWorkletNode(ctx, 'pcm-worklet');
  micNode.port.onmessage = (ev) => handlePCM(ev.data);
  src.connect(micNode);
  micOn = true;
  micBtn.textContent = '🎙 listening…';
  micBtn.classList.add('active');
  micStatus.textContent = 'mic live — just talk';
  window._micCtx = ctx;
}

function stopMic() {
  micOn = false;
  if (micNode) micNode.disconnect();
  if (micStream) micStream.getTracks().forEach(t => t.stop());
  if (window._micCtx) window._micCtx.close();
  micBtn.textContent = '🎙 speak to her';
  micBtn.classList.remove('active');
  micStatus.textContent = '';
}

function handlePCM(float32) {
  if (!micOn) return;
  // RMS energy of this frame
  let sum = 0;
  for (let i = 0; i < float32.length; i++) sum += float32[i] * float32[i];
  const rms = Math.sqrt(sum / float32.length);

  if (!inSpeech && rms > VAD_START_RMS) {
    speechFrames++;
    if (speechFrames >= 3) {
      inSpeech = true;
      speechBuf = [];
      silenceFrames = 0;
      if (playing || audioQueue.length) stopPlayback(true);  // barge-in: she stops when you speak
      micStatus.textContent = 'hearing you…';
    }
  }
  if (inSpeech) {
    speechBuf.push(float32);
    if (rms < VAD_END_RMS) {
      silenceFrames++;
      if (silenceFrames >= SILENCE_FRAMES_END) {
        // utterance complete — ship it
        const total = speechBuf.reduce((n, b) => n + b.length, 0);
        const merged = new Float32Array(total);
        let off = 0;
        for (const b of speechBuf) { merged.set(b, off); off += b.length; }
        if (speechBuf.length >= MIN_SPEECH_FRAMES && ws.readyState === 1) {
          const pcm16 = new Int16Array(merged.length);
          for (let i = 0; i < merged.length; i++) {
            pcm16[i] = Math.max(-32768, Math.min(32767, merged[i] * 32768));
          }
          ws.send(pcm16.buffer);
          showThinking();
        }
        inSpeech = false;
        speechFrames = 0;
        speechBuf = [];
        silenceFrames = 0;
        micStatus.textContent = 'mic live — just talk';
      }
    } else {
      silenceFrames = 0;
    }
  } else if (rms <= VAD_START_RMS) {
    speechFrames = 0;
  }
}

micBtn.onclick = async () => {
  if (audioCtx.state === 'suspended') audioCtx.resume();
  if (micOn) stopMic();
  else {
    try { await startMic(); }
    catch (e) { micStatus.textContent = 'mic denied: ' + e.message; }
  }
};

// ---------- rich rendering: markdown + LaTeX math ----------
// Pipeline matters: extract math FIRST (its underscores/braces would otherwise
// be mangled as markdown), escape HTML in the remaining text (safety), run the
// markdown renderer, then substitute math back as rendered KaTeX.
function renderRich(text) {
  if (typeof marked === 'undefined' || typeof katex === 'undefined') return escapeHtml(text);
  const math = [];
  let s = String(text);
  s = s.replace(/\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)|\$([^$\n]+?)\$/g,
    (m, dd, db, il, d) => {
      const tex = dd ?? db ?? il ?? d;
      const display = (dd != null || db != null);
      math.push({ tex, display });
      return '@@MATH' + (math.length - 1) + '@@';
    });
  let html;
  try {
    html = marked.parse(escapeHtml(s), { breaks: true });
  } catch (e) {
    return escapeHtml(text);
  }
  return html.replace(/@@MATH(\d+)@@/g, (m, i) => {
    const item = math[+i];
    if (!item) return m;
    try {
      return katex.renderToString(item.tex, { displayMode: item.display, throwOnError: false });
    } catch (e) {
      return escapeHtml(item.tex);
    }
  });
}

// ---------- chat rendering ----------
function addUserMessage(text, spoken = false) {
  const div = document.createElement('div');
  div.className = 'msg user';
  div.innerHTML = `<div class="bubble">${renderRich(text)}${spoken ? ' <span class="spoken-tag">🎙</span>' : ''}</div>`;
  messagesEl.appendChild(div);
  scroll();
}

function addHerMessage(say, inner, unprompted) {
  const div = document.createElement('div');
  div.className = 'msg her' + (unprompted ? ' unprompted' : '');
  let html = '';
  if (say) html += `<div class="bubble">${renderRich(say)}</div>`;
  else html += `<div class="bubble" style="opacity:0.6"><i>*she is silent*</i></div>`;
  if (inner) html += `<div class="inner">${escapeHtml(inner)}</div>`;
  div.innerHTML = html;
  messagesEl.appendChild(div);
  scroll();
}

function addSystem(text, isHtml = false) {
  const div = document.createElement('div');
  div.className = 'msg system';
  div.innerHTML = isHtml ? text : escapeHtml(text);
  messagesEl.appendChild(div);
  scroll();
}

function renderState(st) {
  if (!st) return;
  if (st.name) document.getElementById('mind-name').textContent = st.name;
  document.getElementById('state-affect').textContent = st.affect || '—';
  document.getElementById('state-drives').textContent = st.drives || '—';
  document.getElementById('state-memory').textContent =
    `${st.episodes ?? 0} episodes · ${st.facts ?? 0} facts · ${st.routines ?? 0} routines`;
  if (st.traits) {
    document.getElementById('state-traits').textContent =
      Object.entries(st.traits).map(([k, v]) => `${k.slice(0, 3)} ${v.toFixed(2)}`).join('  ');
  }
  document.getElementById('state-narrative').textContent = st.narrative_self || '(she has not slept yet — no story written)';
}

function showThinking() { waiting = true; thinkingEl.classList.remove('hidden'); scroll(); }
function hideThinking() { waiting = false; thinkingEl.classList.add('hidden'); }
function scroll() { messagesEl.scrollTop = messagesEl.scrollHeight; }
function escapeHtml(s) {
  const d = document.createElement('div');
  d.textContent = s == null ? '' : String(s);
  return d.innerHTML;
}
