const messagesEl = document.getElementById('messages');
const thinkingEl = document.getElementById('thinking');
const inputEl = document.getElementById('input');
const formEl = document.getElementById('input-form');
const sleepBtn = document.getElementById('sleep-btn');

const ws = new WebSocket(`ws://${location.host}/ws`);
let waiting = false;

ws.onmessage = (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.type === 'say') {
    hideThinking();
    addHerMessage(msg.say, msg.inner, false);
  } else if (msg.type === 'idle') {
    if (msg.say) addHerMessage(msg.say, msg.inner, true);
    else if (msg.inner) addSystem(`⟨her mind wanders⟩ ${msg.inner}`);
  } else if (msg.type === 'state') {
    renderState(msg.state);
  } else if (msg.type === 'sleeping') {
    addSystem('she closes her eyes… consolidation may take a minute or two — deep, slow thinking');
  } else if (msg.type === 'slept') {
    sleepBtn.disabled = false;
    let html = `she wakes after ${msg.duration}s of sleep — ${msg.facts_added} facts distilled, ` +
               `${msg.routines_learned} routines learned, ${msg.episodes} memories consolidated`;
    addSystem(html);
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
  addUserMessage(text);
  inputEl.value = '';
  showThinking();
  ws.send(JSON.stringify({ type: 'message', text }));
};

sleepBtn.onclick = () => {
  sleepBtn.disabled = true;
  ws.send(JSON.stringify({ type: 'sleep' }));
};

function addUserMessage(text) {
  const div = document.createElement('div');
  div.className = 'msg user';
  div.innerHTML = `<div class="bubble">${escapeHtml(text)}</div>`;
  messagesEl.appendChild(div);
  scroll();
}

function addHerMessage(say, inner, unprompted) {
  const div = document.createElement('div');
  div.className = 'msg her' + (unprompted ? ' unprompted' : '');
  let html = '';
  if (say) html += `<div class="bubble">${escapeHtml(say)}</div>`;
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
