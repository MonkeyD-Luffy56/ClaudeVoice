"use strict";
// Claude Voice phone app: a remote for the assistant running on your PC.

const $ = (id) => document.getElementById(id);
const KEY = "claudeVoiceToken";

// -- login: type the one-time code shown on the PC; the PC answers with this phone's key
$("pairForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const code = $("otp").value.replace(/\D/g, "");
  if (code.length !== 6) { $("pairMsg").textContent = "The code has 6 digits."; return; }
  $("pairMsg").textContent = "checking…";
  try {
    const res = await fetch("/api/pair", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code }), cache: "no-store" });
    const j = await res.json();
    if (!res.ok || !j.token) { $("pairMsg").textContent = j.error || "That didn't work."; $("otp").value = ""; return; }
    localStorage.setItem(KEY, j.token);
    location.reload();
  } catch (err) {
    $("pairMsg").textContent = "Can't reach the PC. Same Wi-Fi? Is the mascot running?";
  }
});
const token = () => localStorage.getItem(KEY) || "";

async function api(path, opts = {}) {
  const headers = Object.assign({ "X-Token": token() }, opts.headers || {});
  const res = await fetch(path, Object.assign({}, opts, { headers, cache: "no-store" }));
  if (res.status === 401) { showPair(); throw new Error("not paired"); }
  return res;
}
const getJSON = async (p) => (await api(p)).json();
const postJSON = async (p, body) =>
  (await api(p, { method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json" } })).json();

function showPair() { $("pair").hidden = false; setTimeout(() => $("otp").focus(), 50); }

// -- chat log -----------------------------------------------------------------------------------
const log = $("log");
const stamp = () => new Date().toTimeString().slice(0, 8);
function addMsg(kind, text, typewriter = false) {
  const div = document.createElement("div");
  div.className = "msg " + kind;
  const meta = document.createElement("span");
  meta.className = "meta";
  meta.textContent = (kind === "ai" ? "CLAUDE" : kind === "you" ? "YOU" : "SYS") + " · " + stamp();
  const body = document.createElement("span");
  body.className = "body";
  div.append(meta, body);
  log.append(div);
  if (kind === "ai" && typeof onNewMessage === "function") onNewMessage(div);
  if (!typewriter) { body.textContent = text; log.scrollTop = log.scrollHeight; return; }
  body.classList.add("cursor");
  let i = 0;
  const step = () => {
    i = Math.min(text.length, i + 2);
    body.textContent = text.slice(0, i);
    log.scrollTop = log.scrollHeight;
    if (i < text.length) setTimeout(step, 16); else body.classList.remove("cursor");
  };
  step();
}

// -- mascot: roams the whole app at 30 fps (same pixel sprite as the desktop one) ----------------------
// It walks along the bottom, hops onto chat messages and reads them, rides along when you scroll,
// can be dragged and thrown, and slides around when you tilt the phone (if you turn that on).
const cv = $("mascot"), ctx = cv.getContext("2d");
const hit = $("mascotHit");
let sprites = null;
const S = 5, W = 18, H = 14, FEET = 12, HALF = 5 * S, G = 2400;
const mascot = {
  state: "idle", pc: {}, x: 0, y: 0, vx: 0, vy: 0, mode: "air", plat: null, platOff: 0, facing: -1,
  act: "idle", actUntil: 0, actStart: 0, targetX: 0, targetEl: null, landT: -1, happyUntil: 0,
  blinkAt: 0, blinkUntil: 0, mouthAt: 0, mouth: 1, lastInput: 0, tilt: 0, drag: null,
};
function setState(s) {
  mascot.state = s;
  mascot.lastInput = performance.now() / 1000;
  $("status").textContent = { idle: "standing by", listening: "listening…", thinking: "analyzing…", speaking: "responding",
    acting: "executing", offline: "pc offline", waking: "pc waking up…" }[s] || s;
  if (s === "listening") jumpToFloor($("mic").getBoundingClientRect().left - 30);
}

function resize() {
  const d = window.devicePixelRatio || 1;
  cv.width = innerWidth * d; cv.height = innerHeight * d;
  cv.style.width = innerWidth + "px"; cv.style.height = innerHeight + "px";
  ctx.setTransform(d, 0, 0, d, 0, 0);
  ctx.imageSmoothingEnabled = false;
}
addEventListener("resize", resize);
resize();
mascot.x = innerWidth * 0.7; mascot.y = 80;

const floorY = () => $("chips").getBoundingClientRect().top;
function platRect(el) {
  if (!el || !el.isConnected) return null;
  const r = el.getBoundingClientRect(), lr = log.getBoundingClientRect();
  if (r.top < lr.top + FEET * S - 4 || r.top > floorY() - 20 || r.width < HALF * 3) return null;
  return r;
}
const visibleMsgs = () => [...log.querySelectorAll(".msg")].filter((m) => platRect(m));
const setAct = (a, secs) => { const t = performance.now() / 1000; mascot.act = a; mascot.actUntil = t + secs; mascot.actStart = t; };

function jump(tx, ty, el) {
  if (mascot.mode === "held") return;
  const apex = Math.min(mascot.y, ty) - 70;
  const vy0 = -Math.sqrt(2 * G * Math.max(mascot.y - apex, 1));
  const t = -vy0 / G + Math.sqrt(2 * Math.max(ty - apex, 1) / G);
  mascot.vx = (tx - mascot.x) / t; mascot.vy = vy0;
  mascot.mode = "crouch"; mascot.crouchT = performance.now() / 1000;
  mascot.targetEl = el; mascot.plat = null;
  mascot.facing = Math.sign(mascot.vx) || mascot.facing;
}
function jumpToEl(el) {
  const r = platRect(el);
  if (!r) return false;
  jump(Math.min(Math.max(r.left + HALF + Math.random() * (r.width - 2 * HALF), r.left + HALF), r.right - HALF), r.top, el);
  return true;
}
function jumpToFloor(x) {
  if (mascot.mode === "ground" && !mascot.plat) { mascot.targetX = x; setAct("walk", 4); return; }
  jump(Math.min(Math.max(x, HALF), innerWidth - HALF), floorY(), null);
}
function hop(v = -520) {
  if (mascot.mode !== "ground") return;
  mascot.vx = 0; mascot.vy = v; mascot.mode = "crouch"; mascot.crouchT = performance.now() / 1000;
  mascot.targetEl = mascot.plat;
}
function onNewMessage(el) {  // a reply arrived: go and sit on it while it's read out
  setTimeout(() => { if (mascot.mode === "ground" && jumpToEl(el)) setAct("read", 6); }, 150);
}

function step(t, dt) {
  const m = mascot;
  if (m.mode === "held") return;
  if (m.mode === "crouch") {
    if (t - m.crouchT > 0.11) m.mode = "air";
    return;
  }
  if (m.mode === "air") {
    const prev = m.y;
    m.vy += G * dt; m.x += m.vx * dt; m.y += m.vy * dt;
    if (m.x < HALF || m.x > innerWidth - HALF) { m.x = Math.min(Math.max(m.x, HALF), innerWidth - HALF); m.vx *= -0.5; }
    if (m.vy > 0) {
      const cands = m.targetEl ? [m.targetEl] : visibleMsgs();
      for (const el of cands) {
        const r = platRect(el);
        if (r && prev <= r.top && r.top <= m.y && m.x >= r.left + HALF * 0.5 && m.x <= r.right - HALF * 0.5) return land(el, r, t);
      }
      if (m.y >= floorY()) return land(null, null, t);
    }
    if (m.y > innerHeight + 200) { m.x = innerWidth * 0.5; m.y = 60; m.vy = 0; }
    return;
  }
  // on the ground (floor or a message)
  let lo = HALF, hi = innerWidth - HALF;
  if (m.plat) {
    const r = platRect(m.plat);
    if (!r) { m.mode = "air"; m.vx = 0; m.vy = 0; m.plat = null; m.targetEl = null; return; }
    m.y = r.top; m.x = r.left + m.platOff; lo = r.left + HALF; hi = r.right - HALF;
  } else m.y = floorY();
  m.x = Math.min(Math.max(m.x, lo), hi);
  if (Math.abs(m.tilt) > 18 && m.state === "idle") {  // phone tilted: slide that way
    m.x += Math.sign(m.tilt) * Math.min(Math.abs(m.tilt) * 6, 260) * dt; m.facing = Math.sign(m.tilt);
    if (m.x <= lo || m.x >= hi) { if (m.plat) { m.mode = "air"; m.vx = Math.sign(m.tilt) * 120; m.vy = -100; m.plat = null; } }
    if (m.act !== "slide") setAct("slide", 0.5);
  } else if (m.state === "idle" || m.state === "offline") {
    if (t > m.actUntil) choose(t, lo, hi);
    if (m.act === "walk") {
      const d = m.targetX - m.x;
      if (Math.abs(d) < 3) setAct("idle", 1.5 + Math.random() * 3);
      else { m.x += Math.sign(d) * Math.min(Math.abs(d), 70 * dt); m.facing = Math.sign(d); }
    }
  } else if (m.act === "walk" && m.state === "listening") {
    const d = m.targetX - m.x;
    if (Math.abs(d) > 3) { m.x += Math.sign(d) * Math.min(Math.abs(d), 140 * dt); m.facing = Math.sign(d); }
  }
  if (m.plat) m.platOff = m.x - m.plat.getBoundingClientRect().left;
}
function land(el, r, t) {
  const m = mascot;
  m.mode = "ground"; m.vx = m.vy = 0; m.plat = el; m.targetEl = null; m.landT = t;
  m.y = r ? r.top : floorY();
  if (el) m.platOff = m.x - r.left;
  if (m.act !== "read") setAct("idle", 0.8 + Math.random() * 1.5);
  if (navigator.vibrate && m.thrown) navigator.vibrate(15);
  m.thrown = false;
}
function choose(t, lo, hi) {
  const m = mascot;
  if (t - m.lastInput > 90 && Math.random() < 0.5) { setAct("sleep", 60); return; }
  const msgs = visibleMsgs().filter((e) => e !== m.plat);
  const opts = { idle: 3, walk: 3, sit: 1.5, look: 1.5 };
  if (msgs.length) opts.msg = 2;
  if (m.plat) opts.down = 1.2;
  const pc = (m.pc && m.pc.activity) || "";
  if (pc === "dance" || pc === "groove") opts.dance = 3;  // the desktop mascot is dancing: join in
  const keys = Object.keys(opts), total = keys.reduce((a, k) => a + opts[k], 0);
  let r = Math.random() * total, c = keys[0];
  for (const k of keys) { r -= opts[k]; if (r <= 0) { c = k; break; } }
  if (c === "msg" && jumpToEl(msgs[Math.floor(Math.random() * msgs.length)])) return;
  if (c === "down") { m.mode = "air"; m.vx = (Math.random() < 0.5 ? -1 : 1) * 90; m.vy = -380; m.plat = null; return; }
  if (c === "walk") m.targetX = lo + Math.random() * (hi - lo);
  setAct(c === "msg" ? "idle" : c, { idle: 2 + Math.random() * 3, walk: 6, sit: 4 + Math.random() * 5, look: 2.4, dance: 4 }[c] || 2);
}

function pickPose(t) {
  const m = mascot, b = Math.floor(t * 4), at = t - m.actStart;
  if (m.mode === "held") return Math.floor(t * 5) % 2 ? "fall" : "jump";
  if (m.mode === "crouch" || t - m.landT < 0.12) return "crouch";
  if (m.mode === "air") return m.vy < 0 ? "jump" : "fall";
  if (t < m.happyUntil) return b % 2 ? "happy" : "happy2";
  if (m.state === "listening") return m.act === "walk" ? (Math.floor(t * 10) % 2 ? "walk1" : "walk2") : (b % 2 ? "listen" : "listen2");
  if (m.state === "thinking") return Math.floor(t * 2.5) % 2 ? "think" : "think2";
  if (m.state === "speaking") {
    if (t > m.mouthAt) { m.mouthAt = t + 0.08 + Math.random() * 0.1; m.mouth = 1 + Math.floor(Math.random() * 3); }
    return "talk" + m.mouth;
  }
  if (m.state === "acting") return b % 2 ? "act1" : "act2";
  switch (m.act) {
    case "walk": case "slide": return Math.floor(t * 8) % 2 ? "walk1" : "walk2";
    case "sit": return Math.floor(t / 1.6) % 2 ? "sit" : "sit2";
    case "read": return "study";
    case "sleep": return Math.floor(t / 1.5) % 2 ? "sleep" : "sleep2";
    case "dance": return "dance" + (1 + (b % 4));
    case "look": return ["look_l", "look_l", "idle", "look_r", "look_r", "idle"][Math.min(Math.floor(at * 2.5), 5)];
  }
  if (m.state === "offline") return "sleep";
  if (t > m.blinkAt) { m.blinkUntil = t + 0.12; m.blinkAt = t + 2.5 + Math.random() * 3.5; }
  if (t < m.blinkUntil) return "blink";
  return Math.floor(t / 1.6) % 2 ? "idle" : "breathe";
}

let last = 0;
function frame(ms) {
  requestAnimationFrame(frame);
  tick(ms);
}
// fallback if the browser throttles animation frames (low-power mode, some webviews)
setInterval(() => { const ms = performance.now(); if (ms - last > 120) tick(ms); }, 33);
function tick(ms) {
  if (ms - last < 1000 / 30 - 1) return; // 30 fps
  const dt = Math.min((ms - last) / 1000, 0.1);
  last = ms;
  const t = ms / 1000;
  step(t, dt);
  ctx.clearRect(0, 0, innerWidth, innerHeight);
  if (!sprites) return;
  const m = mascot, left = Math.round(m.x - (W * S) / 2), top = Math.round(m.y - FEET * S);
  if (m.mode === "ground") {
    ctx.fillStyle = "rgba(0,0,0,.28)";
    ctx.beginPath(); ctx.ellipse(m.x, m.y + 1, HALF * 1.1, 3, 0, 0, Math.PI * 2); ctx.fill();
  }
  const grid = sprites[pickPose(t)] || sprites.idle;
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    const c = grid[y][x];
    if (c) { ctx.fillStyle = c; ctx.fillRect(left + x * S, top + y * S, S, S); }
  }
  hit.style.transform = `translate(${left + 2 * S}px, ${top + 2 * S}px)`;
}
requestAnimationFrame(frame);

// touch: tap = pet, drag = carry, let go = throw
hit.addEventListener("pointerdown", (e) => {
  hit.setPointerCapture(e.pointerId);
  mascot.drag = { sx: e.clientX, sy: e.clientY, ox: e.clientX - mascot.x, oy: e.clientY - mascot.y, moved: false, vx: 0, vy: 0, lt: performance.now(), lx: e.clientX, ly: e.clientY };
});
hit.addEventListener("pointermove", (e) => {
  const d = mascot.drag;
  if (!d) return;
  if (!d.moved && Math.hypot(e.clientX - d.sx, e.clientY - d.sy) < 8) return;
  d.moved = true; mascot.mode = "held"; mascot.plat = null;
  const now = performance.now(), k = Math.max(now - d.lt, 1) / 1000;
  d.vx = 0.6 * d.vx + 0.4 * (e.clientX - d.lx) / k; d.vy = 0.6 * d.vy + 0.4 * (e.clientY - d.ly) / k;
  d.lt = now; d.lx = e.clientX; d.ly = e.clientY;
  mascot.x = e.clientX - d.ox; mascot.y = e.clientY - d.oy;
});
hit.addEventListener("pointerup", () => {
  const d = mascot.drag;
  mascot.drag = null;
  if (!d) return;
  mascot.lastInput = performance.now() / 1000;
  if (d.moved) {
    mascot.mode = "air"; mascot.targetEl = null; mascot.thrown = true;
    mascot.vx = Math.max(-1500, Math.min(1500, d.vx)); mascot.vy = Math.max(-1500, Math.min(1500, d.vy));
  } else {
    mascot.happyUntil = performance.now() / 1000 + 1.2;
    hop();
    if (navigator.vibrate) navigator.vibrate(10);
  }
});

// tilt the phone to make it slide (iOS asks for motion permission when you switch this on)
async function enableTilt(on) {
  if (on && window.DeviceOrientationEvent && typeof DeviceOrientationEvent.requestPermission === "function") {
    try { if ((await DeviceOrientationEvent.requestPermission()) !== "granted") return false; } catch (e) { return false; }
  }
  if (on) addEventListener("deviceorientation", onTilt); else { removeEventListener("deviceorientation", onTilt); mascot.tilt = 0; }
  return true;
}
function onTilt(e) { mascot.tilt = e.gamma || 0; }

// -- speaking replies (Web Audio, unlocked by the first tap so iOS lets it play later) ----------------
let actx = null;
function unlockAudio() {
  try {
    actx = actx || new (window.AudioContext || window.webkitAudioContext)();
    if (actx.state === "suspended") actx.resume();
    const b = actx.createBuffer(1, 1, 22050), s = actx.createBufferSource();
    s.buffer = b; s.connect(actx.destination); s.start(0);
  } catch (e) {}
}
let speakQueue = Promise.resolve();
function speak(text) {
  if (!$("speak").checked || !actx) return;
  speakQueue = speakQueue.then(async () => {
    try {
      const res = await api("/api/tts?text=" + encodeURIComponent(text));
      if (!res.ok) return;
      const buf = await actx.decodeAudioData(await res.arrayBuffer());
      const src = actx.createBufferSource();
      src.buffer = buf; src.connect(actx.destination);
      setState("speaking");
      await new Promise((r) => { src.onended = r; src.start(0); });
    } catch (e) {}
    setState("idle");
  });
}

// -- requests ---------------------------------------------------------------------------------------
let busy = false;
async function follow(job) {
  let shown = 0, asked = null;
  setState("thinking");
  for (let i = 0; i < 600; i++) {
    await new Promise((r) => setTimeout(r, 400));
    let j;
    try { j = await getJSON("/api/job/" + job); } catch (e) { continue; }
    while (shown < j.messages.length) {
      const m = j.messages[shown++];
      addMsg("ai", m, true);
      speak(m);
      hop(-260);
    }
    if (j.question && j.question !== asked) { asked = j.question; askConfirm(job, j.question); speak(j.question); }
    if (!j.question) $("confirm").hidden = true;
    if (j.done) break;
  }
  $("confirm").hidden = true;
  speakQueue.then(() => { if (mascot.state !== "listening") setState("idle"); });
}

function askConfirm(job, q) {
  $("question").textContent = q;
  $("confirm").hidden = false;
  const answer = async (yes) => { $("confirm").hidden = true; await postJSON(`/api/job/${job}/answer`, { yes }); };
  $("yes").onclick = () => answer(true);
  $("no").onclick = () => answer(false);
}

async function sendText(text) {
  text = text.trim();
  if (!text || busy) return;
  unlockAudio();
  busy = true;
  addMsg("you", text);
  try {
    const r = await postJSON("/api/ask", { text });
    if (r.error) addMsg("sys", r.error); else await follow(r.job);
  } catch (e) { addMsg("sys", "Can't reach your PC. Is Claude Voice running and are you on the same Wi-Fi?"); setState("offline"); }
  busy = false;
}

$("form").addEventListener("submit", (e) => { e.preventDefault(); const v = $("text").value; $("text").value = ""; $("text").blur(); sendText(v); });
document.querySelectorAll("#chips button").forEach((b) => b.addEventListener("click", () => sendText(b.dataset.say)));

// -- voice: tap to talk, stops by itself when you stop speaking ---------------------------------------
let rec = null;
async function startRec() {
  unlockAudio();
  if (!navigator.mediaDevices || !window.MediaRecorder) {
    addMsg("sys", "Voice recording isn't available in this browser. Tap the text box and use your keyboard's mic button instead.");
    $("text").focus();
    return;
  }
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
  } catch (e) { addMsg("sys", "Microphone permission was denied. You can allow it in the browser's site settings."); return; }
  const type = ["audio/webm;codecs=opus", "audio/mp4", "audio/webm", "audio/aac"].find((t) => MediaRecorder.isTypeSupported(t)) || "";
  const mr = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
  const chunks = [];
  mr.ondataavailable = (e) => e.data.size && chunks.push(e.data);
  // auto-stop after ~1.2 s of quiet once you've started talking (max 15 s)
  const an = actx.createAnalyser(), src = actx.createMediaStreamSource(stream);
  src.connect(an); an.fftSize = 1024;
  const data = new Float32Array(an.fftSize);
  let spoke = false, quietSince = 0, noise = 0.01;
  const t0 = performance.now();
  const watch = setInterval(() => {
    an.getFloatTimeDomainData(data);
    let rms = 0; for (const v of data) rms += v * v; rms = Math.sqrt(rms / data.length);
    const now = performance.now();
    if (!spoke) noise = 0.95 * noise + 0.05 * rms;
    if (rms > Math.max(noise * 3, 0.02)) { spoke = true; quietSince = 0; }
    else if (spoke && !quietSince) quietSince = now;
    if ((spoke && quietSince && now - quietSince > 1200) || now - t0 > 15000 || (!spoke && now - t0 > 6000)) stopRec();
  }, 60);
  mr.onstop = async () => {
    clearInterval(watch);
    stream.getTracks().forEach((t) => t.stop());
    $("mic").classList.remove("rec");
    rec = null;
    if (!spoke) { setState("idle"); return; }
    $("mic").classList.add("busy");
    setState("thinking");
    busy = true;
    try {
      const blob = new Blob(chunks, { type: mr.mimeType || type || "audio/webm" });
      const r = await (await api("/api/voice", { method: "POST", body: blob, headers: { "Content-Type": blob.type } })).json();
      if (r.heard) addMsg("you", r.heard);
      if (r.error) { addMsg("sys", r.error); setState("idle"); }
      else if (r.job) await follow(r.job);
    } catch (e) { addMsg("sys", "Can't reach your PC."); setState("offline"); }
    busy = false;
    $("mic").classList.remove("busy");
  };
  mr.start(250);
  rec = mr;
  $("mic").classList.add("rec");
  setState("listening");
  hop(-300);
}
function stopRec() { if (rec && rec.state !== "inactive") rec.stop(); }
$("mic").addEventListener("click", () => { if (busy) return; rec ? stopRec() : startRec(); });

// -- menu ------------------------------------------------------------------------------------------------
$("menuBtn").onclick = () => { $("sheet").hidden = false; };
$("closeSheet").onclick = () => { $("sheet").hidden = true; $("shot").hidden = true; };
$("speak").checked = localStorage.getItem("speak") !== "0";
$("speak").onchange = () => localStorage.setItem("speak", $("speak").checked ? "1" : "0");
$("tilt").checked = localStorage.getItem("tilt") === "1";
if ($("tilt").checked) enableTilt(true);
$("tilt").onchange = async () => {
  const ok = await enableTilt($("tilt").checked);
  if (!ok) $("tilt").checked = false;
  localStorage.setItem("tilt", $("tilt").checked ? "1" : "0");
};
$("viewScreen").onclick = async () => {
  const blob = await (await api("/api/screen")).blob();
  $("shot").src = URL.createObjectURL(blob);
  $("shot").hidden = false;
};
$("reset").onclick = async () => { await postJSON("/api/reset", {}); addMsg("sys", "Fresh conversation."); $("sheet").hidden = true; };
$("unpair").onclick = () => { localStorage.removeItem(KEY); $("sheet").hidden = true; showPair(); };

// -- connection + PC state -----------------------------------------------------------------------------
const KIND = { video: "watching a video", music: "listening to music", code: "coding", terminal: "in the terminal",
  chat: "chatting", reading: "reading", browsing: "browsing", game: "gaming" };
async function poll() {
  try {
    const s = await getJSON("/api/state");
    $("dot").classList.add("on");
    mascot.pc = s;
    if (mascot.state === "offline" || mascot.state === "waking") setState(s.ready ? "idle" : "waking");
    const what = KIND[s.kind] ? `PC: you're ${KIND[s.kind]}` : "PC: online";
    $("pcline").textContent = s.app ? `${what} · ${s.app}` : what;
  } catch (e) {
    $("dot").classList.remove("on");
    if (!busy) setState("offline");
    $("pcline").textContent = "";
  }
}
async function boot() {
  if (!token()) { showPair(); return; }
  try {
    const h = await getJSON("/api/hello");
    sprites = await getJSON("/api/sprites");
    setState(h.ready ? "idle" : "waking");
    addMsg("ai", h.greeting, true);
    $("dot").classList.add("on");
  } catch (e) {
    if (token()) { setState("offline"); addMsg("sys", "Can't reach your PC. Make sure Claude Voice is running and you're on the same Wi-Fi."); }
    try { sprites = await getJSON("/api/sprites"); } catch (e2) {}
  }
  poll();
  setInterval(poll, 2000);
}
if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
boot();
