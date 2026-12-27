// The call page: starts and ends calls, moves audio between the browser and the voice
// server, and turns the server's events into the live view.
//
// The server sends two kinds of WebSocket messages:
//   binary = the bot's voice (16-bit, 16 kHz), played by the speaker worklet
//   text   = JSON events:
//     listening {on}                 you started / finished a turn (Silero VAD + turn rules)
//     user      {text, ears_ms, ears_pieces, language, engine}  what Whisper heard, in which
//                                    language, which Whisper; how long its last piece took
//     tool      {name, args, result} the brain used a tool (birth dates already hidden)
//     bot       {text, model, brain_ms}  the reply, which model wrote it, how long it took
//     latency   {seconds}            silence between you stopping and the bot starting
//     interrupt {}                   you talked over the bot: drop its unplayed audio
//     error     {text}               e.g. "All our lines are busy"

import { Orb } from "/static/orb.js";

const SAMPLE_RATE = 16000;
const $ = (id) => document.getElementById(id);
const escape = (text) => String(text).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

// ---- Icons (simple line drawings, 24x24) ----
const ICONS = {
  mic: '<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10v1a7 7 0 0 0 14 0v-1M12 18v4"/>',
  vad: '<path d="M2 12h3l2-6 4 12 3-9 2 3h6"/>',
  ears: '<path d="M4 6h16M4 12h10M4 18h13"/>',
  brain: '<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/><path d="M19 16.5l.6 1.4 1.4.6-1.4.6-.6 1.4-.6-1.4-1.4-.6 1.4-.6z"/>',
  mouth: '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/><path d="M9 11v2M12 9v6M15 11v2"/>',
  speaker: '<path d="M11 5 6 9H3v6h3l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M18.5 5.5a9 9 0 0 1 0 13"/>',
  calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
  shield: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/><path d="m9 12 2 2 4-4"/>',
  list: '<path d="M9 6h11M9 12h11M9 18h11M4.5 6h.01M4.5 12h.01M4.5 18h.01"/>',
  plus: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M12 13v5M9.5 15.5h5"/>',
  cross: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18m-8 3 4 4m0-4-4 4"/>',
  move: '<path d="M4 12h16m-6-6 6 6-6 6"/>',
  userPlus: '<circle cx="9" cy="8" r="4"/><path d="M2 21a7 7 0 0 1 14 0M19 8v6M16 11h6"/>',
  book: '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20V3H6.5A2.5 2.5 0 0 0 4 5.5z"/><path d="M4 19.5A2.5 2.5 0 0 0 6.5 22H20v-5"/>',
};
const svg = (name) => `<svg viewBox="0 0 24 24">${ICONS[name]}</svg>`;

// ---- The pipeline, in the order a caller's words travel through it ----
const STAGES = [
  { id: "mic", name: "Your mic", role: "16 kHz, 20 ms chunks", icon: "mic", meter: true },
  { id: "vad", name: "Silero VAD", role: "Is someone talking?", icon: "vad" },
  { id: "ears", name: "Whisper", role: "Speech to text", icon: "ears" },
  { id: "brain", name: "Groq LLM", role: "Thinks, uses tools", icon: "brain" },
  { id: "mouth", name: "Piper", role: "Text to speech", icon: "mouth" },
  { id: "speaker", name: "Your speaker", role: "The bot's voice", icon: "speaker", meter: true },
];

const TOOLS = {
  check_availability: { label: "Check free times", icon: "calendar" },
  search_clinic_info: { label: "Search clinic documents", icon: "book" },
  verify_identity: { label: "Verify identity", icon: "shield" },
  register_new_patient: { label: "Register new patient", icon: "userPlus" },
  list_my_appointments: { label: "Look up appointments", icon: "list" },
  book_appointment: { label: "Book appointment", icon: "plus" },
  cancel_appointment: { label: "Cancel appointment", icon: "cross" },
  reschedule_appointment: { label: "Move appointment", icon: "move" },
};

const orb = new Orb($("orb"));
const log = $("log");
let call = null;          // everything about the call in progress (null between calls)
let callEnded = false;
const turns = [];         // timings of every finished turn, for the bar chart
const doctorNames = new Map();
let boardStates = new Map();  // "doctor slot-start" -> "free" / "booked" / "past", to spot changes
// The public demo asks for an access code (the server's /health says whether). It's kept in
// this browser after the first call, so it only has to be typed once.
let needsCode = false;
const CODE_KEY = "riverside-access-code";
$("access-code").value = localStorage.getItem(CODE_KEY) ?? "";

// ======================= Pipeline view =======================

function buildPipeline() {
  $("pipeline").innerHTML = STAGES.map((s, i) => `
    ${i ? '<div class="wire"></div>' : ""}
    <div class="node" data-stage="${s.id}">
      <div class="icon">${svg(s.icon)}</div>
      <div class="label">${s.name}</div>
      <div class="role">${s.role}</div>
      ${s.meter ? '<div class="meter"><i></i></div>' : '<div class="ms">–</div>'}
    </div>`).join("");
}
const node = (id) => document.querySelector(`.node[data-stage="${id}"]`);

function light(id, on) {
  const el = node(id);
  if (el.classList.contains("on") === on) return;
  el.classList.toggle("on", on);
  const wire = el.previousElementSibling;  // the wire INTO this stage glows too
  if (wire?.classList.contains("wire")) {
    wire.style.setProperty("--c", getComputedStyle(el).getPropertyValue("--c"));
    wire.classList.toggle("on", on);
  }
}
function setMs(id, ms) { node(id).querySelector(".ms").textContent = `${ms} ms`; }
function flash(id) {
  const el = node(id);
  el.classList.remove("flash");
  void el.offsetWidth;  // restart the animation
  el.classList.add("flash");
}
function resetPipeline() { STAGES.forEach((s) => light(s.id, false)); }

// ======================= Conversation =======================

function clearLog() { log.replaceChildren(); }

function scrollLog() { log.scrollTop = log.scrollHeight; }

function addMessage(who, text, meta = "") {
  const el = document.createElement("div");
  el.className = `msg ${who}`;
  el.innerHTML = `<div class="avatar"></div><div><div class="bubble"></div>${meta ? `<div class="meta">${meta}</div>` : ""}</div>`;
  el.querySelector(".bubble").textContent = text;  // textContent: the words can never turn into HTML
  log.append(el);
  scrollLog();
}

function addNote(text, kind = "") {
  const el = document.createElement("div");
  el.className = `note ${kind}`;
  el.textContent = text;
  log.append(el);
  scrollLog();
}

const shortModel = (model) => (model || "").split("/").pop();

// Stage 12: Hindi is told apart from English by its script (Devanagari).
const isHindi = (text) => /[\u0900-\u097F]/.test(text);
const LANGUAGE_TAG = { hi: "हिंदी", en: "English" };
const VOICES = { hi: "Priyamvada · हिंदी", en: "Lessac · English" };
const earsName = (engine) => !engine ? "Speech to text"
  : engine.includes("fallback") ? "laptop (cloud used up)"
  : engine.startsWith("whisper") ? `Groq ${engine.replace("whisper-", "")}` : `laptop ${engine}`;

const when = (iso) => iso ? new Date(iso).toLocaleString("en-US", {
  weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
}) : "";

const doctor = (id) => doctorNames.get(Number(id)) ?? `doctor #${id}`;

function describeArgs(name, a) {
  switch (name) {
    case "verify_identity": return `${a.first_name ?? ""} ${a.last_name ?? ""}, date of birth hidden`;
    case "register_new_patient": return `${a.first_name ?? ""} ${a.last_name ?? ""} · date of birth hidden · phone ${a.phone ?? ""}`;
    case "check_availability": return `${doctor(a.doctor_id)} · ${a.date}`;
    case "search_clinic_info": return `"${a.question ?? ""}"`;
    case "book_appointment": return `${doctor(a.doctor_id)} · ${when(a.start)}${a.reason ? ` · "${a.reason}"` : ""}`;
    case "cancel_appointment": return `appointment #${a.appointment_id}`;
    case "reschedule_appointment": return `appointment #${a.appointment_id} → ${when(a.new_start)}`;
    case "list_my_appointments": return "for the verified caller only";
    default: return Object.entries(a).map(([k, v]) => `${k}=${v}`).join(", ");
  }
}

/** What happened, in a word (the badge) and a line (the detail). */
function outcome(r) {
  if (r.error) return { status: "fail", badge: "Refused", detail: r.error };
  if (r.needs_confirmation) return { status: "wait", badge: "Waiting for your yes", detail: "Nothing done yet: reading it back to you first" };
  if ("verified" in r) {
    return r.verified ? { status: "ok", badge: "Verified", detail: r.message }
                      : { status: "fail", badge: "No match", detail: `${r.attempts_left} attempts left on this call` };
  }
  if (r.registered) return { status: "ok", badge: "Registered", detail: r.message };
  if ("found" in r) {  // Stage 13: the clinic's documents (RAG)
    const sources = (r.passages ?? []).map((p) => p.source);
    return r.found
      ? { status: "ok", badge: `${sources.length} source${sources.length === 1 ? "" : "s"}`, detail: sources.join(" · ") }
      : { status: "wait", badge: "Not in our documents", detail: "So it says it doesn't know, instead of guessing" };
  }
  if (r.booked) return { status: "ok", badge: "Booked", detail: `${r.doctor}, ${r.when}`, big: true };
  if (r.cancelled) return { status: "ok", badge: "Cancelled", detail: `${r.doctor}, ${r.when}`, big: true };
  if (r.rescheduled) return { status: "ok", badge: "Moved", detail: `Now ${r.doctor}, ${r.when}`, big: true };
  if ("appointments" in r) {
    const list = Array.isArray(r.appointments) ? r.appointments : [];
    return { status: "ok", badge: `${list.length} found`,
             detail: list.map((a) => `${a.doctor}, ${a.when}`).join(" · ") || "No upcoming appointments" };
  }
  if ("free_times" in r) {
    const free = Array.isArray(r.free_times) ? r.free_times : [];
    return { status: "ok", badge: `${free.length} free`,
             detail: free.length ? `${r.date}: ${free.slice(0, 5).join(", ")}${free.length > 5 ? " ..." : ""}` : `${r.date}: fully booked` };
  }
  return { status: "ok", badge: "Done", detail: "" };
}

function addTool({ name, args, result }) {
  const info = TOOLS[name] ?? { label: name, icon: "list" };
  const out = outcome(result ?? {});
  const el = document.createElement("div");
  el.className = `tool ${out.status}${out.big ? " big" : ""}`;
  el.innerHTML = `
    <div class="ticon">${svg(info.icon)}</div>
    <div class="tname">${escape(info.label)} <span class="badge ${out.status}">${escape(out.badge)}</span></div>
    <div class="targs">${escape(describeArgs(name, args ?? {}))}</div>
    ${out.detail ? `<div class="tdetail">${escape(out.detail)}</div>` : ""}`;
  log.append(el);
  scrollLog();
  return out;
}

// ======================= Turn timings =======================

function finishTurn() {
  const t = call?.turn;
  if (!t || t.drawn || t.total == null || t.mouth == null || t.brain == null) return;
  t.drawn = true;
  turns.push({ listen: Math.max(0, t.total - t.brain - t.mouth), brain: t.brain, mouth: t.mouth, total: t.total });
  drawBars();
}

function drawBars() {
  const shown = turns.slice(-6);
  const scale = Math.max(3000, ...shown.map((t) => t.total));
  const pct = (ms) => (100 * ms / scale).toFixed(1);
  const first = turns.length - shown.length + 1;
  $("bars").innerHTML = shown.map((t, i) => `
    <div class="bar-row">
      <span class="n">#${first + i}</span>
      <div class="bar">
        <i class="s-ears" style="width:${pct(t.listen)}%" title="Turn end + Whisper: ${Math.round(t.listen)} ms"></i>
        <i class="s-brain" style="width:${pct(t.brain)}%" title="LLM + tools: ${t.brain} ms"></i>
        <i class="s-mouth" style="width:${pct(t.mouth)}%" title="Piper, first sound: ${t.mouth} ms"></i>
      </div>
      <span class="total">${(t.total / 1000).toFixed(2)} s</span>
    </div>`).join("");

  const last = turns[turns.length - 1];
  const totals = turns.map((t) => t.total / 1000);
  $("silence").innerHTML = `${(last.total / 1000).toFixed(2)}<small>s</small>`;
  $("silence-sub").textContent = turns.length > 1
    ? `avg ${(totals.reduce((a, b) => a + b) / totals.length).toFixed(2)} s · best ${Math.min(...totals).toFixed(2)} s`
    : "the first measured turn";
}

// ======================= Live schedule =======================

async function loadSchedule(highlight = false) {
  try {
    const response = await fetch("/schedule");
    const data = await response.json();
    if (!response.ok || data.error) throw new Error(data.error ?? response.statusText);
    drawBoard(data, highlight);
  } catch (err) {
    if (!boardStates.size) $("board").innerHTML = `<div class="board-msg">Schedule unavailable: ${escape(err.message)}</div>`;
  }
}

function drawBoard(data, highlight) {
  const todayIso = new Date().toLocaleDateString("en-CA");  // YYYY-MM-DD, local time
  const states = new Map();
  let free = 0, booked = 0, changed = 0;
  const parts = ['<div></div>'];
  for (const day of data.days) {
    const d = new Date(`${day}T12:00`);
    const top = day === todayIso ? "Today" : d.toLocaleDateString("en-US", { weekday: "short" });
    parts.push(`<div class="day${day === todayIso ? " today" : ""}">${top}<b>${d.toLocaleDateString("en-US", { month: "short", day: "numeric" })}</b></div>`);
  }
  for (const doc of data.doctors) {
    doctorNames.set(doc.id, doc.name);
    parts.push(`<div class="doc" title="${escape(doc.name)}">${escape(doc.name)}<span>${escape(doc.specialty)}</span></div>`);
    doc.days.forEach((slots, i) => {
      if (!slots.length) { parts.push('<div class="cell off">off</div>'); return; }
      const ticks = slots.map((s) => {
        const key = `${doc.id} ${s.start}`;  // doctor AND time: doctors share the same times
        states.set(key, s.state);
        if (s.state === "free") free++;
        if (s.state === "booked") booked++;
        const isNew = highlight && boardStates.has(key) && boardStates.get(key) !== s.state;
        if (isNew) changed++;
        return `<i class="s ${s.state}${isNew ? " new" : ""}" title="${escape(doc.name)} · ${data.days[i]} · ${s.time} · ${s.state}"></i>`;
      });
      parts.push(`<div class="cell">${ticks.join("")}</div>`);
    });
  }
  const board = $("board");
  board.style.gridTemplateColumns = `minmax(96px, 132px) repeat(${data.days.length}, minmax(0, 1fr))`;
  board.innerHTML = parts.join("");
  boardStates = states;
  $("sched-hint").textContent = changed
    ? `${changed} slot${changed > 1 ? "s" : ""} just changed`
    : `${free} free · ${booked} booked in the next ${data.days.length} days`;
}

// ======================= Header: lines in use =======================

async function pollLines() {
  try {
    const health = await (await fetch("/health")).json();
    $("lines-dots").innerHTML = Array.from({ length: health.max_calls },
      (_, i) => `<i class="${i < health.active_calls ? "used" : ""}"></i>`).join("");
    $("lines-text").textContent = `${health.active_calls}/${health.max_calls} lines in use`;
    $("lines").classList.toggle("full", health.active_calls >= health.max_calls);
    needsCode = health.needs_code;
    $("access").hidden = !needsCode;
  } catch {
    $("lines-dots").innerHTML = "";
    $("lines-text").textContent = "Voice server offline";
  }
}

function setPill(kind, text) {
  $("pill").className = `pill ${kind}`;
  $("pill-text").textContent = text;
}

// ======================= Events from the server =======================

function onEvent(e) {
  const c = call;
  if (!c) return;
  switch (e.type) {
    case "listening":
      c.listening = e.on;
      light("vad", e.on);
      if (e.on) node("vad").querySelector(".ms").textContent = `turn ${++c.turnCount}`;
      else { c.transcribing = true; light("ears", true); }
      break;

    case "user":
      c.transcribing = false;
      c.thinking = true;
      c.tool = "";
      c.turn = { brain: null, mouth: null, total: null };
      light("vad", false);
      light("ears", false);
      light("brain", true);
      if (e.ears_ms) setMs("ears", e.ears_ms);
      if (e.engine) node("ears").querySelector(".role").textContent = earsName(e.engine);
      addMessage("you", e.text, [
        e.language ? `<span class="lang">${LANGUAGE_TAG[e.language] ?? escape(e.language)}</span>` : "",
        e.ears_ms ? `Whisper <b>${e.ears_ms} ms</b>` : "",
        e.ears_pieces > 1 ? `heard in ${e.ears_pieces} pieces` : "",
      ].filter(Boolean).join(" · "));
      break;

    case "tool": {
      const out = addTool(e);
      c.tool = TOOLS[e.name]?.label ?? e.name;
      flash("brain");
      if (out.big) loadSchedule(true);  // booked / cancelled / moved: show it on the board
      break;
    }

    case "bot":
      c.thinking = false;
      light("brain", false);
      if (e.brain_ms != null) { setMs("brain", e.brain_ms); c.turn.brain = e.brain_ms; }
      if (e.model) node("brain").querySelector(".role").textContent = shortModel(e.model);
      light("mouth", true);
      node("mouth").querySelector(".role").textContent = VOICES[isHindi(e.text) ? "hi" : "en"];
      c.botAt = performance.now();
      c.awaitingFirstSound = true;
      addMessage("bot", e.text, [
        isHindi(e.text) ? `<span class="lang">${LANGUAGE_TAG.hi}</span>` : "",
        e.model ? `${escape(shortModel(e.model))} · <b>${e.brain_ms} ms</b>` : "",
      ].filter(Boolean).join(" · "));
      break;

    case "latency":
      c.turn.total = e.seconds * 1000;
      finishTurn();
      break;

    case "interrupt":
      if (c.botPlaying) addNote("You interrupted, so the receptionist stopped talking", "cut");
      c.speaker.port.postMessage("clear");  // throw away audio that hasn't played yet
      c.awaitingFirstSound = false;
      light("mouth", false);
      break;

    case "error":
      addNote(e.text, "error");
      if (/busy/i.test(e.text)) setPill("error", "Lines busy");
      if (e.reason === "access_code") {
        setPill("error", "Wrong access code");
        localStorage.removeItem(CODE_KEY);
        $("access-code").value = "";
        $("access-code").classList.add("wrong");
        $("access-code").focus();
      }
      break;
  }
}

function onAudio(data) {
  const c = call;
  if (!c) return;
  if (c.awaitingFirstSound) {
    c.awaitingFirstSound = false;
    const ms = Math.round(performance.now() - c.botAt);
    setMs("mouth", ms);
    c.turn.mouth = ms;
    light("mouth", false);
    finishTurn();
  }
  c.speaker.port.postMessage(data, [data]);
}

// ======================= Starting and ending a call =======================

async function startCall() {
  const code = $("access-code").value.trim();
  if (needsCode && !code) {
    addNote("This demo needs an access code. Type it in the box above the green button.", "error");
    $("access-code").focus();
    return;
  }
  callEnded = false;
  call = { open: false, turn: {}, muted: false, turnCount: 0 };
  $("call").disabled = true;
  $("timer").textContent = "00:00";
  setPill("connecting", "Connecting");

  // One audio context at 16 kHz: the browser converts the mic to 16 kHz for us.
  const ctx = new AudioContext({ sampleRate: SAMPLE_RATE });
  await ctx.audioWorklet.addModule("/static/worklets.js");
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
  const source = ctx.createMediaStreamSource(stream);
  const capture = new AudioWorkletNode(ctx, "mic-capture");
  const speaker = new AudioWorkletNode(ctx, "speaker");
  // Two "analysers" measure loudness and pitch bands for the orb and the meters.
  const micAnalyser = Object.assign(ctx.createAnalyser(), { fftSize: 512, smoothingTimeConstant: 0.6 });
  const botAnalyser = Object.assign(ctx.createAnalyser(), { fftSize: 512, smoothingTimeConstant: 0.6 });
  source.connect(capture);                 // mic -> server (NOT to your speakers)
  source.connect(micAnalyser);
  speaker.connect(ctx.destination);        // bot -> your speakers
  speaker.connect(botAnalyser);
  speaker.port.onmessage = (e) => { if (call) call.botPlaying = e.data.playing; };

  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  ws.binaryType = "arraybuffer";
  Object.assign(call, { ctx, stream, speaker, micAnalyser, botAnalyser, ws });

  // Mic audio only flows once the call is open, so the "hello" below is always the first message.
  capture.port.onmessage = (e) => { if (call?.open && ws.readyState === WebSocket.OPEN) ws.send(e.data); };
  ws.onmessage = (e) => (typeof e.data === "string" ? onEvent(JSON.parse(e.data)) : onAudio(e.data));
  ws.onopen = () => {
    // The first message carries the access code (the laptop's server simply ignores it).
    ws.send(JSON.stringify({ type: "hello", code }));
    if (code) localStorage.setItem(CODE_KEY, code);
    clearLog();
    call.open = true;
    call.startedAt = performance.now();
    $("call").classList.add("hangup");
    $("call").setAttribute("aria-label", "Hang up");
    $("call").disabled = false;
    $("mute").disabled = false;
    setPill("live", "Live · 00:00");
    pollLines();
  };
  ws.onclose = () => endCall(false);
  ws.onerror = () => addNote("Couldn't connect to the voice server.", "error");
}

function endCall(closeSocket = true) {
  const c = call;
  if (!c) return;
  call = null;
  callEnded = true;
  if (closeSocket && c.ws?.readyState === WebSocket.OPEN) c.ws.close();
  c.stream?.getTracks().forEach((t) => t.stop());
  c.ctx?.close();
  resetPipeline();
  $("call").classList.remove("hangup");
  $("call").setAttribute("aria-label", "Start call");
  $("call").disabled = false;
  $("mute").disabled = true;
  $("mute").classList.remove("muted");
  if (!$("pill").classList.contains("error")) setPill("", "Call ended");
  setTimeout(pollLines, 500);
}

$("call").addEventListener("click", () => {
  if (call) return endCall();
  startCall().catch((err) => {
    addNote(`Couldn't start the call: ${err.message}`, "error");
    setPill("error", "No microphone");
    endCall();
  });
});

// Pressing Enter in the access-code box is the same as pressing the green button.
$("access").addEventListener("submit", (e) => { e.preventDefault(); if (!call) $("call").click(); });
$("access-code").addEventListener("input", () => $("access-code").classList.remove("wrong"));

$("mute").addEventListener("click", () => {
  if (!call?.stream) return;
  call.muted = !call.muted;
  call.stream.getAudioTracks().forEach((t) => { t.enabled = !call.muted; });
  $("mute").classList.toggle("muted", call.muted);
  $("mute").setAttribute("aria-label", call.muted ? "Unmute microphone" : "Mute microphone");
});

// ======================= The animation loop =======================

const wave = new Float32Array(512);
const bands = new Uint8Array(256);

/** Loudness from 0 to 1, with the quiet background hum taken off. */
function loudness(analyser) {
  analyser.getFloatTimeDomainData(wave);
  let sum = 0;
  for (const v of wave) sum += v * v;
  return Math.max(0, Math.min(1, (Math.sqrt(Math.sqrt(sum / wave.length)) - 0.06) * 2.4));
}

function setState(state, main, sub) {
  $("orb").closest(".stage").dataset.state = state;
  orb.setState(state);
  if ($("state-main").textContent !== main) $("state-main").textContent = main;
  if ($("state-sub").textContent !== sub) $("state-sub").textContent = sub;
}

function tick() {
  const c = call;
  if (!c) {
    orb.setSound(0, null);
    setState("idle", callEnded ? "Call ended" : "Ready when you are",
             callEnded ? "Press the green button to call again" : "Press the green button and start talking");
  } else if (!c.open) {
    setState("connecting", "Connecting...", "Starting your microphone and the call");
  } else {
    const mic = c.muted ? 0 : loudness(c.micAnalyser);
    const bot = loudness(c.botAnalyser);
    node("mic").querySelector(".meter i").style.width = `${mic * 100}%`;
    node("speaker").querySelector(".meter i").style.width = `${bot * 100}%`;
    light("mic", mic > 0.15);
    light("speaker", !!c.botPlaying);

    if (c.botPlaying) {
      c.botAnalyser.getByteFrequencyData(bands);
      orb.setSound(bot, bands);
      setState("speaking", "Speaking", "Talk over it any time to interrupt");
    } else if (c.thinking || c.transcribing) {
      orb.setSound(0.05, null);
      setState("thinking", c.tool ? "Working on it" : c.transcribing ? "Transcribing" : "Thinking",
               c.tool ? `Tool: ${c.tool}` : c.transcribing ? "Whisper is turning your words into text" : "Asking the language model");
    } else {
      c.micAnalyser.getByteFrequencyData(bands);
      orb.setSound(mic, bands);
      setState("listening", c.listening ? "Listening" : "Your turn",
               c.muted ? "Your microphone is muted" : c.listening ? "Go ahead, I'm all ears" : "Say something to the receptionist");
    }
    const seconds = Math.floor((performance.now() - c.startedAt) / 1000);
    const clock = `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
    $("timer").textContent = clock;
    if ($("pill").classList.contains("live")) $("pill-text").textContent = `Live · ${clock}`;
  }
  requestAnimationFrame(tick);
}

// ======================= Start =======================

buildPipeline();
loadSchedule();
pollLines();
setInterval(pollLines, 4000);
setInterval(() => { if (!call) loadSchedule(true); }, 30000);  // pick up bookings from other calls
requestAnimationFrame(tick);
