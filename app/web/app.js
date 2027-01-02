"use strict";
const THEMES = [
  ["swamp", "Swampnet", "#76b8a1"],
  ["slate", "Slate", "#7fa4d6"],
  ["ocean", "Ocean", "#74acc9"],
  ["amber", "Amber", "#d4a36e"],
  ["violet", "Violet", "#a38fd1"],
  ["paper", "Paper", "#365f8c"],
];
const applyTheme = () => {
  const saved = localStorage.theme === "soft" ? "slate" : localStorage.theme;
  if (localStorage.theme === "soft") localStorage.theme = "slate";
  const t = THEMES.some(([k]) => k === saved) ? saved : "swamp";
  const m = ["light", "dark"].includes(localStorage.colorMode) ? localStorage.colorMode : "system";
  const a = ["calm", "bright"].includes(localStorage.accentMode) ? localStorage.accentMode : "calm";
  if (t === "swamp") delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = t;
  if (m === "system") delete document.documentElement.dataset.mode; else document.documentElement.dataset.mode = m;
  document.documentElement.dataset.accents = a;
};
applyTheme();
const $ = (id) => document.getElementById(id);
const KEY = document.querySelector("meta[name=swampnet-key]").content;
/* Before 0.9.1 the server read these files anew each time, so one from before an update can serve a page that needs a newer one. */
const OLD_SERVER = document.querySelector("meta[name=swampnet-served]").content !== "yes";
const RESTART = (S) => `Right-click Swampnet's tray icon and press Quit, then open Swampnet again.${S.windows === false ? " Without a tray icon, press Ctrl+C where it runs." : ""} Your projects are kept.`;
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const NAMES = { claude: "Claude", gemini: "Gemini", qwen: "Qwen", gpt: "GPT", deepseek: "DeepSeek", glm: "GLM", other: "Another model", you: "You" };
const STAGES = [["gathering", "Gather"], ["proposing", "Propose"], ["drafting", "Plan"], ["agreeing", "Agree"], ["building", "Build"], ["finished", "Done"]];

let S = null;                    // the latest state from the server
let current = Number(localStorage.project) || null;
let tab = "project";
let open = null;                 // what the dialog shows: {kind, id?}
let models = null;               // what Launchpad offers, for the Start dialog
let apiState = null;             // API provider setup step: null (step 1), {checking}, or {found, models, error}
let apiTab = "connect";          // "connect", "best", or "value" in the Add an API dialog
let ocProviders = null;          // {prefix: count} from opencode models (no secrets)
let local = null;                // the models on this computer, and which apps are installed
let lookingLocal = false;        // true while refreshing local models without hiding current list
let next = [];                   // dialogs that follow a new project, to pick its other agents
let stash = null;                // a half-filled New project form, while the team is changed
let agentLog = "";
const logOpen = new Set();       // which collapsible thinking/message sections are open in the log viewer
const feedOpen = new Set();      // which long agent-log messages are expanded in Conversation
const errOpen = new Set();       // which agent error messages are expanded in the Agents sidebar
let settingsTab = "team", addStep = "pick", addApp = "claude", ocModelsCache = {};
let winMaxed = false;            // tracked for Swampnet's own frameless window
let side = localStorage.side ? localStorage.side === "1" : innerWidth > 1080;      // is the left column open
let mateBack = "team";           // where the page of someone on the team goes back to
let appModels = {};              // what Claude Code, Antigravity and Codex offer to tick; see appmodels.py
let offers = null;               // the models OpenRouter offers
let ratings = null;              // public ratings & provider pricing (no key needed)
let deleting = null;            // the project that may be deleted, as the server described it
let undoing = null;             // the undo that needs an answer first: {id, later, lost, ready}
let addresses = [];              // this computer's networks, for the remote access dialog
const drafts = {};               // half-typed text, kept across redraws

/* ---- talking to the server ---- */

async function send(action, data = {}) {
  try {
    const r = await fetch("/api/do", {
      method: "POST", headers: { "Content-Type": "application/json", "X-Swampnet-Key": KEY },
      body: JSON.stringify({ action, ...data }),
    });
    const out = await r.json();
    if (!r.ok) throw new Error(out.error);
    return out;
  } catch (e) {
    toast(e instanceof TypeError ? "Swampnet is not running. Start it again." : e.message);
    return null;
  }
}

let poll = null;
/* "own": Swampnet's own window. "app": an Edge or Chrome window that Swampnet opened. "": a browser tab. */
const WINDOW = new URLSearchParams(location.search).get("window") || "";
const STARTED = Date.now();
/* Another window has taken this one's place. */
function stepAside() {
  window.close();
  document.body.innerHTML = '<div class="empty"><h1>Swampnet is open in another window</h1><p class="muted">You can close this one.</p></div>';
}
const replaced = (w) => WINDOW === "app" && w && (w.newest > STARTED || (w.own && w.kind === "own"));
async function listen() {
  let since = 0;
  for (;;) {
    poll = new AbortController();
    try {
      const r = await fetch(`/api/state?project=${current || 0}&since=${since}&window=${WINDOW}&started=${STARTED}`, { headers: { "X-Swampnet-Key": KEY }, signal: poll.signal });
      if (r.status === 403) return location.reload();
      if (!r.ok) throw new Error();
      S = await r.json();
      if (replaced(S.window)) return stepAside();
      since = S.rev;
      if (current && !S.project) current = null;
      const other = !current && S.projects.find((x) => !x.archived);
      if (other) { current = other.id; since = 0; continue; }
      document.body.dataset.offline = "";
      draw();
      if (S.setup && !open) ACTS[S.team.length ? "team" : "setup"]();        // the first time
    } catch (e) {
      if (e.name === "AbortError") { since = 0; continue; }
      document.body.dataset.offline = "1";
      try { if (S) draw(); } catch (e) { console.error(e); }      // never stop asking: a restart is what mends this
      await new Promise((r) => setTimeout(r, 2000));
      since = 0;
    }
  }
}
function choose(id) { delete drafts["plan-note"]; current = id; localStorage.project = id; $("feed").dataset.key = ""; poll?.abort(); }

/* ---- small pieces ---- */

let toastTimer;
function toast(text) {
  $("toast").textContent = text;
  $("toast").classList.add("on");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $("toast").classList.remove("on"), 2500 + text.length * 40);
}
async function copy(text, done) {
  try { await navigator.clipboard.writeText(text); }
  catch {
    const t = Object.assign(document.createElement("textarea"), { value: text });
    ($("dialog").open ? $("dialog") : document.body).append(t); t.select(); document.execCommand("copy"); t.remove();
  }
  toast(done);
}
const byId = (id) => S.agents.find((a) => a.id === id);
/* Local models can be of a family that isn't in NAMES. */
const famName = (f) => NAMES[f] || f.charAt(0).toUpperCase() + f.slice(1);
const color = (fam) => `--c:var(--${NAMES[fam] ? fam : [...fam].reduce((n, c) => n + c.charCodeAt(0), 0) % 2 ? "other" : "extra"})`;
const modelName = (a) => a.model.replace(/^(openrouter|local)\//, "") || famName(a.family);
// What an agent or a task ran on. `by` is "app" when its app reported it, "says" when the agent said so itself.
const ranOn = (model, by, effort, effortBy) => !model && !effort ? "" : `${by === "says" || !model && effortBy === "says" ? "Says it's " : ""}${esc(model.replace(/^(openrouter|local)\//, "") || "an unknown model")}${effort ? `, ${esc((EFFORTS[effort] || effort).toLowerCase())} effort${effortBy === "says" && by !== "says" && model ? ", it says" : ""}` : ""}`;
const PALETTE = 10;
const agentColor = (a) => {
  if (!a) return color("other");
  const list = (S?.agents?.some((x) => x.id === a.id) ? S.agents : S?.team || []).filter((x) => x.family === a.family);
  if (NAMES[a.family] && a.family !== "other" && list.length <= 1) return color(a.family);
  const all = S?.agents?.some((x) => x.id === a.id) ? S.agents : S?.team || [a];
  const idx = Math.max(0, [...all].sort((x, y) => x.id - y.id).findIndex((x) => x.id === a.id));
  return `--c:var(--a${idx % PALETTE})`;
};
const who = (a) => a ? `<span class="fam" style="${agentColor(a)}">${esc(a.name)}</span>` : "nobody yet";
const mate = (id) => S.team.find((m) => m.id === id);     // someone on the team, before a project picks them
const account = (a) => S.accounts.find((x) => x.id === a.account_id);
const option = (name, label, note) => `<label class="check"><input type="checkbox" data-option="${name}"${S.options?.[name] ? " checked" : ""}> ${label}</label><p class="small muted">${note}</p>`;
const countsOn = (a) => S.accounts.find((x) => x.id === a.counts_on) || account(a);      // Claude and GPT in Antigravity have limits of their own
const signedOut = "Waiting for you to switch Antigravity to its account";
const noModel = (a) => `Waiting: ${account(a)?.name || "its account"} doesn't have ${a.model}. ${a.has_model.length ? `Switch Antigravity to ${a.has_model.join(" or ")}` : "No account that Swampnet knows has it"}`;
const checkLogin = (a) => `<button data-act="check-login" data-id="${a.id}">I switched, check now</button>`;
const clock = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
function ago(t) {
  const m = Math.floor((S.now - t) / 60);
  return m < 1 ? "just now" : m < 90 ? `${m}m ago` : m < 2880 ? `${Math.round(m / 60)}h ago` : `${Math.round(m / 1440)}d ago`;
}
function until(t) {
  const h = (t - S.now) / 3600;
  return h <= 0 ? "has reset" : h < 1 ? `resets in ${Math.ceil(h * 60)} min` : h < 48 ? `resets in ${Math.round(h)} h` : `resets in ${Math.round(h / 24)} days`;
}
const options = (list, now) => list.map(([v, l]) => `<option value="${esc(v)}"${String(v) === String(now ?? "") ? " selected" : ""}>${esc(l)}</option>`).join("");
const draftAttr = (key) => `id="${key}" data-draft="${key}"`;
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

/* Replace a region only when it really changed, keeping focus, typing and scroll. */
function put(el, html) {
  if (el._html === html) return false;
  const f = document.activeElement, id = el.contains(f) ? f.id : null;
  const range = id && "selectionStart" in f ? [f.selectionStart, f.selectionEnd] : null;
  el._html = html;
  el.innerHTML = html;
  el.querySelectorAll("[data-draft]").forEach((x) => {
    if (!(x.dataset.draft in drafts)) return;
    if (x.type === "checkbox") x.checked = drafts[x.dataset.draft]; else x.value = drafts[x.dataset.draft];
  });
  const back = id && $(id);
  if (back) { back.focus(); if (range) try { back.setSelectionRange(...range); } catch { /* number inputs */ } }
  return true;
}

/* ---- drawing ---- */

/* One part that can't be drawn must not take the rest of the page with it. */
function part(id, fn) {
  try { fn(); } catch (e) {
    console.error(e);
    put($(id), `<p class="muted">This part couldn't be shown. ${RESTART(S)}</p><p class="small muted">${esc(e.message)}</p>`);
  }
}

function draw() {
  if (OLD_SERVER) {
    $("dialog").close();
    return put($("main"), `<div class="empty"><h1>Swampnet was updated</h1><p class="muted">The old version is still running. ${RESTART(S)}</p></div>`);
  }
  part("top", drawTop);
  const p = S.project;
  $("view-empty").hidden = !!p;
  $("view-project").hidden = !p || tab !== "project";
  $("view-usage").hidden = !p || tab !== "usage";
  $("view-reviews").hidden = !p || tab !== "reviews";
  part("alert", drawAlert);
  $("side").hidden = !side || !S.projects.length;
  part("projects", drawProjects);
  if (!p) {
    $("view-empty").className = "page";
    put($("view-empty"), `<div class="empty"><img src="icon.svg" width="72" height="72" alt=""><h1>Put your agents on one team</h1>
      <p class="muted">Set up Claude, Antigravity, Codex, your own local models and others once, then pick who works on each project. They talk here, agree who does what, then build it and check each other's work.</p>
      <button class="primary" data-act="new-project">New project</button></div>`);
  } else {
    part("agents", drawAgents); part("feed", drawFeed); part("work", drawWork);
    if (tab === "usage") part("view-usage", drawUsage);
    if (tab === "reviews") part("view-reviews", drawReviews);
    part("composer", drawComposer);
  }
  if (open) part("dialog-body", drawDialog);
}

function windowRow(w) {
  const row = (act, what, note, off) => `<div class="row"><button type="button" data-act="${act}"${off ? " disabled" : ""}>${what}</button><span class="small muted">${note}</span></div>`;
  if (WINDOW === "own") return w.browser ? row("use-browser", `Use ${w.browser} for this window`, `Opens Swampnet in ${w.browser === "Edge" ? "an Edge" : "a Chrome"} window without tabs and closes this one. The tray icon works the same.`) : "";
  if (!w.supported) return `<p class="small muted">${esc(w.why)}</p>`;
  const app = WINDOW === "app", what = app ? "Use a window without Edge or Chrome" : "Open Swampnet's own window";
  const note = app ? "This window belongs to your browser. The other kind is Swampnet's own, with the usual Windows title bar. It replaces this one, and you can switch back here." : "A window of its own, separate from your browser.";
  if (w.installed) return row("open-window", what, note);
  if (w.system) return w.installed === null ? "" : `<p class="small muted">Swampnet can have its own window here. ${w.command ? `Run this in a terminal, then start Swampnet again: <code>${esc(w.command)}</code>` : "It needs your system's packages for WebKitGTK 6 and PyGObject."}</p>`;
  const busy = w.job?.state === "running";
  return row("get-window", busy ? "Downloading..." : what, w.job?.error ? `That didn't work: ${esc(w.job.error)}` : `${note} It downloads ${(w.size / 1e6).toFixed(1)} MB once, from the Python package site.`, busy);
}

function drawTop() {
  const p = S.project;
  const ownBar = WINDOW === "own" && !!S.windows;
  document.body.classList.toggle("own-win", ownBar);
  document.body.classList.toggle("win-max", ownBar && winMaxed);
  const winBtns = ownBar ? `<div class="win-controls"><button type="button" class="plain win-btn" data-act="win-min" aria-label="Minimize" title="Minimize"><svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true"><path d="M0 5.5h10" stroke="currentColor" stroke-width="1" shape-rendering="crispEdges"/></svg></button><button type="button" class="plain win-btn" data-act="win-max" aria-label="Maximize or restore" title="${winMaxed ? "Restore" : "Maximize"}">${winMaxed ? '<svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true"><path d="M2.5 2.5V.5h7v7h-2" fill="none" stroke="currentColor" stroke-width="1" shape-rendering="crispEdges"/><rect x="0.5" y="2.5" width="7" height="7" fill="none" stroke="currentColor" stroke-width="1" shape-rendering="crispEdges"/></svg>' : '<svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true"><rect x="0.5" y="0.5" width="9" height="9" fill="none" stroke="currentColor" stroke-width="1" shape-rendering="crispEdges"/></svg>'}</button><button type="button" class="plain win-btn win-close" data-act="win-close" aria-label="Close" title="Close"><svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true"><path d="M0.5 0.5l9 9M9.5 0.5l-9 9" stroke="currentColor" stroke-width="1"/></svg></button></div>` : "";
  const at = p ? STAGES.findIndex(([k]) => k === (p.phase === "approval" ? "agreeing" : p.phase)) : -1;
  put($("top"), `${S.projects.length ? `<button class="plain" data-act="side" aria-expanded="${side}" aria-label="Projects and agents" title="Projects and agents">&#9776;</button>` : ""}<div class="brand"><img src="icon.svg" alt="">Swampnet</div>` + (p ? `
    ${side ? "" : `<strong id="here">${esc(p.name)}</strong>`}
    <ol class="stages" aria-label="Stage">${STAGES.map(([, l], i) => `<li class="${i < at ? "past" : i === at ? "now" : ""}"${i === at ? ' aria-current="step"' : ""}>${l}</li>`).join("")}</ol>
    <nav class="tabs push">${[["project", "Project"], ["usage", "Usage"], ["reviews", "Reviews"]].map(([k, l]) => `<button class="plain" data-act="tab" data-id="${k}" aria-pressed="${tab === k}">${l}</button>`).join("")}</nav>
    ${S.projects.some((x) => !x.paused && !x.archived) ? '<button data-act="pause">Stop all</button>' : ""}<button class="plain" data-act="team">Team</button><button class="plain" data-act="settings">Settings</button>${winBtns}`
    : `<button class="plain push" data-act="team">Team</button>${winBtns}`));
}

/* A section that folds, and stays as it was left. */
const folded = (key, start = true) => localStorage[`fold-${key}`] ? localStorage[`fold-${key}`] === "1" : start;
const fold = (key, title, html) => `<details class="group-fold" data-fold="${key}"${folded(key) ? " open" : ""}><summary><h3>${title}</h3></summary><div class="stack">${html}</div></details>`;

function drawProjects() {
  const old = S.projects.filter((x) => x.archived);
  const row = (x) => {
    const active = !x.paused && !x.archived && x.phase !== "finished";
    return `<div class="project-row"><button class="project${active ? " active" : ""}" data-act="choose" data-id="${x.id}"${x.id === current ? ' aria-current="true"' : ""}><span>${esc(x.name)}</span><span class="small muted">${x.archived ? "" : about(x)}</span></button><button class="plain dots" data-act="project-menu" data-id="${x.id}" aria-haspopup="menu" aria-label="Options for ${esc(x.name)}" title="Options">&#8943;</button></div>`;
  };
  const about = (x) => x.phase === "finished" ? "Done" : x.paused ? "Stopped" : x.phase === "approval" ? "Needs you" : STAGES.find(([k]) => k === x.phase)?.[1] || "";
  const shown = folded("projects"), now = S.projects.filter((x) => !x.archived), need = now.filter((x) => about(x) === "Needs you").length;
  $("projects").classList.toggle("open", shown);
  put($("projects"), `<div class="head"><button class="plain foldhead" data-act="fold-projects" aria-expanded="${shown}"><h2>Projects</h2>${shown ? "" : `<span class="small muted">${now.length}${need ? `, ${need} ${need > 1 ? "need" : "needs"} you` : ""}</span>`}</button><button class="btn-add" data-act="new-project">New project</button></div>${!shown ? "" : `
    ${S.projects.filter((x) => !x.archived).map(row).join("")}${old.length ? `<details class="archived" data-fold="archived"${folded("archived", false) ? " open" : ""}><summary class="small muted">Archived (${old.length})</summary>${old.map(row).join("")}</details>` : ""}`}`);
}

function drawAlert() {
  const rows = [], p = S.project;
  if (document.body.dataset.offline) rows.push("<div>Swampnet has stopped. Start it again and this page will reconnect.</div>");
  if (!S.updated) delete sessionStorage.hideUpdated;
  if (S.updated && !sessionStorage.hideUpdated) rows.push(`<div>Swampnet was updated, but the old version is still running. ${RESTART(S)} <button class="plain" data-act="dismiss-updated">Dismiss</button></div>`);
  const u = S.update, done = u?.result;
  if (done) rows.push(`<div>${done.ok ? `Swampnet was updated to version ${esc(done.to)}.` : esc(done.text)} <button class="plain" data-act="update-seen">Dismiss</button></div>`);
  if (u?.step === "ask") rows.push('<div>The update is waiting for your answer. <button data-act="updates">Open</button></div>');
  else if (u?.step === "restarting") rows.push(`<div>${UPDATE_STEPS.restarting}</div>`);
  else if (u?.new && localStorage.hideUpdate !== u.new.version) rows.push(`<div>Swampnet ${esc(u.new.version)} is out. <button data-act="updates">See what's new</button> <button class="plain" data-act="update-hide">Dismiss</button></div>`);
  if (p) {
    /* Reminders. Each can be dismissed, and comes back once it was over and happens again. */
    const live = [], remind = (key, html) => { live.push(key); if (!hidden().includes(key)) rows.push(`<div>${html} ${hideButton([key])}</div>`); };
    if (p.paused && p.phase !== "finished") {
      const all = S.projects.every((x) => x.paused || x.archived);
      remind(`stop-${p.id}-${all}`, `Stopped${all ? ", in every project" : ""}. Agents that a watcher started are ended within a few seconds. The others stop at their next step. Press Resume to carry on here.`);
    }
    const held = S.agents.filter((a) => a.hold === "now"), soon = S.agents.filter((a) => a.hold === "after");
    if (!p.paused && p.phase !== "finished" && (held.length || soon.length || p.then_hold)) {
      const groups = new Map();
      for (const a of held) { const k = a.hold_until ? `until ${a.hold_until.agent} finishes ${a.hold_until.text}` : ""; groups.set(k, [...(groups.get(k) || []), a.name]); }
      const said = [...groups].map(([k, n]) => `${names(n)} ${n.length > 1 ? "are" : "is"} paused${k ? ` ${k}` : ""}.`);
      if (soon.length) said.push(`${names(soon.map((a) => a.name))} ${soon.length > 1 ? "pause" : "pauses"} after the work in hand.`);
      if (p.then_hold) said.push(`${names(p.then_hold.agents.map((id) => byId(id)?.name).filter(Boolean))} will be paused when ${p.then_hold.job.agent} finishes ${p.then_hold.job.text}.`);
      rows.push(`<div>${esc(said.join(" "))} <button data-act="release">${held.length ? "Resume" : "Don't pause"}</button></div>`);
    }
    if (p.phase === "approval") rows.push(`<div>The plan is ready for you to approve.${tab !== "project" ? ' <button data-act="tab" data-id="project">See the plan</button>' : ""}</div>`);
    if (limited().length) rows.push(`<div>${limitedApps()} can only edit files here, and can't build or test.${limited().filter((a) => a.denied).map((a) => ` ${refused(a)}.`).join("")} ${S.openrouter ? '<button data-act="any-command">Choose what it may do</button>' : "Choose what it may do on the computer that runs Swampnet."}</div>`);
    for (const t of S.tasks.filter((t) => t.status === "stuck")) rows.push(`<div>Task ${t.num} needs your decision. <button data-act="task" data-id="${t.id}">Look at it</button></div>`);
    for (const q of S.questions.filter((q) => q.status === "human")) rows.push(`<div>Question ${q.num} from ${esc(byId(q.asker_id)?.name)} needs your answer.${tab !== "project" ? ' <button data-act="tab" data-id="project">See it</button>' : ""}</div>`);
    if (p.phase === "building") for (const t of S.tasks.filter((t) => t.status === "review" && !t.reviewer_id && !t.blocked))
      rows.push(`<div>No other agent can review task ${t.num}${S.agents.some((a) => a.out === "short" && a.id !== t.owner_id) ? ` until ${clockAt(Math.min(...S.agents.filter((a) => a.out === "short" && a.id !== t.owner_id).map((a) => a.back)))}, when a 5-hour limit resets` : ""}. <button data-act="task" data-id="${t.id}">Review it yourself</button></div>`);
    for (const f of S.followups.filter((f) => f.status === "human")) rows.push(`<div>${esc(byId(f.agent_id)?.name || "An agent")} thinks the task list has to change after task ${f.task_num}.${tab !== "project" ? ' <button data-act="tab" data-id="project">See it</button>' : ""}</div>`);
    for (const r of S.passes.filter((r) => r.status === "human" || !r.reviewer_id)) rows.push(`<div>Review ${r.num} needs you.${tab !== "project" ? ' <button data-act="tab" data-id="project">See it</button>' : ""}</div>`);
    for (const a of S.agents.filter((a) => S.auto.running.includes(a.id) && a.state === "working")) delete localStorage[`hide-${a.id}`];      // it works again, so the next problem is news
    for (const a of S.agents.filter((a) => (itself(a) || byHand(a)) && S.auto.problems[a.id] && !dismissed(a.id))) rows.push(`<div>${esc(a.name)} isn't running: ${esc(S.auto.problems[a.id])} You can also paste its start message into its app yourself. ${installing(a.id)}<button data-act="try-again" data-id="${a.id}">Try again</button> <button data-act="paste-instead" data-id="${a.id}">Switch ${esc(a.name)} to pasting</button>${S.auto.missing?.[a.id] ? "" : ` <button data-act="agent-log" data-id="${a.id}">See its log</button>`} <button class="plain" data-act="dismiss" data-id="${a.id}">Dismiss</button></div>`);
    const paste = S.agents.filter((a) => !a.machine && a.wake === "self" && (a.needed || (p.auto && a.state === "new"))).map((a) => [a, `paste-${a.id}-${a.needed ? "work" : "new"}`]);
    live.push(...paste.map(([, k]) => k));
    const left = paste.filter(([, k]) => !hidden().includes(k));
    if (left.length) rows.push(`<div>Waiting for you to paste ${left.length === 1 ? "a start message" : "start messages"}: ${left.map(([a]) => `<button data-act="copy-start" data-id="${a.id}">Copy ${esc(a.name)}'s</button>`).join(" ")} ${hideButton(left.map(([, k]) => k))}</div>`);
    for (const a of S.agents.filter((a) => a.out === "login")) remind(`login-${a.id}`, `${esc(a.name)} waits, because Antigravity is signed in with another account than ${esc(account(a)?.name || "its own")}${account(a)?.login ? ` (${esc(account(a).login)})` : ""}. Switch in Antigravity if you want it to work. ${checkLogin(a)}`);
    for (const a of S.agents.filter((a) => a.out === "model")) remind(`model-${a.id}-${a.account_id}`, `${esc(a.name)} waits, because ${esc(account(a)?.name || "the account")}, which Antigravity is signed in with, doesn't have ${esc(a.model)}. ${a.has_model.length ? `${esc(a.has_model.join(" and "))} ${a.has_model.length > 1 ? "have" : "has"} it, so switch Antigravity to that account if you want it to work.` : "No account that Swampnet knows has it. Switch to one that does, or choose another model."} ${a.has_model.length ? "" : `<button data-act="agent" data-id="${a.id}">Edit</button> `}${checkLogin(a)}`);
    for (const a of S.agents.filter((a) => a.out && !["login", "model"].includes(a.out))) {
      const tasks = S.tasks.filter((t) => t.owner_id === a.id && ["todo", "doing", "changes"].includes(t.status)).map((t) => t.num);
      const waits = tasks.length && a.state !== "working" ? ` ${tasks.length > 1 ? `Tasks ${tasks.join(", ")} wait` : `Task ${tasks[0]} waits`} for it. To give ${tasks.length > 1 ? "one" : "it"} to someone else, open the task.` : "";
      if (a.out === "short" ? waits || a.another : true) remind(`out-${a.id}-${a.out}-${tasks.join()}`, `${esc(a.name)} ${a.out === "short" ? `is paused until ${clockAt(a.back)}, because it's close to its 5-hour limit.` : "is at its usage limit."}${waits}${a.another ? ` ${esc(a.another)} should have usage left, so you can switch Antigravity to that account.` : ""} <button data-act="tab" data-id="usage">Usage</button>${a.follows ? ` ${checkLogin(a)}` : ""}`);
    }
    for (const a of S.agents.filter((a) => a.aside || a.trouble)) {
      const waits = S.tasks.filter((t) => t.owner_id === a.id && ["todo", "doing", "changes"].includes(t.status)).map((t) => t.num);
      remind(`fail-${a.id}-${a.trouble_at}-${!!a.aside}-${a.retry_at}`, `${esc(a.name)} ${a.aside ? `is set aside: ${esc(a.aside)}` : `ran into a problem: ${esc(a.trouble)}`}${nextTry(a)}${a.aside && waits.length ? ` Nobody else is strong enough for ${waits.length > 1 ? "tasks" : "task"} ${waits.join(", ")}, or you chose this agent, so ${waits.length > 1 ? "they wait" : "it waits"}.` : ""} ${mend(a)}`);
    }
    const slow = unanswered();
    if (slow.left.length && slow.left.length < slow.need.length && slow.left.every((a) => doing(a).stuck && !a.trouble && !a.aside)) {
      const names = slow.left.map((a) => esc(a.name)).join(" and "), many = slow.left.length > 1;
      remind(`slow-${p.round}-${p.phase}-${p.rev}-${slow.left.map((a) => a.id).join()}`, `Everyone else has answered. ${slow.left.map((a) => `${esc(a.name)} is ${esc(doing(a).text.replace(/^its /, "waiting: its "))}`).join(", ")}.${slow.left.some((a) => a.heard_at && /:free$/.test(a.model)) ? " Its free model may be busy." : ""} You can keep waiting. <button data-act="skip">Go on without ${many ? "them" : names}</button>`);
    }
    for (const a of S.agents.filter((a) => a.denied && !limited().includes(a))) remind(`denied-${a.id}-${a.denied.command}`, `${refused(a)}, so its work may not get done. ${!p.commands
      ? `This project only lets agents edit files. <button data-act="project-settings" data-id="${p.id}">Change that in its settings</button>`
      : S.options.any_command ? "Its app's own rules refused that. Give the task to another agent, or run the command yourself."
      : `You chose that it only edits files. Change that, or give the task to another agent. ${S.openrouter ? '<button data-act="any-command">Change what it may do</button>' : "You can change it on the computer that runs Swampnet."}`}`);
    for (const a of S.agents.filter((a) => a.parked)) remind(`model-${a.id}`, `${esc(a.name)} has work, but its model isn't loaded${S.loaded ? `. ${esc(S.loaded)} is, and only one fits at a time` : ""}. <button data-act="model" data-id="${a.id}">Start ${esc(a.name)}</button>`);
    for (const a of S.agents.filter((a) => a.machine && !a.folder && !a.ready)) remind(`setup-${a.id}`, `${esc(a.name)} isn't set up on the other computer yet. <button data-act="${a.setup !== a.badge ? "mate" : "agent"}" data-id="${a.setup !== a.badge ? a.member_id : a.id}">Set it up</button>`);
    const lost = (a) => a.machine && a.folder && a.wake === "watcher" && !a.ready && !["working", "waiting"].includes(a.state) && S.now - a.last_seen > 60;
    for (const a of S.agents.filter(lost)) remind(`lost-${a.id}`, `${esc(a.name)}'s script on ${esc(a.machine)} isn't answering. Run its setup command in a terminal there again. <button data-act="copy-setup" data-id="${a.setup !== a.badge ? a.member_id : a.id}">Copy the setup command</button>`);
    for (const a of S.agents.filter((a) => a.needed && !itself(a) && !byHand(a) && (a.machine || a.wake === "watcher") && !lost(a))) remind(`work-${a.id}`, `${esc(a.name)} has work but isn't listening. ${a.wake === "watcher"
      ? "See its log, or start it again." : "Paste its start message in again to wake it."} ${wakeButton(a)}`);
    const here = S.agents.map((a) => String(a.id)), kept = hidden().filter((k) => live.includes(k) || (!k.startsWith("stop-") && !here.includes(k.split("-")[1])));
    if (kept.length !== hidden().length) localStorage.hidden = JSON.stringify(kept);
  }
  put($("alert"), rows.join(""));
}

const names = (list) => list.length > 1 ? `${list.slice(0, -1).join(", ")} and ${list.at(-1)}` : list[0] || "";
const POLLS = "You do this once. When it has no work, it runs Swampnet's own wait command in the background. That checks for news without using credits, and wakes the app when there's work.";
const hidden = () => JSON.parse(localStorage.hidden || "[]");
const hideButton = (keys) => `<button class="plain" data-act="hide" data-id="${keys.join(" ")}">Dismiss</button>`;
const dismissed = (id) => localStorage[`hide-${id}`] === S.auto.problems[id];      // until it is another problem
/* How to get an app's command, when only its desktop app is there or nothing at all. */
function installing(id) {
  const how = S.auto.missing?.[id];
  if (how?.sign_in) return `<span class="install">Paste this into ${how.shell}: <code>${esc(how.command)}</code> <button data-act="copy-install" data-id="${id}">Copy</button> It opens your browser to sign in. ${esc(byId(id)?.name || "The agent")} starts by itself within a minute after that.</span> `;
  return how ? `<span class="install">Paste this into ${how.shell}: <code>${esc(how.command)}</code> <button data-act="copy-install" data-id="${id}">Copy</button> Then open a new window, run <code>${how.run}</code> once and sign in. <a href="${how.page}" target="_blank" rel="noopener">Install guide</a></span> ` : "";
}
const itself = (a) => S.project.auto && a.wake === "watcher" && !a.machine;       // Swampnet starts it out of sight
/* Said on every card, so nobody has to guess. */
const howStarted = (a) => itself(a) ? (S.auto.problems[a.id] ? (dismissed(a.id) ? "Isn't running" : "Isn't running, see above") : a.runs_on === "launchpad" ? "Works by itself while its model is loaded" : "Starts by itself")
  : a.machine ? (a.folder ? `Runs on ${esc(a.machine)}` : a.ready ? "Getting ready on the other computer" : "Not set up on the other computer yet")
  : a.wake === "watcher" ? (byHand(a) ? S.auto.problems[a.id] ? "Its watcher stopped" : runs(a) ? "Works by itself until you stop its watcher" : "Its watcher starts again when you press Resume" : "Starts when you start its watcher") : "Starts when you paste its message into its app";
/* Swampnet can't stop an app that its owner started, and the wait command in it stays open so that Resume reaches it. */
const inItsApp = (a) => a.wake !== "self" || a.aside || !(a.hold === "now" || S.project.paused) ? "" : a.state === "waiting" ? "The wait command that still runs in its app is normal. Leave it open, and it goes on when you press Resume."
  : a.state === "working" ? "Swampnet can't stop its app. It stops at its next step. To stop it now, press stop in the app too." : "";
const runs = (a) => S.auto.running.includes(a.id), byHand = (a) => S.auto.manual.includes(a.id);
/* Agents whose app has no auto mode where it runs, while the owner hasn't said yet whether they may run any command. */
const AUTO_APPS = { claude: "Claude Code", gemini: "Antigravity" };
const limited = () => S.any_asked || !S.project?.commands ? [] : S.agents.filter((a) => / watch (claude|antigravity)\b/.test(a.watch || "") && a.wake === "watcher"
  && (a.no_auto || (!a.machine && S.no_auto.includes(a.family))));
const refused = (a) => `${esc(a.name)} was stopped when it tried to run ${a.denied.command ? `"${esc(a.denied.command)}"` : "a command"}`;
const limitedApps = () => { const apps = [...new Set([...limited(), ...S.agents.filter((a) => a.denied)].map((a) => a.family))]; return names((apps.length ? apps : S.no_auto).map((k) => AUTO_APPS[k])) || "Claude Code"; };
const canOpen = (a) => a.wake === "watcher" && !a.machine;
const wakeButton = (a, look = "") => `<button class="${look}" data-act="${canOpen(a) ? "open-watcher" : "copy"}" data-id="${a.id}">${canOpen(a) ? "Start watcher" : a.wake === "watcher" ? "Copy watcher command" : "Copy start message"}</button>`;

/* How full the conversation is. OpenCode shortens it into a summary when it reaches ctx_full. */
function contextLine(a) {
  const k = (n) => `${Math.round(n / 1000)}K`, share = a.ctx_full ? Math.min(100, Math.round(100 * a.ctx_used / a.ctx_full)) : 0;
  const times = a.ctx_short ? ` Compacted ${a.ctx_short === 1 ? "once" : `${a.ctx_short} times`} on this run.` : "";
  return `<div class="small">${a.state === "working" ? "Context" : "Context at last count"}: ${k(a.ctx_used)}${a.ctx_full ? ` of ${k(a.ctx_full)} before it compacts` : ""}.${share >= 85 ? " <strong>Close to compacting.</strong>" : ""}${times}</div>`;
}

function drawAgents() {
  const cards = S.agents.map((a) => {
    const acc = countsOn(a), t = S.tasks.find((t) => t.owner_id === a.id && ["doing", "testing", "changes"].includes(t.status));
    const r = S.tasks.find((t) => t.reviewer_id === a.id && t.status === "review");
    const state = a.hold === "now" && !a.aside ? "Paused" : a.aside ? `Set aside.${nextTry(a)}` : a.trouble ? (a.state === "working" && !a.retry_at ? "Retrying..." : `Failed.${nextTry(a)}`) : a.out && a.state !== "working" ? (a.out === "login" ? signedOut : a.out === "model" ? esc(noModel(a)) : a.out === "short" ? `Paused until ${clockAt(a.back)}, close to its 5-hour limit` : "At its usage limit") : { new: "Not joined yet", aside: "Set aside", waiting: "Waiting, using no credits", working: "Active", away: a.wake === "watcher" && !itself(a) && !a.machine ? "Watcher not running" : "Away" }[a.state];
    const all = S.passes.find((x) => x.reviewer_id === a.id && x.status === "open");
    const doing = r ? `Reviewing task ${r.num}` : all ? `Reviewing tasks ${all.tasks.join(", ")}` : t ? `Task ${t.num}: ${esc(t.title)}` : "";
    return `<div class="agent" style="${agentColor(a)}">
      <div class="name"><span class="dot ${a.state}"></span><strong>${esc(a.name)}</strong><span class="agent-rate" title="Strength ${a.strength} of 6, cost: ${costLabel(a.cost)}">${a.strength}/6 · ${costLabel(a.cost)}</span>
        <span class="agent-end">${S.project.lead_id === a.id ? '<span class="agent-lead">lead</span>' : ""}<button class="btn-add" data-act="agent" data-id="${a.id}" aria-label="Edit ${esc(a.name)}">Edit</button></span></div>
      <div class="small muted">${doing ? state.replace(/\.$/, "") : state}${a.machine ? ` · on ${esc(a.machine)}` : ""}${a.last_seen && a.state !== "waiting" && !a.aside && !a.trouble ? `, last seen ${ago(a.last_seen)}` : ""}${doing ? ` · <span style="color:var(--ink)">${doing}</span>` : ""}</div>
      ${inItsApp(a) ? `<div class="small">${inItsApp(a)}</div>` : ""}
      ${ranOn(a.now_model, a.now_model_by, a.now_effort, a.now_effort_by) ? `<div class="small muted">${ranOn(a.now_model, a.now_model_by, a.now_effort, a.now_effort_by)}</div>` : ""}
      ${a.hung_since ? `<div class="small late">No log activity for ${ago(a.hung_since).replace(/ ago$/, "")}. May be hung.</div><div class="row"><button class="primary" data-act="hung-retry" data-id="${a.id}">Stop &amp; retry</button>${a.hung_task ? `<button data-act="hung-pass" data-id="${a.hung_task}">Pass task on</button>` : ""}</div>` : ""}
      ${a.aside || a.trouble ? (() => { const msg = String(a.aside || a.trouble); const one = msg.replace(/\s+/g, " ").trim(); return `<details class="agent-err" data-err-id="${a.id}"${errOpen.has(a.id) ? " open" : ""}><summary class="small late"><span class="agent-err-preview">${esc(one)}</span></summary><div class="small late agent-err-body">${esc(msg)}</div></details><div><button class="primary" data-act="bring-back" data-id="${a.id}">Try again</button></div>`; })() : ""}
      ${a.cost === "free" && (a.model || "").startsWith("openrouter/") && offers?.length && !offerOf(a.model) ? '<div class="small late">This free model is no longer on OpenRouter\'s list.</div>' : ""}
      ${a.sub_at ? `<div class="small helper">Helper: ${esc(a.sub_model)}, ${esc(a.sub_job)}</div>` : ""}
      ${acc && acc.left_pct != null ? `<div class="agent-usage"><div class="meter" title="Usage left on ${esc(acc.name)}"><i style="width:${acc.left_pct}%"></i></div><div class="small">${guessed(acc) ? "About " : ""}${Math.round(acc.left_pct)}% left${acc.resets_at ? `, ${until(acc.resets_at)}` : ""}${S.now - acc.updated_at > 86400 ? `, last update: ${ago(acc.updated_at).replace(/ ago$/, "")}` : ""}</div></div>` : ""}
      ${acc && acc.short_left != null ? `<div class="small">5-hour limit: ${guessed(acc, "short_") ? "about " : ""}${Math.round(acc.short_left)}% left${acc.short_resets ? `, ${until(acc.short_resets)}` : ""}</div>` : ""}
      ${a.ctx_used ? contextLine(a) : ""}
      ${a.local ? `<div class="row"><button data-act="model" data-id="${a.id}">${S.model?.agent === a.id && ["loading", "ready"].includes(S.model.state) ? "Model" : `Start ${esc(a.name)}`}</button>${S.model?.agent === a.id ? `<span class="small muted">${{ loading: "Loading the model", ready: "Model is ready", failed: "Model did not start", stopped: "Model stopped" }[S.model.state]}</span>` : ""}</div>${S.model?.agent === a.id && S.model.message ? `<div class="small">${esc(S.model.message)}</div>` : ""}` : ""}
      <div class="small">${howStarted(a)}. <button class="link" data-act="${itself(a) ? (S.auto.problems[a.id] && dismissed(a.id) ? "undismiss" : "agent-log") : "agent"}" data-id="${a.id}">${itself(a) ? (S.auto.problems[a.id] && dismissed(a.id) ? "Show why" : "See its log") : a.machine && !a.folder ? "Set it up" : "Change"}</button>${!itself(a) && a.wake === "watcher" && !a.machine && (a.family !== "gemini" || a.model.includes("/")) ? ` <button class="link" data-act="agent-log" data-id="${a.id}">See its log</button>` : ""}${!itself(a) && byHand(a) ? ` <button class="link" data-act="close-watcher" data-id="${a.id}">Stop its watcher</button>` : ""}</div>
      ${(a.state === "new" || (a.needed && a.wake === "self") || (a.state === "away" && a.wake === "watcher" && !a.machine)) && !itself(a) && !(byHand(a) && !S.auto.problems[a.id]) && !(a.machine && !a.folder) ? `<div>${wakeButton(a, "primary")}</div>${a.wake === "self" ? '<div class="small muted">Once is enough. It then waits for free.</div>' : ""}` : ""}
    </div>`;
  });
  const busy = S.agents.filter((a) => a.state === "working").length, shown = folded("agents"), p = S.project;
  const self = S.agents.filter((a) => !a.machine && a.wake === "self");
  const modeNote = p.auto ? self.length ? `Paste: ${self.map(who).join(", ")}. <button type="button" class="link" data-act="self-start-all">Start ${self.length === 1 ? "it" : "them"} too</button>` : ""
    : '<button type="button" class="link" data-act="copy-shared">Copy one message for all</button>';
  const winBtn = S.windows && S.auto.running.length ? `<button data-act="windows" title="${S.auto.shown.length ? "They carry on out of sight" : "One window for each agent that Swampnet runs, with what its app prints"}">${S.auto.shown.length ? "Hide" : "Show"} windows</button>` : "";
  const modeBar = `<div class="agents-mode"><div class="switch" role="group" aria-label="Project setting for how agents start" title="Default for agents set to Follow setting"><button data-act="mode" data-id="1" aria-pressed="${!!p.auto}">Automatic</button><button data-act="mode" data-id="" aria-pressed="${!p.auto}">I paste</button></div>${winBtn}${modeNote ? `<div class="small muted note">${modeNote}</div>` : ""}</div>`;
  $("agents").classList.toggle("open", shown);
  put($("agents"), `<div class="head"><button class="plain foldhead" data-act="fold-agents" aria-expanded="${shown}"><h2>Agents</h2><span class="small muted">${S.agents.length}${busy ? `, ${busy} active` : ""}</span></button><button class="btn-add" data-act="pick">Add</button></div>${!shown ? "" : modeBar + (cards.join("") || '<p class="muted">Add the agents you want on this project.</p>')}`);
}

/* The goal is the first message of a project, and of each new round. */
const goalNext = (p) => p.phase === "gathering" || p.phase === "finished";
function drawComposer() {
  const p = S.project, goal = goalNext(p), to = $("say-to"), say = $("say"), was = to.value;
  const first = p.phase === "gathering", people = [["all", "Message everyone"], ...S.agents.map((a) => [a.name, `Message ${a.name}`])];
  const list = [...(goal ? [["goal", first ? "Set the goal" : "Set a new goal"]] : []), ...(first ? [] : people)];
  const stage = `${p.id}:${goal}`;
  if (put(to, options(list) + (first ? `<optgroup label="After the goal is set">${options(people).replaceAll("<option", "<option disabled")}</optgroup>` : "")) || to.dataset.stage !== stage) to.value = to.dataset.stage === stage && list.some(([k]) => k === was) ? was : list[0][0];
  to.dataset.stage = stage;
  if (say.dataset.project !== String(p.id)) {
    say.dataset.project = p.id;
    say.value = drafts[`say-${p.id}`] ?? (p.phase === "gathering" ? p.brief : "");
  }
  composerWords();
  const joined = S.agents.filter((a) => a.joined_at), late = S.agents.filter((a) => !a.joined_at).map(who).join(", ");
  $("intro").hidden = !goal;
  put($("talk-pause"), p.phase === "finished" ? "" : p.paused ? '<button class="btn-add" data-act="pause">Resume</button>' : '<button data-act="pause-one">Pause</button>');
  put($("intro"), !goal ? "" : `<h2>${p.phase === "finished" ? "All done. What's next?" : "What should they build?"}</h2>
    <p class="muted">Write it below, as your first message. Setting the goal starts the work: the agents agree on a plan and split it up.${p.phase === "finished" ? " To only ask about the finished work, choose Message everyone or one agent instead." : " After that you can message everyone, or one agent."}</p>${planning()}${p.phase === "gathering" ? prefer("prefer-goal") : ""}`);
  $("here-bar").hidden = !goal;
  put($("here-bar"), !goal ? "" : `${joined.length ? `Here: ${joined.map(who).join(", ")}.` : "No agents are here yet."}${late ? ` ${p.auto ? "Not here yet" : "Not here yet, copy their start messages from the Agents panel"}: ${late}.` : ""}`);
}
function composerWords() {
  const goal = $("say-to").value === "goal";
  $("say").placeholder = goal ? "What should they build?" : "Message the agents";
  $("say-go").textContent = goal ? "Start planning" : "Send";
  const to = $("say-to").value, busy = goal ? [] : S.agents.filter((a) => a.job && a.hold !== "now" && (to === "all" || a.name === to));      // only then there is something to choose
  put($("say-when"), options([["now", "Now"], ["task", busy.length === 1 ? `After ${busy[0].job}` : "After the work each is on"]], $("say-when").value || "now"));
  $("say-when").hidden = !busy.length;
}

function drawFeed() {
  const el = $("feed"), quiet = $("quiet").checked;
  const list = S.messages.filter((m) => !quiet || !["event", "output"].includes(m.kind));
  const about = new Map();                   // the newest message about each agent in trouble
  for (const a of S.agents.filter((a) => a.aside || a.trouble)) { const m = list.findLast((m) => m.kind === "alert" && m.body.startsWith(`${a.name} `)); if (m) about.set(m.id, a); }
  const seenKey = S.agents.map((x) => `${x.id}.${x.read_upto || 0}.${x.state}.${x.hold}.${x.rush}.${x.given}`).join(",") + S.project.paused + S.mail.map((r) => `${r.job}${r.read_at || ""}`).join();
  const key = `${S.project.id}:${quiet}:${list.length ? list[list.length - 1].id : 0}:${[...about].map(([id, a]) => `${id}.${mend(a).length}`).join()}:${seenKey}`;
  if (el.dataset.key === key) return;
  const fresh = !el.dataset.key.startsWith(`${S.project.id}:`), low = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  el.dataset.key = key;
  const TAGS = { proposal: "Proposal", objection: "Objection", question: "Question", brief: "Goal", alert: "Problem", output: "From log" };
  const lastSaid = list.findLast((m) => m.sender === S.human && m.kind === "chat");
  const mail = new Map(S.mail.map((r) => [`${r.message_id}.${r.agent_id}`, r]));
  const readBy = (m, a) => { const r = mail.get(`${m.id}.${a.id}`); return r ? !!r.read_at : (a.read_upto || 0) >= m.id; };
  /* What can be done about your newest message while it's still news: have it read at once, or pause whoever it asks to wait. */
  const canDo = (m) => {
    if (m !== lastSaid || S.project.paused || S.project.phase === "finished" || S.now - m.at > 1800) return "";
    const to = S.agents.filter((x) => x.joined_at && x.hold !== "now" && (m.recipient === "all" || m.recipient === x.name));
    const busy = to.filter((x) => x.wake === "watcher" && x.state === "working" && !readBy(m, x)), later = busy.some((x) => mail.get(`${m.id}.${x.id}`)?.job);
    const wait = to.length && /\b(wait|pause|hold (on|off|everyone|everything)|stop (work|for now|until))/i.test(m.body);
    return (busy.length ? ` <button class="link" data-act="send-now" data-id="${esc(m.recipient)}" title="${later ? "It doesn't wait for the work to be finished" : "Stops what it's doing, so that this is read at once"}">${later ? "Send now" : "Interrupt now"}</button>` : "")
      + (wait ? ` <button class="link" data-act="pause-for" data-id="${esc(m.recipient)}">Pause ${m.recipient === "all" ? "everyone" : esc(m.recipient)}</button>` : "");
  };
  /* Where a message is that this agent hasn't read yet. */
  const onItsWay = (m, a) => {
    const job = mail.get(`${m.id}.${a.id}`)?.job;
    if (a.hold === "now" || S.project.paused) return "is paused and reads this after you press Resume";
    if (job) return `reads this after ${job}`;
    if (a.given >= m.id) return "has this in its conversation and reads it after the step it's on";
    if (a.rush >= m.id) return "is about to get this";
    return a.state === "working" ? "reads this at its next step" : "reads this when it starts";
  };
  const readNote = (m) => {
    if (m.sender !== S.human || m.kind !== "chat") return "";
    const to = S.agents.filter((x) => m.recipient === x.name || m.recipient === "all" && x.joined_at);
    if (!to.length) return "";
    const read = to.filter((x) => readBy(m, x)), left = to.filter((x) => !readBy(m, x));
    const at = Math.max(0, ...read.map((x) => mail.get(`${m.id}.${x.id}`)?.read_at || 0)), when = at ? ` at ${clock(at)}` : "";
    const say = !left.length ? `Read${to.length > 1 ? " by all" : ""}${when}` : left.length === 1 ? `${read.length ? `Read by ${read.length} of ${to.length}. ` : ""}${esc(left[0].name)} ${onItsWay(m, left[0])}.`
      : `Read by ${read.length} of ${to.length}. Not yet: ${left.map((x) => esc(x.name)).join(", ")}.`;
    return `<div class="msg-state"${left.length > 1 ? ` title="${left.map((x) => `${esc(x.name)} ${esc(onItsWay(m, x))}`).join("\n")}"` : ""}>${say}</div>`;
  };
  const noted = (m) => { const note = readNote(m); return note && note.replace(/<\/div>$/, `${canDo(m)}</div>`); };
  el.innerHTML = list.map((m) => {
    const a = S.agents.find((x) => x.name === m.sender), you = m.sender === S.human;
    if (m.kind === "event") return `<div class="msg event"><time>${clock(m.at)}</time><div class="body">${esc(m.body)}</div></div>`;
    let bodyHtml = `<div class="body">${esc(m.body)}</div>`;
    if (m.kind === "output" && (m.body.length > 280 || m.body.split(/\r?\n/).length > 4)) {
      const first = m.body.split(/\r?\n/)[0] || "";
      const preview = first.length > 90 ? first.slice(0, 90) + "..." : first;
      bodyHtml = `<details class="msg-fold" data-msg-id="${m.id}"${feedOpen.has(m.id) ? " open" : ""}><summary>${esc(preview)}</summary><div class="body">${esc(m.body)}</div></details>`;
    }
    return `<div class="msg ${m.kind}${you ? " you" : ""}"><div class="who"><span class="fam" style="${you ? color("you") : a ? agentColor(a) : color("other")}">${esc(m.sender)}</span>
      ${m.recipient !== "all" ? `<span class="muted">to ${esc(m.recipient)}</span>` : ""} ${TAGS[m.kind] ? `<span class="tag">${TAGS[m.kind]}</span>` : ""} <time>${clock(m.at)}</time></div>
      ${bodyHtml}${noted(m)}${about.has(m.id) ? `<div class="row">${mend(about.get(m.id))}</div>` : ""}</div>`;
  }).join("") || '<p class="muted">Messages between you and the agents appear here.</p>';
  if (fresh || low) el.scrollTop = el.scrollHeight;
}

/* What an agent that others wait for is doing, and whether it seems stuck. Only OpenCode and Claude Code show each step to a watcher. */
function doing(a) {
  if (a.hold === "now") return { text: "paused" };
  if (a.aside) return { text: "set aside", stuck: true };
  if (a.trouble) return { text: `failed. ${a.trouble}${a.retry_at > S.now ? ` Next try at ${clockAt(a.retry_at)}.` : ""}`, stuck: true };
  if (a.out) return { text: a.out === "login" ? "waiting for you to switch Antigravity to its account" : a.out === "model" ? "waiting for an account that has its model" : a.out === "short" ? `paused until ${clockAt(a.back)}` : "at its usage limit" };
  if (a.parked) return { text: "its model isn't loaded" };
  if (a.state === "waiting") return { text: "about to start" };
  if (a.state !== "working") return { text: a.wake === "watcher" && !itself(a) && !a.machine ? "watcher not running" : "not running", stuck: true };
  const began = a.wake === "watcher" && a.ran_at, silent = S.now - (a.heard_at || began || a.last_seen), slow = a.heard_at && !a.local ? 300 : 900;
  if (silent < 60) return { text: "working" };
  const long = plural(Math.floor(silent / 60), "minute");
  return { stuck: silent >= slow, text: a.heard_at ? `running, but silent for ${long}` : began ? `running for ${long}` : `working, last heard from ${long} ago` };
}
const goOnWithout = (a) => { const u = unanswered(); return u.left.length === 1 && u.left[0].id === a.id && u.need.length > 1 ? `<button data-act="skip">Go on without it</button> ` : ""; };
/* What the owner can do about an agent that failed or was set aside. */
const mend = (a) => `<button data-act="bring-back" data-id="${a.id}">Try again</button> ${goOnWithout(a)}${(a.model || "").includes("/") ? `<button data-act="agent" data-id="${a.id}">Change its model</button> ` : ""}<button data-act="remove-agent" data-id="${a.id}">Remove from project</button>`;
const nextTry = (a) => a.retry_at > S.now ? ` Swampnet tries it again at ${clockAt(a.retry_at)}.` : "";
/* What decides who gets a task. It can be changed at any time. */
const PREFER = [["balanced", "Balanced"], ["fast", "Fast"], ["value", "Best value"]];
const prefer = (id) => S.project.prefer ? `<label class="row small" style="flex-wrap:nowrap" title="Fast: quick agents first, and work side by side. Best value: cheap agents whose work turns out well, such as for an overnight run. An agent always has to be strong enough and within its limits.">Priority <select id="${id}" data-prefer>${options(PREFER, S.project.prefer)}</select></label>` : "";
/* How long an agent takes for a medium task, measured from its real ones. */
function pace(s) {
  if (!s) return '<span class="muted">Not known yet</span>';
  const word = !s.ratio ? "" : s.ratio <= 0.7 ? "Fast, " : s.ratio >= 1.5 ? "Slow, " : "Average, ";
  return `${word}${word ? "about" : "About"} ${s.minutes < 1 ? "1 min" : `${Math.round(s.minutes)} min`}<div class="small muted">${plural(s.n, "task")}</div>`;
}
/* Who plans, and where to change that. */
function planning() {
  if (!S.planning?.length) return "";
  const names = S.planning.map((id) => who(byId(id)));
  return `<p class="small muted">${names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names.at(-1)} plan` : `${names[0]} plans`}${S.agents.length > names.length ? ", the others build" : ""}. <button class="link" data-act="planners">Change who plans</button></p>`;
}
/* Agents that haven't answered while the others have to wait for them. */
function unanswered() {
  const p = S.project, first = p?.phase === "proposing";
  if (!first && p?.phase !== "agreeing") return { need: [], left: [] };
  const need = S.agents.filter((a) => (S.planning ? S.planning.includes(a.id) : a.joined_at) && (first || a.id !== p.lead_id));
  return { need, left: need.filter((a) => !S.answers.some((x) => x.rev === (first ? 0 : p.rev) && x.agent_id === a.id)) };
}

function drawWork() {
  const p = S.project, parts = [];
  const joined = S.agents.filter((a) => a.joined_at);
  if (p.phase === "proposing" || p.phase === "agreeing") {
    const { need, left } = unanswered();
    parts.push(`<div class="card"><h2>${p.phase === "proposing" ? "The planning agents are suggesting how to do it" : "The agents are checking the plan"}</h2>
      <p>${plural(need.length - left.length, "answer")} of ${need.length} in.${left.length ? " Waiting for:" : ""}</p>${left.length ? `<ul class="waits">${left.map((a) => { const d = doing(a); return `<li>${who(a)} <span class="${d.stuck ? "late" : "muted"}">${esc(d.text)}</span></li>`; }).join("")}</ul>` : ""}
      ${planning()}${left.length && p.go_on ? `<p class="small muted">Swampnet goes on by itself without an agent that failed or was silent for ${plural(p.go_on, "minute")}.</p>` : ""}<div><button data-act="skip"${left.length && left.length < need.length && left.every((a) => doing(a).stuck) ? ' class="primary"' : ""}>Go on without the rest</button></div></div>`);
  }
  if (p.phase === "drafting") parts.push(`<div class="card"><h2>${esc(byId(p.lead_id)?.name)} is ${p.rev ? "changing" : "writing"} the plan</h2>${byId(p.lead_id) ? `<p class="${doing(byId(p.lead_id)).stuck ? "late" : "muted"}">It is ${esc(doing(byId(p.lead_id)).text)}.</p>` : ""}<p class="muted">No code is written until the plan is agreed.</p>${planning()}</div>`);
  if (p.phase === "approval") {
    const no = S.answers.filter((x) => x.rev === p.rev && x.kind === "object");
    parts.push(`<div class="card call"><h2>Approve this plan?</h2>
      <p>${no.length ? `${plural(no.length, "agent")} still ${no.length === 1 ? "objects" : "object"}: ${no.map((x) => `${who(byId(x.agent_id))}: ${esc(x.body)}`).join("; ")}` : "The agents agree with it."} You can open a task to change who does it.</p>
      ${p.rules || p.guides.length ? `<div class="stack">${rulesField(p, "plan-rules")}<div><button data-act="save-rules">Save the rules</button></div></div>` : ""}
      <div class="row"><button class="primary" data-act="plan-ok">Approve and start building</button></div>
      <label class="sr" for="plan-note">What to change</label><textarea ${draftAttr("plan-note")} rows="2" placeholder="${no.length ? "Or have the objections fixed, and add anything else to change" : "Or say what should change"}"></textarea>
      <div><button data-act="plan-back">Send back to ${esc(byId(p.lead_id)?.name)}</button></div></div>`);
  }
  for (const q of S.questions) {
    const votes = q.votes.map((v) => `<p class="text">${who(S.agents.find((a) => a.name === v.name))} says ${v.vote}${v.why ? `: ${esc(v.why)}` : ""}</p>`).join("");
    parts.push(q.status !== "human" ? `<div class="card"><h3>Question ${q.num}, ${q.status === "revise" ? "being improved" : "being answered"}</h3><p class="text">${who(byId(q.asker_id))}: ${esc(q.body)}</p>${votes}</div>`
      : `<div class="card call"><h2>Question ${q.num} is waiting for you</h2><p class="text">${who(byId(q.asker_id))}: ${esc(q.body)}</p>${votes}
      <label class="sr" for="q-${q.id}">Your answer</label><textarea ${draftAttr(`q-${q.id}`)} rows="2" placeholder="Your answer"></textarea>
      <div class="row"><button class="primary" data-act="q-answer" data-id="${q.id}">Send answer</button><button data-act="q-ok" data-id="${q.id}">Go with ${esc(byId(q.asker_id)?.name || "the suggestion")}</button></div></div>`);
  }
  for (const r of S.passes) {
    const mine = r.status === "human" || !r.reviewer_id, rev = byId(r.reviewer_id);
    parts.push(`<div class="card ${mine ? "call" : ""}"><h3>Review ${r.num}${mine ? " needs you" : ""}</h3>
      <p>Checks tasks ${r.tasks.join(", ")} together. ${mine ? (r.notes ? esc(r.notes) : "No other agent can do it. Open the tasks to see their changes.") : `${who(rev)} is doing it.`}</p>
      <div class="row">${mine ? `<button class="primary" data-act="pass-ok" data-id="${r.id}">I checked it, it's fine</button>` : ""}<button data-act="pass-skip" data-id="${r.id}">Skip this review</button>
      <select data-pass="${r.id}" id="pass-${r.id}" aria-label="Who does review ${r.num}">${rev && !mine ? "" : '<option value="">Give it to...</option>'}${options(S.agents.filter((a) => a.joined_at).map((a) => [a.id, a.name]), mine ? "" : r.reviewer_id)}</select></div></div>`);
  }
  for (const f of S.followups) {
    const g = byId(f.agent_id), name = esc(g?.name || "An agent"), nums = f.items.map((i) => i.num).join(", ");
    if (f.status === "open") { parts.push(`<div class="card"><h3>Looking at what task ${f.task_num} changes</h3><p>${g ? who(g) : name} corrected task ${f.root} and says what that means for task ${nums}.${g?.hold === "now" ? ` It's paused, so this waits until you press Resume.` : ""}</p></div>`); continue; }
    const list = [...f.plan.drop.map((n) => `<li><strong>Drop task ${n}:</strong> ${esc(S.tasks.find((t) => t.num === n)?.title)}</li>`),
      ...f.plan.change.filter((c) => !f.plan.drop.includes(c.num)).map((c) => `<li><strong>Change task ${c.num}:</strong> ${esc(c.title)}<p class="text">${esc(c.details)}</p><p class="small muted">Files: ${esc(c.files.join(", ")) || "its agent works that out"}. Difficulty: ${esc(c.difficulty)}.</p>${c.was !== c.details ? `<details><summary>What it asks now</summary><p class="text">${esc(c.was)}</p></details>` : ""}</li>`),
      ...f.plan.add.map((c) => `<li><strong>Add a task:</strong> ${esc(c.title)}<p class="text">${esc(c.details)}</p><p class="small muted">Files: ${esc(c.files.join(", "))}. Difficulty: ${esc(c.difficulty)}.${c.after.length ? ` After task ${c.after.join(", ")}.` : ""}</p></li>`)];
    parts.push(`<div class="card call"><h2>Change the task list?</h2><p>${name} corrected task ${f.root} in task ${f.task_num} and suggests this:</p>${f.note ? `<p class="text">${esc(f.note)}</p>` : ""}<ul>${list.join("")}</ul>
      <div class="row"><button class="primary" data-act="list-ok" data-id="${f.id}">Change the tasks</button><button data-act="list-keep" data-id="${f.id}">Leave them as they are</button></div></div>`);
  }
  const groups = [["Needs you", ["stuck"]], ["Declined, another agent is asked", ["refused"]], ["Being built", ["doing", "changes", "testing"]], ["Being checked", ["review"]], ["Up next", ["todo"]], ["Proposed tasks", ["planned"]], ["Finished", ["done"]], ["Undone", ["undone"]]];
  if (p.phase === "building" || p.phase === "finished") parts.push('<div class="head"><h2>Tasks</h2><div class="row">' + prefer("prefer-tasks") + '' + (p.points.mode !== "off" || p.points.rev[0] !== "0" ? '<button data-act="points">Save points</button>' : "") + '<button class="btn-add" data-act="add-task">Add task</button></div></div>');
  for (const [title, states] of groups) {
    const list = S.tasks.filter((t) => states.includes(t.status));
    if (list.length) parts.push(`<div class="group"><h3>${title}</h3>${list.map(taskRow).join("")}</div>`);
  }
  $("work").hidden = !parts.length;
  put($("work"), parts.join(""));
}

const STATES = { planned: ["", ""], todo: ["Ready", ""], doing: ["Working", "go"], changes: ["Fixing", "go"], testing: ["Running tests", "go"], review: ["In review", "go"], stuck: ["Needs you", "call"], refused: ["Declined", ""], done: ["Done", ""], undone: ["Undone", ""] };
function taskRow(t) {
  const [label, cls] = STATES[t.status], rev = byId(t.reviewer_id);
  return `<button class="task" data-act="task" data-id="${t.id}"><span class="num">${t.num}</span><span class="title">${esc(t.title)}</span><span class="state ${cls}">${t.blocked ? "Waiting" : t.status === "done" && !t.checked ? "Done, not checked yet" : t.recheck && t.status === "review" ? "Checking again" : label}</span>
    <span class="sub">${who(byId(t.owner_id))}${t.status === "review" && rev ? `, checked by ${who(rev)}` : ""}${t.status === "refused" ? ` declined it, ${who(byId(t.asked_id))} is asked` : ""}${t.blocked ? `, ${esc(t.blocked)}` : ""}${t.status === "planned" ? `, ${t.difficulty}${t.risky ? ", risky" : ""}` : ""}<br>${esc(t.files.join(", "))}</span></button>`;
}

function localTime(t) {
  if (!t) return "";
  const d = new Date(t * 1000);
  return new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

const clockAt = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const dayAt = (t) => `${DAYS[new Date(t * 1000).getDay()]} ${clockAt(t)}`;
const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const live = (a) => S.openrouter?.on && a.name.startsWith("OpenRouter");      // its numbers come from OpenRouter itself
/* The choice shown for when an account resets: "", "day", "week-1" (Monday) or "month". */
const repeats = (a) => { const every = (a.every || "").split(" ")[0]; return every === "week" ? `week-${new Date(a.cycle_at * 1000).getDay()}` : every; };
/* What to save when that choice or its time changes. */
function resetTime(a, choice, time) {
  const [every, day] = choice.split("-"), now = new Date(S.now * 1000);
  if (!every || every === "month") return { every, resets_at: time.length > 5 ? new Date(time).getTime() / 1000 : null };
  const at = new Date(now), [h, m] = (time.slice(-5) || "00:00").split(":");
  at.setHours(+h, +m, 0, 0);
  if (every === "week") at.setDate(at.getDate() + (+day - at.getDay() + 7) % 7);
  if (at <= now) at.setDate(at.getDate() + (every === "week" ? 7 : 1));
  return { every, resets_at: at.getTime() / 1000 };
}
function resetCell(a, soon) {
  const choice = repeats(a), at = a.cycle_at || a.resets_at, clock = choice === "day" || choice.startsWith("week"), name = esc(a.name);
  const attrs = `id="reset-${a.id}" data-reset="${a.id}" aria-label="When ${name} resets"`;
  return `<div class="row"><select id="every-${a.id}" data-every="${a.id}" aria-label="How often ${name} resets">${options([["", "On a date"], ["day", "Every day"], ...[1, 2, 3, 4, 5, 6, 0].map((d) => [`week-${d}`, `Every ${DAYS[d]}`]), ["month", "Every month"]], choice)}</select>
    ${clock ? `<input type="time" ${attrs} value="${localTime(at).slice(-5)}">` : `<input type="datetime-local" ${attrs} value="${localTime(at)}">`}</div>
    ${a.cycle_at && a.resets_at && a.resets_at < a.cycle_at ? `<div class="small muted">A shorter limit ${until(a.resets_at)}</div>` : ""}${soon ? '<div class="small">Resets soon, so it gets work first</div>' : ""}`;
}
/* What is left is worked out from the last number and the work since then. */
const guessed = (a, k = "") => a[`${k}spent`] > 0 && a[`${k}read`] != null && !["app", "plan"].includes(a[`${k}source`]);
function estimate(a, k, at) {
  const left = Math.round(k ? a.short_left : a.left_pct);
  return `<strong>About ${left}%, an estimate.</strong> It was ${Math.round(a[`${k}read`])}% ${ago(at)}, before ${a[`${k}spent`] < 1.5 ? "a little work" : "some work"} here${a[`${k}rate`] == null ? ". How much a task takes is a guess until you type a new number" : ""}. <button class="link" data-act="right-number" data-id="${a.id}" data-field="${k ? "short_left" : "left_pct"}">It's right</button>`;
}
function usageSource(a) {
  const was = a.was != null ? ` It was ${Math.round(a.was)}% before.` : "", asked = a.unsure && a.source !== "agent" ? ` ${esc(a.unsure)} was asked but couldn't see it.` : "";
  if (!a.updated_at) return "Not filled in yet." + asked;
  if (a.left_pct == null) return a.source === "reset" ? `Reset ${ago(a.updated_at)}. How much is left isn't known yet.${was}` : `Cleared ${ago(a.updated_at)}.${asked}`;
  if (guessed(a)) return estimate(a, "", a.updated_at);
  return { app: `Read from the app ${ago(a.updated_at)}.`, plan: `Read from the app ${ago(a.updated_at)}.`, agent: `${esc(a.unsure || "An agent")} said this ${ago(a.updated_at)}.`, limit: `Its app said ${ago(a.updated_at)} that the limit was reached.`, reset: `Reset ${ago(a.updated_at)}.${was}` }[a.source] || `Typed in ${ago(a.updated_at)}.` + asked;
}

/* Antigravity can't tell what is left, so the owner is reminded when a number is missing or a day old. */
function typeIt(a, at) {
  const google = [...S.team, ...S.agents].some((m) => m.account_id === a.id && m.family === "gemini" && !(m.model || "").includes("/"));
  return google && !live(a) && !(S.now - at < 86400) ? `<div class="small late">${S.options?.antigravity_usage ? "Swampnet reads this when it starts Antigravity itself. Until then, please" : "Please"} type in ${at ? "today's number" : "the number"} from its usage page.</div>` : "";
}
function shortSource(a) {
  if (!a.short_at) return "Leave it empty if the plan has none.";
  if (a.short_source === "limit" && !a.short_left) return `Its app said ${ago(a.short_at)} that the limit was reached.`;
  if (guessed(a, "short_")) return estimate(a, "short_", a.short_at);
  return `${{ app: "Read from the app", agent: "An agent said this", reset: "Reset" }[a.short_source] || (a.short_left == null ? "Cleared" : "Typed in")} ${ago(a.short_at)}.`;
}
function drawUsage() {
  const el = $("view-usage"); el.className = "page";
  const rows = S.accounts.map((a) => {
    const soon = a.left_pct >= 20 && a.resets_at > S.now && a.resets_at - S.now < 86400 && a.policy !== "save";
    const name = esc(a.name), one = live(a), span = one ? "" : ' rowspan="2"', every = repeats(a);
    const box = (f, label, usual) => `<label class="row lim"><span>${label}</span><input type="number" min="0" max="100" id="${f}-${a.id}" data-account="${a.id}" data-field="${f}" value="${a[f] ?? ""}" placeholder="${usual}" aria-label="${label}, percent left on ${name}"> %</label>`;
    const cell = (f, low) => `<td><span class="row lim"><input type="number" min="0" max="100" step="any" id="${f}-${a.id}" data-account="${a.id}" data-field="${f}" value="${a[f] ?? ""}" aria-label="Percent left of ${name}'s ${f === "short_left" ? "5-hour" : "longer"} limit"> %</span></td><td>${low}</td>`;
    return `<tr${one ? "" : ' class="more"'}><td${span}><strong>${name}</strong>${one ? "" : `<div><button class="after" data-act="has-reset" data-id="${a.id}" title="Sets its limits to 100%. The usual reset day stays the same.">It has reset</button></div>`}${a.login ? `<div class="small muted">Signs in as ${esc(a.login)} <button class="link" data-act="forget-login" data-id="${a.id}" title="The next Antigravity run decides again which account this is">Forget</button></div>` : ""}</td>
      <td style="min-width:200px">${one ? (a.name === "OpenRouter" ? "Spending" : "Requests") : every === "day" ? "Daily" : every === "month" ? "Monthly" : "Weekly"}<div class="small muted">${usageSource(a)}</div>${typeIt(a, a.updated_at)}</td>${cell("left_pct", (one ? "" : box("soft_at", "Save below", 20)) + box("stop_at", "Stop at", 5))}
      <td>${one ? `<span class="small">${a.resets_at ? `It ${until(a.resets_at)}` : "No reset"}</span>` : resetCell(a, soon)}</td>
      <td${span}><select id="policy-${a.id}" data-account="${a.id}" data-field="policy" aria-label="How to spend ${name}">${options([["save", "Save it"], ["normal", "Normal"], ["spend", "Spend it first"]], a.policy)}</select>${a.part_of ? `<label class="small" style="display:block;margin-top:6px">Hardest work<select id="up_to-${a.id}" data-account="${a.id}" data-field="up_to">${options([["1", "Basic"], ["2", "Easy"], ["3", "Medium"], ["4", "Hard"], ["", "Any"]], String(a.up_to ?? ""))}</select></label>` : ""}</td></tr>
      ${one ? "" : `<tr><td>5-hour<div class="small muted">${shortSource(a)}</div></td>${cell("short_left", box("short_stop", "Pause at", 10))}
      <td><input type="time" id="short-${a.id}" data-short="${a.id}" value="${localTime(a.short_resets).slice(-5)}" aria-label="When ${name}'s 5-hour limit resets">${a.short_resets ? `<div class="small muted">It ${until(a.short_resets)}</div>` : ""}</td></tr>`}`;
  });
  const team = S.agents.map((a) => `<tr><td>${who(a)}<div class="small muted">${esc(modelName(a))}</div></td><td>${a.strength} of 6</td><td>${COST_NAMES[a.cost] || esc(a.cost)}</td><td>${pace(a.speed)}</td>
    <td>${esc(account(a)?.name || "None")}</td><td><button data-act="agent" data-id="${a.id}">Edit</button></td></tr>`);
  put(el, `<div class="inner"><div class="stack"><div class="head"><h2>Usage left</h2><button data-act="add-agent">Add an account</button></div><p class="muted">An account is a name you give an agent, to count its usage. To add one, add an agent to your team and type a new account name. Antigravity's are added by themselves when Swampnet starts it.</p><p class="muted">Copy these numbers from each app's usage page. Claude Code fills in its own when a watcher starts it, Antigravity if you turn that on below, and OpenRouter always does. Where a plan has both a weekly and a 5-hour limit, fill in both. Swampnet uses them to decide who gets each new task. An account with usage that resets within a day is used up first.</p>
    <p class="muted">Where the app can't say what is left, such as Antigravity unless Swampnet reads it, Swampnet lowers your last number a little with each task and calls it an estimate. Each time you type a new number, it learns how much its tasks really take. It can't see what you use the app for yourself, so type a new number now and then. An old one counts for less. At its reset time, an account goes back to 100%. Choose a day under <strong>Resets</strong> to repeat it every week. The 5-hour limit does this by itself, five hours later at most. If a provider resets your usage early, press <strong>It has reset</strong>.</p>
    <p class="muted"><strong>Save below</strong>: under this, the agent only gets work that nobody else is strong enough for, unless its usage resets within a day. <strong>Stop at</strong>: it finishes the task it is on and gets nothing new until the reset. <strong>Pause at</strong>: the same for the 5-hour limit, so it's back within hours. A bigger task also goes to someone else when it may not fit in what's left of the 5 hours. Others take over waiting tasks and reviews if they are strong enough.</p>
    ${S.accounts.some((a) => a.part_of) ? `<p class="muted">Claude and GPT models in Antigravity have their own, small limits, so they have their own line. <strong>Hardest work</strong> keeps bigger tasks, reviews and planning away from them, however much is left.</p>` : ""}
    <p class="muted">This counts in every project. For apps that don't report their usage, it only works as well as the numbers you type.</p>
    <div class="scroll">${rows.length ? `<table class="table"><thead><tr><th>Account</th><th>Limit</th><th>Left</th><th>When it runs low</th><th>Resets</th><th>How to spend it</th></tr></thead><tbody>${rows.join("")}</tbody></table>` : '<p>No accounts yet. Edit an agent and give it an account name.</p>'}</div></div>
    <div class="stack"><h2>Antigravity's usage</h2><div>${option("antigravity_usage", "Read it before and after each task", `For agents that Swampnet starts. It runs Google's own command, <code>agy usage</code>, which uses no model. Google's FAQ allows starting agy from another tool, but a forum reply in November 2026 said that reading usage from another app isn't supported on personal plans. In December Google's developers added this command when someone asked for one that scripts can read, without saying more about other apps. Breaking Google's rules can get Antigravity access suspended, so decide for yourself. Off, you type the numbers in.`)}</div></div>
    ${openRouterUsage(S.openrouter)}
    <div class="stack"><h2>What each agent is good for</h2><p class="muted">Strength decides how hard a task it can take. Cost breaks ties, so easy work goes to cheaper agents. Speed is the time for a medium task, measured from real tasks and their size. Waiting, stopped projects and failures don't count. Agents are compared after 2 tasks each.</p><div class="scroll"><table class="table"><thead><tr><th>Agent</th><th>Strength</th><th>Cost</th><th>Speed</th><th>Account</th><th></th></tr></thead><tbody>${team.join("")}</tbody></table></div></div></div>`);
}

function drawReviews() {
  const el = $("view-reviews"); el.className = "page";
  const pairs = S.pairings.map((x) => `<tr><td><span class="fam" style="${color(x.reviewer_family)}">${esc(famName(x.reviewer_family))}</span> checking <span class="fam" style="${color(x.author_family)}">${esc(famName(x.author_family))}</span></td>
    <td>${x.total}</td><td>${x.caught}</td><td class="wide"><div class="meter"><i style="width:${Math.round(100 * x.caught / x.total)}%"></i></div></td></tr>`);
  const log = [...S.reviews].reverse().map((r) => { const t = S.tasks.find((t) => t.id === r.task_id); return `<tr><td>${t ? `Task ${t.num}` : ""}</td><td>${esc(r.reviewer)} on ${esc(r.author)}</td><td>${{ approve: "Approved", reject: "Sent back", unsure: "Not sure" }[r.verdict]}</td><td class="wide text">${esc(r.notes)}</td></tr>`; });
  const of = ([good, n]) => (n ? `${good} of ${n}` : "None yet");
  const models = S.scoreboard.authors.map((m) => `<tr><td><span class="fam" style="${color(m.family)}">${esc(m.model === m.family ? famName(m.model) : m.model)}</span></td>
    <td class="wide">${m.n ? `${m.good} of ${plural(m.n, "task")}<div class="meter"><i style="width:${Math.round(100 * m.good / m.n)}%"></i></div>` : "None yet"}</td>
    <td>${of(m.tests)}</td><td>${of(m.reviews)}</td><td>${m.undone}</td><td>${pace(m.speed)}</td><td>${m.trusted ? "Now and then" : "Straight away"}</td></tr>`);
  const judges = S.scoreboard.reviewers.map((m) => `<tr><td><span class="fam" style="${color(m.family)}">${esc(m.model === m.family ? famName(m.model) : m.model)}</span></td>
    <td>${m.total}</td><td>${m.found}</td><td>${m.overruled}</td><td>${m.unsure}</td></tr>`);
  put(el, `<div class="inner"><div class="stack"><h2>How each model's work turns out</h2><p class="muted">First tries only, across all your projects. Swampnet uses this to choose who gets a task once a model has 3 or more. A model's work is checked straight away until 3 of its tasks have been reviewed, and again if 2 of its last 5 were sent back.</p>
    ${models.length ? `<div class="scroll"><table class="table"><thead><tr><th>Model</th><th>Went well first time</th><th>Passed tests</th><th>Passed review</th><th>Undone by you</th><th>Speed</th><th>Its work is checked</th></tr></thead><tbody>${models.join("")}</tbody></table></div>` : "<p>No finished tasks yet.</p>"}</div>
    ${judges.length ? `<div class="stack"><h2>Who finds real problems</h2><p class="muted">Overruled means you approved work that the reviewer had sent back.</p><div class="scroll"><table class="table"><thead><tr><th>Reviewer</th><th>Tasks reviewed</th><th>Sent back</th><th>Overruled</th><th>Not sure</th></tr></thead><tbody>${judges.join("")}</tbody></table></div></div>` : ""}
    <div class="stack"><h2>Which pairings catch mistakes</h2><p class="muted">Counted across all your projects.</p>
    ${pairs.length ? `<div class="scroll"><table class="table"><thead><tr><th>Pairing</th><th>Reviews</th><th>Sent back</th><th>Share sent back</th></tr></thead><tbody>${pairs.join("")}</tbody></table></div>` : "<p>Nothing has been reviewed yet.</p>"}</div>
    ${S.decisions.length ? `<div class="stack"><h2>Decisions in this project</h2><p class="muted">Design questions that were settled, including those the agents settled without you.</p><div class="scroll"><table class="table"><thead><tr><th>Question</th><th>Asked by</th><th>What was suggested</th><th>How it was settled</th></tr></thead><tbody>${S.decisions.map((q) => `<tr><td>${q.num}</td><td>${who(byId(q.asker_id))}</td><td class="wide text">${esc(q.body)}</td><td>${esc(q.decision)}</td></tr>`).join("")}</tbody></table></div></div>` : ""}
    ${log.length ? `<div class="stack"><h2>Reviews in this project</h2><div class="scroll"><table class="table"><thead><tr><th>Task</th><th>Who</th><th>Result</th><th>What they said</th></tr></thead><tbody>${log.join("")}</tbody></table></div></div>` : ""}</div>`);
}

/* ---- dialogs ---- */

function show(kind, id) {
  for (const k of Object.keys(drafts)) if (k.startsWith("d-")) delete drafts[k];
  open = { kind, id }; undoing = null;
  $("dialog").dataset.kind = kind;
  $("dialog-body")._html = null;
  if (["agent", "mate", "add-agent"].includes(kind) && !ratings && S.openrouter) loadRatings();
  drawDialog();
  if (!$("dialog").open) $("dialog").showModal();
  $("dialog").scrollTop = 0;
}
const close = () => $("dialog").close();
/* What the Updates page and the dialog show. Nothing is downloaded before Update is pressed. */
const UPDATE_STEPS = { checking: "Asking GitHub...", downloading: "Downloading and checking the new version...", testing: "Starting it once, away from your own data, to see if it works here...", restarting: "Swampnet closes now and opens again by itself. That takes about a minute." };
function updateBox(u) {
  const n = u.new, go = (act, label, main = true) => `<button type="button"${main ? ' class="primary"' : ""} data-act="${act}">${label}</button>`;
  const problem = u.problem ? `<p class="late" role="alert">${esc(u.problem)}</p>` : "";
  if (u.step && u.step !== "ask") return `<p role="status">${UPDATE_STEPS[u.step] || ""}</p>`;
  if (!n) return `${problem}<p>You have version ${esc(u.version)}${u.checked && !u.problem ? `, the newest when Swampnet last asked, ${ago(u.checked)}` : ""}.</p><div class="row">${go("update-check", "Check for updates", false)}</div>`;
  if (u.step === "ask") return `<p><strong>You or someone else changed ${u.yours.length > 1 ? `these ${u.yours.length} files` : "this file"} of Swampnet.</strong> The update replaces ${u.yours.length > 1 ? "them" : "it"}. Copies of yours stay in <code>Data/update/before-${esc(u.version)}/files</code>.</p>
    <ul class="small update-files">${u.yours.map((f) => `<li><code>${esc(f)}</code></li>`).join("")}</ul><div class="row">${go("update-go", "Replace and update")}${go("update-cancel", "Don't update", false)}</div>`;
  return `<p><strong>Version ${esc(n.version)} is out.</strong> You have ${esc(u.version)}.</p>
    ${(n.notes || []).map((v) => `${n.notes.length > 1 ? `<h3>${esc(v.version)}</h3>` : ""}<ul>${v.lines.map((l) => `<li>${esc(l)}</li>`).join("")}</ul>`).join("") || '<p class="muted">It came without notes on what is new.</p>'}
    ${problem}${u.busy.length ? `<p class="late">Still working: ${esc(names(u.busy))}. The update ends them, and they carry on with their tasks afterwards. To let them finish first, use Pause, After the work each is on.</p>` : ""}
    <p class="small muted">Swampnet closes, updates and opens again. Your settings, agents and projects stay. If the new version doesn't start, the one you have comes back.</p>
    <div class="row">${go("update-start", `Update to ${esc(n.version)}`)}${go("update-check", "Check again", false)}</div>`;
}
const LOOK = () => option("look_for_updates", "Look for updates once a day", "Swampnet asks GitHub for the newest version number and shows a line here when there is one. It sends nothing about you, and never updates by itself.");
const closeRow = (main) => `<div class="row">${main}<button type="button" class="plain" data-act="close">Close</button></div>`;
const field = (label, control, hint = "") => `<label class="field"><span>${label}</span>${control}${hint ? `<span class="small muted" style="font-weight:400">${hint}</span>` : ""}</label>`;

const onTeam = {
  claude: () => S.team.some((m) => m.family === "claude"), antigravity: () => S.team.some((m) => m.family === "gemini"),
  codex: () => S.team.some((m) => m.family === "gpt" && !m.runs_on && !(m.model || "").includes("/")),
  card: (c) => S.team.some((m) => m.card === c.card || (m.runs_on === "launchpad" && !m.card && `${c.name} ${c.card} ${c.family}`.toLowerCase().includes(m.family))),
};
const THERE = "If a copy of this project is there already, type its folder and only what differs is sent. Files there that differ are moved to .swampnet in that folder, and files the project doesn't have are left alone.";
const thereField = (m) => field(`Folder on ${esc(m.connected ? m.machine : "the other computer")}`, `<input name="there-${m.id}" ${draftAttr(`d-there-${m.id}`)} placeholder="Optional, such as ~/projects/my-app">`, THERE);
/* For agents in an app the owner has open, where that app's own setting decides. */
const LESS_ASKING = {
  claude: "In Claude Code, press Shift+Tab until it says auto mode, or pick Auto in the mode menu.",
  gemini: "In Antigravity, choose the Auto preset under its permission settings. In its command line, press Shift+Tab until it says auto. On Windows that needs Windows 11 24H2 or newer.",
  gpt: "In Codex, type /permissions and choose Approve for me.",
};
const SHARE = [["private", "Files with passwords and keys", "Such as .env and .pem. The agent there can read them, and so can the company behind its model. Between computers they are only encrypted by your private network, such as ZeroTier."],
  ["links", "Links and shortcut folders", "What they lead to is copied, also from outside the project folder. Changes made there don't come back."],
  ["folders", "Folders that tools make, such as node_modules, venv and build", "Ones made on Windows often don't work on Linux. If that computer already has its own, it keeps it. Changes made there don't come back."],
  ["git", "The .git folder", "The project's history, and any sign-in saved in it. Commits made there stay there, so this PC's history can't be damaged."]];
/* What an agent on another computer doesn't get. */
function leftOut() {
  const out = S.project.left_out, list = (xs) => xs.map((x) => `<code>${esc(x)}</code>`).join(", ");
  if (!out || !out.files.length && !out.folders.length) return "";
  return `<details><summary>What isn't copied there</summary><p>To copy these too, open this project's settings and look under Other computers.</p>${out.files.length ? `<p>Files that may hold passwords or keys, links, and files that couldn't be read: ${list(out.files)}${out.more ? ` and ${out.more} more` : ""}</p>` : ""}
    ${out.folders.length ? `<p>Folders that tools make again by themselves: ${list(out.folders)}</p>` : ""}</details>`;
}
const setupBox = (k, l, note = "", have = false) => `<label class="check"><input type="checkbox" name="agent" value="${esc(k)}" ${draftAttr(`d-a-${esc(k)}`)}${have ? " checked disabled" : ""}> <span>${esc(l)} <span class="small muted">${have ? "on your team" : note}</span></span></label>`;
function setupChoices() {
  const pad = local?.launchpad.models || [], apps = local?.apps, missing = (app) => apps && !apps[app] ? "its command isn't installed here yet, and the desktop app doesn't include it" : "";
  return [setupBox("claude", "Claude Code", missing("claude"), onTeam.claude()), setupBox("antigravity", "Antigravity", missing("agy"), onTeam.antigravity()), setupBox("codex", "Codex", missing("codex"), onTeam.codex()),
    ...pad.map((m) => setupBox(`pad:${m.card}`, m.name, m.context && m.context < 65536 ? `on this computer, remembers only ${Math.round(m.context / 1024)}K` : "on this computer", onTeam.card(m))),
    ...(S.openrouter ? [setupBox("local", pad.length ? "Another local model" : "A model on this computer", local?.servers.length ? `from ${esc(local.servers.map((x) => x.name).join(" or "))}` : "from Ollama, LM Studio or similar"),
    setupBox("openrouter", "Models from OpenRouter", "free and cheap ones, such as DeepSeek"), setupBox("api", "Add an API (BYOK)", "free tiers & subscriptions via OpenCode")] : [])].join("");
}
/* Who works on the new project. Everyone, or whoever was ticked last time. */
function pickChoices() {
  const last = JSON.parse(localStorage.picked || "null");
  return S.team.map((m) => `<label class="check"><input type="checkbox" name="member" value="${m.id}" ${draftAttr(`d-m-${m.id}`)}${!last || last.includes(m.id) ? " checked" : ""}> <span>${who(m)} <span class="small muted">${aboutMate(m)}</span></span></label>${m.machine ? thereField(m) : ""}`).join("");
}
const modelAndLevel = (m) => esc(modelName(m)) + (m.effort ? ` (${(EFFORTS[m.effort] || m.effort).toLowerCase()} thinking)` : "");
const aboutMate = (m) => [modelAndLevel(m), account(m) ? `account ${esc(account(m).name)}` : "", m.machine ? (m.connected ? `on ${esc(m.machine)}, connected` : `on ${esc(m.machine)}, not connected`) : "on this computer"].filter(Boolean).join(", ");
const whereField = (m) => S.remote ? field("Where it runs", `<select name="elsewhere" ${draftAttr("d-elsewhere")}>${options([["", "On this computer"], ["1", "On another computer, with the account that is signed in there"]], m?.machine ? "1" : "")}</select>`) : "";
const wakeChoice = (a) => a ? (a.wake_mode || a.wake) : "follow";
const modelSource = (m) => {
  if (m.machine) return "Other computers";
  const mod = String(m.model || ""), ro = String(m.runs_on || "");
  if (mod.startsWith("openrouter/")) return "OpenRouter";
  if (ro.startsWith("custom:")) {
    const slug = ro.slice(7), hit = (S.custom_apis || []).find((x) => x.slug === slug);
    return hit ? hit.name : slug;
  }
  if (ro === "launchpad") return "Local (Launchpad)";
  if (ro) return "Local server";
  if (mod.includes("/")) {
    const pref = mod.split("/")[0].toLowerCase();
    if (isLocalOC(pref)) return `Local (${localOCLabel(pref)})`;
    const hit = API_PROVIDERS.find((p) => p.id === pref);
    return hit ? hit.account || hit.label : pref;
  }
  return "Apps on this computer";
};
const sourceOrder = (k) => k === "Apps on this computer" ? 0 : k === "OpenRouter" ? 1 : k === "Local (Launchpad)" ? 3 : k.startsWith("Local ") ? 4 : k === "Other computers" ? 5 : 2;
const teamRow = (m) => `<div class="offer team-row" style="${color(m.family)}"><div class="team-info">${who(m)}<div class="small muted">${[modelAndLevel(m), account(m) ? `account ${esc(account(m).name)}` : "", m.machine ? (m.connected ? `on ${esc(m.machine)}, connected` : `on ${esc(m.machine)}, not connected`) : ""].filter(Boolean).join(", ")}</div></div>
      <div class="team-acts"><select class="team-wake" data-mate-wake="${m.id}" id="wake-${m.id}" aria-label="How ${esc(m.name)} starts">${options([["follow", "Follow setting"], ["watcher", "Always auto"], ["self", "Always paste"]], wakeChoice(m))}</select>
      ${m.machine && !m.connected ? `<button type="button" data-act="mate" data-id="${m.id}">Set it up</button>` : ""}<button type="button" data-act="mate" data-id="${m.id}" aria-label="Edit ${esc(m.name)}">Edit</button></div></div>`;
const teamList = (flat = false) => {
  const groups = new Map();
  for (const m of S.team) {
    const src = modelSource(m);
    if (!groups.has(src)) groups.set(src, []);
    groups.get(src).push(m);
  }
  const ordered = [...groups.entries()].sort((a, b) => sourceOrder(a[0]) - sourceOrder(b[0]) || a[0].localeCompare(b[0]));
  const body = ordered.map(([src, items]) => {
    const key = `team-${src.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`;
    return `<details class="group-fold team-group" data-fold="${key}"${folded(key) ? " open" : ""}><summary><h3 class="team-group-head">${esc(src)} <span class="small muted group-count">${items.length}</span></h3></summary><div class="team-group-body">${items.map(teamRow).join("")}</div></details>`;
  }).join("") || "<p>No models added yet.</p>";
  return `<div class="${flat ? "team-list" : "offers team-list"}">${body}</div>
    ${S.team.some((m) => m.family === "gemini" && m.wake === "watcher") ? `<p class="small muted">${AGY} To be on the safe side, choose "Always paste".</p>` : ""}`;
};
const HOW = [["follow", "Follow project setting"], ["watcher", "Always auto, Swampnet starts it"], ["self", "Always paste into its app"]];
const AGY = "Antigravity starts through its command line, agy. Google's FAQ allows starting it from another tool, but breaking Google's terms can get Antigravity access suspended, so read them first. On Windows 10 it can only edit files, unless you let it run any command under How the agents start in the project's settings.";

// Does its watcher start it in OpenCode?
const inOpenCode = (a) => a.watch?.includes(" watch opencode");
const OPENCODE = "<strong>In OpenCode:</strong> version 2 goes on by itself when the wait command finishes. Everything stays in one conversation, which OpenCode shortens when it is full. For a model that remembers little, let Swampnet start it, so that each start is a new conversation. The agent uses the model you picked in OpenCode.";

/* What an agent can also do, as ticks. They start as what Swampnet knows about its app (S.usual) and about this agent (f.usual). As long as
   nobody changes them nothing is saved, so that they follow a new model or a later version of the list. */
const COMMON = ["make images", "search the web", "read images", "read PDFs"];
const listed = (f) => inOwnApp(f) ? S.usual[drafts["d-family"] ?? f.family] || [] : [];
const usual = (f) => f.usual && (drafts["d-family"] ?? f.family) === f.family && (drafts["d-model"] ?? f.model) === f.model ? f.usual
  : listed(f).filter((x) => x.unless !== "no paid plan" && !(x.unless === "other model" && /claude|opus|sonnet|haiku|\bgpt/i.test(drafts["d-model"] ?? f.model ?? ""))).map((x) => x.what);
const words = (text) => (text || "").split(",").map((x) => x.trim()).filter(Boolean);
const same = (a, b) => a.toLowerCase() === b.toLowerCase();
const canKey = (what) => `d-can-${what.replace(/\W+/g, "-")}`;
function canState(f) {
  const known = listed(f), rows = [...COMMON, ...known.map((x) => x.what).filter((x) => !COMMON.includes(x))];
  const said = words(f.skills), now = !said.length ? usual(f) : same(said[0], "none") && said.length === 1 ? [] : said;
  return { known, rows: rows.map((what) => ({ what, on: drafts[canKey(what)] ?? now.some((x) => same(x, what)) })), other: drafts["d-can-other"] ?? now.filter((x) => !rows.some((r) => same(r, x))).join(", ") };
}
function skillsOf(f) {
  const { rows, other } = canState(f), out = [...rows.filter((r) => r.on).map((r) => r.what), ...words(other)], base = usual(f);
  return out.length === base.length && out.every((x) => base.some((y) => same(x, y))) ? "" : out.join(", ") || "none";
}
const resetCan = () => { for (const k of Object.keys(drafts)) if (k.startsWith("d-can-")) delete drafts[k]; };
function canField(f) {
  const { known, rows, other } = canState(f), notes = known.filter((x) => x.note).map((x) => x.note), app = { claude: "Claude Code", gemini: "Antigravity", gpt: "Codex" }[drafts["d-family"] ?? f.family];
  return `<fieldset class="can"><legend>Can also do</legend>
    <div class="can-list">${rows.map(({ what, on }) => { const t = known.find((x) => x.what === what)?.tool; return `<label class="check"><input type="checkbox" ${draftAttr(canKey(what))}${on ? " checked" : ""}> <span>${esc(what[0].toUpperCase() + what.slice(1))}${t ? ` <span class="muted">with ${esc(t)}</span>` : ""}</span></label>`; }).join("")}</div>
    <input ${draftAttr("d-can-other")} value="${esc(other)}" placeholder="Anything else, separated by commas" aria-label="Anything else it can do, separated by commas">
    <p class="small muted">The planners see this, and tasks that need it go to an agent that can. ${known.length ? `The ticks follow the documentation of ${app}, and not each of them was tried. ` : "Swampnet has no list for this one. It only knows for some models whether they can read images. "}${notes.map(esc).join(" ")}</p></fieldset>`;
}

const followsField = (a) => (drafts["d-family"] ?? a.family) !== "gemini" || (drafts["d-model"] ?? a.model ?? "").includes("/") ? "" : field("Google account it works with", `<select name="own_account" ${draftAttr("d-own")}>${options([["", "Whichever Antigravity is signed in with"], ["1", "Only the account named here"]], drafts["d-own"] ?? (a.own_account ? "1" : ""))}</select>`, "With the first, one agent is enough for all your accounts. Swampnet sees which one you switched to, and adds new ones to the Usage page. It counts when Swampnet starts the agent.");

function agentFields(a, auto = true) {
  const f = a || { family: "claude", ...S.families.claude };
  return `<div class="two">${field("Model family", `<select name="family" ${draftAttr("d-family")}>${options([...Object.entries(NAMES).filter(([k]) => k !== "you"), ...(NAMES[f.family] ? [] : [[f.family, famName(f.family)]])], f.family)}</select>`)}
      ${isOffer(f) && offers?.length ? field("Model", modelSelect(f)) : field("Model", `<input name="model" ${draftAttr("d-model")} value="${esc(f.model)}" placeholder="${f.family === "gemini" ? "Gemini Neon, Gemini Helium..." : f.family === "gpt" ? "GPT-6.2-Sol, GPT-6-Luna..." : "Opus, Sonnet, Haiku..."}">`)}</div>
    ${isOffer(f) ? `${offers?.length ? `<p class="small muted">With another model, ${esc(f.name)} keeps its name.</p>` : ""}${effortField(f)}` : a ? effortField(f) : ""}
    <div class="three">${field("Strength", `<select name="strength" ${draftAttr("d-strength")}>${options(STRENGTHS, f.strength)}</select>`)}
      ${field("Cost to run", `<select name="cost" ${draftAttr("d-cost")}>${options(Object.entries(COST_NAMES), f.cost)}</select>`)}
      ${field("Account", `<input name="account" ${draftAttr("d-account")} value="${esc(a ? account(a)?.name : "")}" placeholder="Any name" autocomplete="off">`)}</div>
    ${a ? formNote(f) : ""}
    <p class="small muted">The account is only a name for counting usage. Agents with the same name share one figure on the Usage page. Leave it empty for free models. Which sign-in an agent really uses is the one in its own app, on the computer where it runs.</p>
    ${followsField(f)}
    ${canField(f)}
    ${field("How it starts", `<select name="wake" ${draftAttr("d-wake")}>${options(HOW, wakeChoice(a))}</select>`,
      "Follow project setting uses the Automatic / I paste toggle on each project. Always auto or Always paste overrides it for this agent.")}
    <p class="small muted">${AGY}</p>`;
}

const abilities = () => [...new Set(S.agents.filter((a) => a.joined_at && !a.aside).flatMap((a) => a.can.map((x) => x.toLowerCase())))];

const dollars = (n) => n == null ? "?" : `$${n < 0.1 && n > 0 ? n.toFixed(3) : n.toFixed(2)}`;
const room = (n) => n >= 1e6 ? `${+(n / 1e6).toFixed(1)}M` : `${Math.round(n / 1000)}K`;

const offer = (name, about, attrs, again) => `<div class="offer"><div><strong>${esc(name)}</strong><div class="small muted">${esc(about)}</div></div><button type="button" ${attrs} aria-label="Add ${esc(name)}">${again ? "Add another" : "Add"}</button></div>`;

/* A Launchpad model to add: which of its presets, the recommended one first, and how hard its tasks may be. */
const compactPreset = (x, m, includeRec = true) => {
  const rec = includeRec && x.id === m.profile && m.presets.length > 1 ? " (rec)" : "";
  const ctxMatch = /\b(\d+K)\b/i.exec(x.short || "");
  const bits = String(x.about || "").split(",").map((s) => s.trim()).filter(Boolean).map((s) => {
    const r = /^remembers (\d+K)$/i.exec(s);
    if (r) return ctxMatch && ctxMatch[1].toUpperCase() === r[1].toUpperCase() ? "" : r[1];
    return s.replace(/^thinks first$/i, "thinks").replace(/^answers straight away$/i, "fast").replace(/^reads pictures$/i, "vision");
  }).filter(Boolean);
  return `${x.short}${rec}${bits.length ? ` · ${bits.join(" · ")}` : ""}`;
};
const presetOptions = (m, now) => options((m.presets || []).map((x) => [x.id, compactPreset(x, m)]), now || m.profile);
const presetWhyText = (m) => `${m.presets.length > 1 && !m.tight ? `${m.presets[0].short} is recommended. ` : ""}${m.why || ""}`.trim();
const presetWhy = (m) => `${m.presets.length > 1 && !m.tight ? `<strong>${esc(m.presets[0].short)}</strong> is recommended. ` : ""}${esc(m.why || "")}`;
const COST_NAMES = { free: "Free", low: "Low", medium: "Medium", high: "High", very_high: "Very high" };
const costLabel = (c) => (COST_NAMES[c] || c || "").toLowerCase();
const STRENGTHS = [[1, "1, basic (small jobs only)"], [2, "2, easy tasks"], [3, "3, medium tasks"], [4, "4, hard tasks"], [5, "5, very hard tasks"], [6, "6, extreme (hardest tasks)"]];
const cleanLocalCands = (...items) => {
  const out = [];
  for (const raw of items) {
    if (!raw) continue;
    const s = String(raw).trim();
    out.push(s);
    const stripped = s
      .replace(/\([^)]*\)/g, " ")
      .replace(/\b(gsq[- ]?rco|uncensored|abliterated|ternary|thinking|instruct|chat|base|mtp|gguf|awq|gptq|fp8|fp16|bf16|int4|int8|q\d(?:_[a-z0-9]+)*|mlx|exl2)\b/gi, " ")
      .replace(/\s+/g, " ").trim();
    if (stripped && stripped !== s) out.push(stripped);
  }
  return [...new Set(out)];
};
const localRatingFor = (...items) => {
  const cands = cleanLocalCands(...items);
  const rt = ratingFor(cands), swe = sweFor(cands);
  if (!rt && !swe) return null;
  const rm = withMode({ score: rt?.score ?? null, coding_score: rt?.coding_score ?? null, engineering_score: rt?.engineering_score ?? null, both_score: rt?.both_score ?? null, swe, strength: rt?.strength ?? 2, context: rt?.context || 0 });
  return (hasRating(rm) || rm.swe) ? rm : null;
};
function padModel(m) {
  const k = esc(m.card), again = onTeam.card(m), n = (m.presets || []).length;
  const hasVision = (m.presets || []).some((x) => x.vision);
  const rm = localRatingFor(m.name, m.card, m.family);
  const defStrength = Math.min(5, m.tight ? 1 : rm ? rm.strength : m.strength || 2);
  const defPreset = (m.presets || []).find((x) => x.id === m.profile) || m.presets?.[0];
  const strengthText = rm ? levelOf(rm) : (STRENGTHS.find(([v]) => v === defStrength)?.[1] || `${defStrength}, easy tasks`);
  const summaryBits = [rm ? `<strong>${esc(strengthText)}</strong>` : esc(strengthText), defPreset ? esc(compactPreset(defPreset, m, false)) : ""].filter(Boolean);
  const tightLine = m.tight ? (m.context ? `${Math.round(m.context / 1024)}K context (OpenCode uses ~16K) — best for small tasks.` : "Small context window — best for small tasks.") : "";
  const tags = `<span class="free-tag">Free</span>${m.tight ? `<span class="meta-tag warn-pill">Tight fit</span>` : ""}${hasVision ? `<span class="meta-tag">Vision</span>` : ""}`;
  return `<div class="offer pad"><div><div class="pad-head"><strong>${esc(m.name)}</strong>${tags}</div>
    <div class="small muted">${summaryBits.join(" · ")}</div>
    ${m.tight ? `<p class="small late" title="${esc(m.why || "")}">${esc(tightLine)}</p>` : ""}
    ${n ? `<details class="pad-opts" data-fold="pad-opt-${k}"${folded(`pad-opt-${k}`, false) ? " open" : ""}><summary class="small">Preset &amp; strength</summary>
      <div class="two" title="${esc(presetWhyText(m))}">${field("Preset", `<select ${draftAttr(`d-preset-${k}`)}>${presetOptions(m)}</select>`)}${field("Strength", `<select ${draftAttr(`d-strong-${k}`)}>${options(STRENGTHS.slice(0, 5), defStrength)}</select>`)}</div>
      <p class="small muted">${presetWhy(m)}</p></details>` : ""}</div>
    <button type="button" class="${again ? "btn-added" : "btn-add"}" data-act="local-add" data-card="${k}" data-profile="${esc(m.profile || "")}" data-strength="${defStrength}" aria-label="Add ${esc(m.name)}">${again ? "Add another" : "Add"}</button></div>`;
}
const padOf = (a) => a.runs_on === "launchpad" && local?.launchpad.models.find((m) => m.card === a.card && m.presets?.length);

/* What OpenRouter's list and the public ratings DB say about a model. */
const hasRating = (m) => m?.score != null || m?.coding_score != null;
const rateBy = () => localStorage.rateBy || "both";
const ratingBests = () => ({
  bs: ratings?.best_score || Math.max(0, ...(offers || []).map((x) => x.score || 0)),
  bc: ratings?.best_coding || Math.max(0, ...(offers || []).map((x) => x.coding_score || 0)),
});
const engOffsets = () => {
  if (ratings?.eng_offsets && (ratings.eng_offsets.intel != null || ratings.eng_offsets.coding != null)) return ratings.eng_offsets;
  const rows = Object.values(ratings?.scores || {}).length ? Object.values(ratings.scores) : (offers || []);
  const id = [], cd = [];
  for (const x of rows) {
    if (x?.engineering_score == null) continue;
    if (x.score != null) id.push(x.score - x.engineering_score);
    if (x.coding_score != null) cd.push(x.coding_score - x.engineering_score);
  }
  const avg = (a) => a.length >= 3 ? Math.round((a.reduce((s, n) => s + n, 0) / a.length) * 100) / 100 : null;
  return { intel: avg(id), coding: avg(cd) };
};
const swampInfo = (m) => {
  const { bs, bc } = ratingBests();
  const s = m?.score, c = m?.coding_score, e = m?.engineering_score;
  if (s != null && c != null && bs > 0 && bc > 0) {
    return { avg: Math.round(((s / bs) + (c / bc)) * 50), est: false, est_score: null, est_coding: null };
  }
  const off = engOffsets();
  const est_score = s == null && e != null && off.intel != null && bs > 0 ? Math.round(Math.max(0, Math.min(bs, e + off.intel)) * 10) / 10 : null;
  const est_coding = c == null && e != null && off.coding != null && bc > 0 ? Math.round(Math.max(0, Math.min(bc, e + off.coding)) * 10) / 10 : null;
  const su = s ?? est_score, cu = c ?? est_coding;
  const parts = [su != null && bs > 0 ? su / bs : null, cu != null && bc > 0 ? cu / bc : null].filter((x) => x != null);
  if (!parts.length) return { avg: null, est: false, est_score: null, est_coding: null };
  return { avg: Math.round((parts.reduce((a, b) => a + b, 0) / parts.length) * 100), est: true, est_score, est_coding };
};
const ratingRatio = (m, mode = rateBy()) => {
  const { bs, bc } = ratingBests();
  const sp = m?.score != null && bs > 0 ? m.score / bs : null;
  const cp = m?.coding_score != null && bc > 0 ? m.coding_score / bc : null;
  if (mode === "coding") return cp ?? sp;
  if (mode === "intel") return sp ?? cp;
  const sw = m?.swamp_avg != null ? m.swamp_avg : swampInfo(m).avg;
  if (sw != null) return sw / 100;
  const parts = [sp, cp].filter((x) => x != null);
  return parts.length ? parts.reduce((a, b) => a + b, 0) / parts.length : null;
};
const strengthByMode = (m, mode = rateBy()) => {
  if (!hasRating(m)) return m?.strength || 3;
  const r = ratingRatio(m, mode);
  if (r == null) return m?.strength || 3;
  return 1 + [.20, .35, .55, .72, .88].filter((step) => r >= step).length;
};
const bothPct = (m) => { const r = ratingRatio(m, "both"); return r == null ? null : Math.round(r * 100); };
const withMode = (m) => {
  const sw = swampInfo(m);
  const next = { ...m, swamp_avg: sw.avg ?? m.swamp_avg ?? null, swamp_est: sw.avg != null ? sw.est : !!m.swamp_est, est_score: sw.est_score, est_coding: sw.est_coding };
  return { ...next, strength: strengthByMode(next), both_score: next.both_score ?? bothPct(next) };
};
const sweNorm = (s) => String(s || "").toLowerCase().split("/").pop().split(":")[0].replace(/\+/g, "plus").replace(/(\d)p(\d)/g, "$1$2").replace(/[^a-z0-9]+/g, "");
const sweFor = (s) => {
  const map = ratings?.swe_scores; if (!map) return null;
  for (const cand of (Array.isArray(s) ? s : [s])) {
    const hit = cand && map[sweNorm(cand)];
    if (hit) return hit;
  }
  return null;
};
const BENCH_NAMES = { verified: "SWE", lite: "SWE Lite", pro: "SWE Pro", tb21: "TB 2.1", lcb6: "LCB v6", deepswe: "DeepSWE" };
const sweText = (swe) => swe ? `${BENCH_NAMES[swe.board] || "SWE"} ${swe.resolved}%${swe.self_reported ? " · self-reported" : ""}` : "";
const aaEffortsFor = (s) => {
  const list = ratings?.aa_models; if (!list?.length) return [];
  const cands = (Array.isArray(s) ? s : [s]).filter(Boolean);
  for (const item of cands) {
    const raw = String(item).toLowerCase().split(":")[0];
    const parts = raw.split("/"), tail = parts.pop(), vend = parts.pop() || "";
    const bare = tail.replace(/[-.]0$/, "");
    const keys = [sweNorm(tail), ...(bare !== tail ? [sweNorm(bare)] : []), ...(vend ? [sweNorm(vend + tail), ...(bare !== tail ? [sweNorm(vend + bare)] : [])] : [])].filter(Boolean);
    for (const k of keys) {
      const hits = list.filter((x) => x.key === k);
      if (hits.length) return hits;
    }
  }
  return [];
};
const aaScoreFor = (s) => {
  const vals = aaEffortsFor(s).map((x) => x.score).filter((v) => v != null);
  return vals.length ? Math.max(...vals) : null;
};
const aaEffortLine = (s) => {
  const rows = aaEffortsFor(s);
  if (!rows.length) return "";
  const order = { none: 0, "non-reasoning": 0, minimal: 1, low: 2, medium: 3, high: 4, xhigh: 5, max: 6, "": 7 };
  const sorted = [...rows].sort((a, b) => (order[a.effort] ?? 9) - (order[b.effort] ?? 9));
  const bits = sorted.map((r) => {
    const val = [r.score != null ? `${Math.round(r.score)}` : "", r.coding_score != null ? `c${Math.round(r.coding_score)}` : ""].filter(Boolean).join("/");
    return `${r.effort || "default"} ${val}${r.tok_s ? ` (${r.tok_s} tok/s)` : ""}`;
  });
  return `<div class="small muted">AA${ratings?.aa_version ? ` ${esc(ratings.aa_version)}` : ""}: ${bits.join(" · ")}</div>`;
};
const aaKeyBox = () => {
  const s = ratings?.sources || {};
  const parts = [
    s.openrouter ? `${Object.keys(ratings?.scores || {}).length} AA v5 models` : "",
    s.swe_bench ? `${Object.keys(ratings?.swe_scores || {}).length} SWE-bench` : "",
    s.free_llm ? `${Object.keys(ratings?.free_llm || {}).length} free providers` : "",
  ].filter(Boolean);
  return `<div class="stack"><h2>Model scores</h2>
    <p class="muted">Used to rate and sort models across OpenRouter and Add an API. Cached for 24 hours in <code>Data/model_ratings.json</code>.</p>
    <div class="row" style="flex-wrap:wrap"><span class="small muted">${parts.length ? parts.join(" · ") : ratings ? "No cached scores yet." : "Loading cached scores..."}</span><button type="button" data-act="api-refresh" style="margin-left:auto">Refresh scores</button></div>
    <div class="stack"><h3>Artificial Analysis API key (optional)</h3>
      <p class="small muted">Free key (1,000 req/day) adds per-effort Intelligence Index scores (coding &amp; speed need a paid plan) from <a href="https://artificialanalysis.ai/" target="_blank" rel="noopener">Artificial Analysis</a>'s <code>/free</code> endpoint. Stored locked with Windows DPAPI on Windows.</p>
      ${ratings?.aa_on
        ? `<div class="row"><span class="free-tag">Connected</span><span class="small muted">${(ratings.aa_models || []).length} scored entries${ratings.aa_version ? ` (${esc(ratings.aa_version)})` : ""}</span><button type="button" class="plain danger" data-act="aa-forget" style="margin-left:auto">Remove key</button></div>`
        : `<div class="row" style="flex-wrap:wrap"><input type="password" ${draftAttr("d-aakey")} placeholder="Paste Artificial Analysis API key" autocomplete="off" style="flex:1;min-width:180px"><button type="button" class="primary" data-act="aa-save">Save key</button><a class="btn" href="https://artificialanalysis.ai/api-key-management-redirect" target="_blank" rel="noopener">Get free key ↗</a></div>`}</div>
  </div>`;
};
const LEVELS = [
  ["extreme", "Good for extreme tasks", (m) => hasRating(m) && strengthByMode(m) >= 6],
  ["very_hard", "Good for very hard tasks", (m) => hasRating(m) && strengthByMode(m) === 5],
  ["hard", "Good for hard tasks", (m) => hasRating(m) && strengthByMode(m) === 4],
  ["medium", "Good for medium tasks", (m) => hasRating(m) && strengthByMode(m) === 3],
  ["easy", "Good for easy tasks", (m) => hasRating(m) && strengthByMode(m) === 2],
  ["basic", "Good for basic tasks", (m) => hasRating(m) && strengthByMode(m) <= 1],
  ["unrated", "Not rated", (m) => !hasRating(m)],
];
const scoreBits = (m) => [m?.coding_score != null ? `coding ${Math.round(m.coding_score)}` : "",
  m?.score != null ? `${m.coding_score != null ? "intel" : "score"} ${Math.round(m.score)}` : "",
  !hasRating(m) && m?.engineering_score != null ? `eng ${Math.round(m.engineering_score)}` : "",
  m?.swamp_avg != null && m?.swamp_est ? `avg ~${m.swamp_avg} est.` : "",
  m?.swe ? sweText(m.swe) : ""].filter(Boolean).join(", ");
const levelOf = (m) => LEVELS.find(([, , is]) => is(m))[1] + (scoreBits(m) ? ` (${scoreBits(m)})` : "");
const priceOf = (m) => m.free ? "Free" : m.price_in != null && m.price_out != null ? `${dollars(m.price_in)} in, ${dollars(m.price_out)} out per million tokens` : "";
const blendPrice = (m) => m?.price_in != null && m?.price_out != null ? (3 * m.price_in + m.price_out) / 4 : null;
const valueOf = (m, mode = rateBy()) => {
  const p = blendPrice(m);
  if (p == null) return null;
  const r = ratingRatio(m, mode);
  if (r == null) return null;
  return p === 0 ? Infinity : (r * 100) / p;
};
const valueText = (m) => { const v = valueOf(m); return v == null ? "" : v === Infinity ? "Free" : `${Math.round(v)} pts/$`; };
const ocCmd = (verb, target) => {
  const exe = (local?.apps.opencode || "opencode").replace(/\//g, S.windows ? "\\" : "/");
  return S.windows && exe !== "opencode" ? `"${exe}" auth ${verb} ${target}` : `${exe} auth ${verb} ${target}`;
};
const LOCAL_OC_PROVIDERS = new Set(["launchpad", "lm-studio", "lmstudio", "ollama", "strata", "llamacpp", "llama-cpp", "vllm", "jan"]);
const isLocalOC = (id) => LOCAL_OC_PROVIDERS.has(String(id || "").toLowerCase());
const localOCLabel = (id) => ({
  "lm-studio": "LM Studio", lmstudio: "LM Studio", ollama: "Ollama", strata: "Strata",
  llamacpp: "llama.cpp", "llama-cpp": "llama.cpp", vllm: "vLLM", jan: "Jan", launchpad: "Local Model Launchpad",
}[String(id || "").toLowerCase()] || id);
const ZAI_FREE_FALLBACK = new Set(["glm-4.5-flash", "glm-4.6v-flash", "glm-4.7-flash"]);
const API_PROVIDERS = [
  { id: "zai", label: "Z.AI API key", account: "Z.AI", group: "Free tiers & popular", flSlug: "z-ai", scorePrefix: "z-ai/", keyUrl: "https://z.ai/manage-apikey/apikey-list", sample: "glm-4.7-flash" },
  { id: "google", label: "Google AI Studio (Gemini)", account: "Google AI Studio", group: "Free tiers & popular", flSlug: "google-ai-studio", scorePrefix: "google/", keyUrl: "https://aistudio.google.com/apikey", sample: "gemini-3.8-flash" },
  { id: "groq", label: "Groq", account: "Groq", group: "Free tiers & popular", flSlug: "groq-cloud", scorePrefix: "openai/", keyUrl: "https://console.groq.com/keys", sample: "openai/gpt-oss-120b" },
  { id: "nvidia", label: "NVIDIA NIM", account: "NVIDIA NIM", group: "Free tiers & popular", flSlug: "nvidia-nim", scorePrefix: "nvidia/", keyUrl: "https://build.nvidia.com/settings/api-keys", sample: "z-ai/glm-5.3-flash" },
  { id: "cohere", label: "Cohere", account: "Cohere", group: "Free tiers & popular", flSlug: "cohere", scorePrefix: "cohere/", keyUrl: "https://dashboard.cohere.com/api-keys", sample: "command-a-03-2025" },
  { id: "cloudflare-workers-ai", label: "Cloudflare Workers AI", account: "Cloudflare", group: "Free tiers & popular", flSlug: "cloudflare-workers-ai", scorePrefix: "", keyUrl: "https://dash.cloudflare.com/profile/api-tokens", sample: "@cf/meta/llama-3.3-70b-instruct-fp8-fast" },
  { id: "openrouter", label: "OpenRouter", account: "OpenRouter", group: "Free tiers & popular", flSlug: "openrouter", scorePrefix: "", keyUrl: "https://openrouter.ai/settings/keys", sample: "deepseek/deepseek-v4.1-flash-1214" },
  { id: "opencode", label: "OpenCode (Zen / free)", account: "OpenCode", group: "Free tiers & popular", flSlug: "", scorePrefix: "", keyUrl: "https://opencode.ai/", sample: "" },
  { id: "zai-coding-plan", label: "Z.AI Coding Plan (subscription)", account: "Z.AI Coding Plan", group: "Subscriptions & BYOK", flSlug: "", scorePrefix: "z-ai/", keyUrl: "https://z.ai/manage-apikey/apikey-list", sub: true, sample: "glm-5.3" },
  { id: "github-copilot", label: "GitHub Copilot (subscription)", account: "GitHub Copilot", group: "Subscriptions & BYOK", flSlug: "", scorePrefix: "", keyUrl: "https://github.com/settings/copilot", sub: true, sample: "" },
  { id: "mistral", label: "Mistral", account: "Mistral", group: "Subscriptions & BYOK", flSlug: "", scorePrefix: "mistralai/", keyUrl: "https://console.mistral.ai/api-keys", sample: "mistral-large-latest" },
  { id: "deepseek", label: "DeepSeek", account: "DeepSeek", group: "Subscriptions & BYOK", flSlug: "", scorePrefix: "deepseek/", keyUrl: "https://platform.deepseek.com/api_keys", sample: "deepseek-chat" },
  { id: "cerebras", label: "Cerebras", account: "Cerebras", group: "Subscriptions & BYOK", flSlug: "cerebras", scorePrefix: "", keyUrl: "https://cloud.cerebras.ai/", sample: "" },
  { id: "fireworks-ai", label: "Fireworks AI", account: "Fireworks AI", group: "Subscriptions & BYOK", flSlug: "fireworks-ai", scorePrefix: "", keyUrl: "https://app.fireworks.ai/settings/users/api-keys", sample: "" },
  { id: "togetherai", label: "Together AI", account: "Together AI", group: "Subscriptions & BYOK", flSlug: "", scorePrefix: "", keyUrl: "https://api.together.ai/settings/api-keys", sample: "" },
  { id: "moonshotai", label: "Moonshot / Kimi", account: "Moonshot", group: "Subscriptions & BYOK", flSlug: "", scorePrefix: "moonshotai/", keyUrl: "https://platform.moonshot.ai/console/api-keys", sample: "" },
  { id: "minimax", label: "MiniMax", account: "MiniMax", group: "Subscriptions & BYOK", flSlug: "", scorePrefix: "minimax/", keyUrl: "https://platform.minimax.io/user-center/basic-information/interface-key", sample: "" },
  { id: "xai", label: "xAI (Grok)", account: "xAI", group: "Subscriptions & BYOK", flSlug: "", scorePrefix: "x-ai/", keyUrl: "https://console.x.ai/", sample: "" },
  { id: "huggingface", label: "Hugging Face", account: "Hugging Face", group: "Subscriptions & BYOK", flSlug: "", scorePrefix: "", keyUrl: "https://huggingface.co/settings/tokens", sample: "" },
  { id: "siliconflow", label: "SiliconFlow", account: "SiliconFlow", group: "Subscriptions & BYOK", flSlug: "siliconflow", scorePrefix: "", keyUrl: "https://www.siliconflow.cn/pricing", sample: "" },
  { id: "anthropic", label: "Anthropic (API key)", account: "Anthropic", group: "Subscriptions & BYOK", flSlug: "", scorePrefix: "anthropic/", keyUrl: "https://console.anthropic.com/settings/keys", sample: "" },
  { id: "openai", label: "OpenAI (API key)", account: "OpenAI", group: "Subscriptions & BYOK", flSlug: "", scorePrefix: "openai/", keyUrl: "https://platform.openai.com/api-keys", sample: "" },
];
const watchOutBusy = new Set();
const watchOutText = (slug) => slug && ratings?.watch_out?.[slug]?.text || "";
const watchOutBadge = (slug) => { const t = watchOutText(slug); return t ? `<span class="warn-tag" title="${esc(`Watch out: ${t}`)}">⚠</span>` : ""; };
async function loadWatchOut(slug) {
  if (!slug || ratings?.watch_out?.[slug] || watchOutBusy.has(slug)) return;
  watchOutBusy.add(slug);
  const r = await send("watch_out", { slug });
  watchOutBusy.delete(slug);
  if (r && ratings) {
    ratings.watch_out = { ...(ratings.watch_out || {}), [slug]: { text: r.text || "", at: Date.now() / 1000 } };
    if (open?.kind === "api") drawDialog();
  }
}
const watchOutBox = (slug) => {
  if (!slug) return "";
  if (!ratings?.watch_out?.[slug]) loadWatchOut(slug);
  const t = watchOutText(slug);
  if (!t) return "";
  const key = `watch-${slug}`, isOpen = folded(key, false);
  return `<details class="watch-fold" data-fold="${esc(key)}"${isOpen ? " open" : ""}><summary><span>&#9888; Watch out</span><span class="watch-hint">${isOpen ? "Hide" : "Click to read caveat"}</span></summary><div class="watch-body">${esc(t)}</div></details>`;
};
const customSlugOf = (text) => String(text || "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 32).replace(/-$/, "");

const apiProv = (id) => API_PROVIDERS.find((p) => p.id === id) || (id && !String(id).startsWith("custom:") ? { id, label: id, account: id, flSlug: "", scorePrefix: "", sub: false, group: "" } : API_PROVIDERS[0]);
const apiByFlSlug = (slug) => API_PROVIDERS.find((p) => p.flSlug === slug);
const guessFamily = (text) => {
  const t = String(text || "").toLowerCase();
  const pairs = [["claude", "claude"], ["opus", "claude"], ["sonnet", "claude"], ["haiku", "claude"],
    ["gemini", "gemini"], ["gemma", "gemini"], ["google", "gemini"], ["antigravity", "gemini"],
    ["qwen", "qwen"], ["gpt", "gpt"], ["openai", "gpt"], ["codex", "gpt"],
    ["deepseek", "deepseek"], ["glm", "glm"], ["z-ai", "glm"], ["zai/", "glm"]];
  const hit = pairs.find(([k]) => t.includes(k));
  return hit ? hit[1] : "other";
};
const costLevel = (pin, pout) => { if (pin == null || pout == null) return "low"; const p = (3 * pin + pout) / 4; return !p ? "free" : p < 1 ? "low" : p < 4 ? "medium" : p < 10 ? "high" : "very_high"; };
const ratingFor = (short, pref = "") => {
  const s = ratings?.scores; if (!s) return null;
  const cands = (Array.isArray(short) ? short : [short]).filter(Boolean);
  const keys = Object.keys(s);
  for (const item of cands) {
    const raw = String(item).toLowerCase().split(":")[0];
    const tail = raw.split("/").pop();
    if (s[raw]) return s[raw];
    if (pref && s[pref + tail]) return s[pref + tail];
    const exact = keys.find((k) => k.endsWith(`/${tail}`));
    if (exact) return s[exact];
  }
  for (const item of cands) {
    const n = sweNorm(item);
    if (!n) continue;
    const hit = keys.find((k) => sweNorm(k.split("/").pop()) === n);
    if (hit) return s[hit];
  }
  const aaS = aaScoreFor(cands);
  return aaS != null ? { score: aaS, coding_score: null, engineering_score: null, aa_fill: true } : null;
};
const apiModelMeta = (short, target) => {
  const p = apiProv(target), isSub = !!p.sub;
  const slug = String(short || "").toLowerCase();
  const prov = ratings?.providers?.[target]?.[slug] || null;
  const flModels = p.flSlug ? (ratings?.free_llm?.[p.flSlug]?.models || []) : [];
  const flHit = flModels.find((x) => (x.id || "").toLowerCase() === slug || (x.key || "").toLowerCase() === slug.split("/").pop());
  const free = !isSub && (prov && !prov.subscription ? !!prov.free : !!flHit || (target === "zai" && ZAI_FREE_FALLBACK.has(slug)));
  const price_in = isSub ? null : free ? 0 : prov?.price_in ?? null;
  const price_out = isSub ? null : free ? 0 : prov?.price_out ?? null;
  const cost = isSub ? "low" : free ? "free" : costLevel(price_in, price_out);
  return { free, isSub, price_in, price_out, cost, context: prov?.context || flHit?.context || 0, vision: !!(prov?.vision || flHit?.vision) };
};
const flCatLabel = (c) => ({ permanent: "Permanent free", renewable: "Daily/monthly free", trial_credit: "Trial credit", local: "Local" }[c] || "");
const flCardLabel = (s) => ({ no: "No card", registration: "Sign-up", phone_verification: "Phone check", credit_card: "Card needed" }[s] || "");
const flLimits = (fl) => {
  const seen = [], parts = [fl?.rate_limit, fl?.daily_limit].map((x) => String(x || "").trim()).filter((x) => x && !/^see provider$/i.test(x));
  for (const p of parts) {
    const cleaned = seen.length && /^varies by model\b/i.test(p) && seen.some((s) => /^varies by model\b/i.test(s))
      ? p.replace(/^varies by model\s*(?:\([^)]*\))?\.?\s*/i, "").trim()
      : p;
    const norm = cleaned.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
    if (!norm || seen.some((s) => { const sn = s.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim(); return sn === norm || sn.includes(norm); })) continue;
    seen.push(cleaned);
  }
  return seen.join(" · ");
};
const isOffer = (a) => (a?.model || "").startsWith("openrouter/");
const offerOf = (model) => (offers || []).find((m) => `openrouter/${m.id}` === model);
const withOffer = (d) => offerOf(d.model) ? { ...d, context: offerOf(d.model).context } : d;
const EFFORTS = { none: "Not at all", minimal: "Minimal", low: "Low", medium: "Medium", high: "High", xhigh: "Very high", max: "The most it can" };
const inOwnApp = (a) => ["claude", "gemini", "gpt"].includes(drafts["d-family"] ?? a.family) && !a.runs_on && !(drafts["d-model"] ?? a.model ?? "").includes("/");
/* ---- a model's score at one thinking level ---- */
const THINKING = ["none", "minimal", "low", "medium", "high", "xhigh", "max"];
const APP_MODEL = /claude|gemini|opus|sonnet|haiku|fable|neon|helium|hydrogen|carbon|argon|\b(astra|sol|terra|luna)\b/;
/* The name under which a model is scored. "Opus" and "gemini-neon-latest" mean the newest one of that kind. */
function scoredName(model) {
  const raw = String(model || "").toLowerCase().replace(/^(openrouter|local)\//, "").replace(/^~/, "").split(":")[0].replace(/\(.*/, "").trim();
  if (!raw || ratingFor([raw]) || aaEffortsFor([raw]).length) return raw;
  const parts = (s) => s.split("/").pop().split(/[^a-z0-9.]+/).filter((w) => w && w !== "latest"), want = parts(raw);
  if (!/latest$/.test(raw) && !APP_MODEL.test(raw) || !want.some((w) => /^[a-z]{3,}$/.test(w) && !/^(claude|gemini|gpt)$/.test(w) || /latest$/.test(raw))) return raw;
  const version = (s) => parts(s).map((w) => /^v?\d+(\.\d+)*$/.test(w) ? w.replace("v", "").split(".").map(Number) : []).flat();
  const newer = (a, b) => { const x = version(a), y = version(b), i = [...Array(Math.max(x.length, y.length)).keys()].find((n) => x[n] !== y[n]); return i == null ? 0 : (x[i] ?? -1) - (y[i] ?? -1); };
  const plain = (s) => s.toLowerCase().replace(/\s*\(.*/, "");
  return [...Object.keys(ratings?.scores || {}), ...(ratings?.aa_models || []).map((x) => plain(x.name))]
    .filter((s) => { const has = parts(s); return want.every((w) => has.includes(w)) && has.every((w) => want.includes(w) || /^(claude|gemini|gpt|v?\d+(\.\d+)*)$/.test(w)); })
    .sort((a, b) => newer(b, a))[0] || raw;
}
/* Its Swampnet average, and that of each level. There are only public scores for each level on the intelligence index, so a level's
   average is the model's own, lowered as much as that score is below its best one. Hence "about". Levels are never mixed with other lists. */
function levelScores(model) {
  const name = scoredName(model), rt = name && ratingFor([name]);
  if (!rt) return { name, best: null, levels: {} };
  const { avg, est } = swampInfo(rt), rows = aaEffortsFor([name]).filter((x) => x.score != null && THINKING.includes(x.effort));
  const top = Math.max(...rows.map((x) => x.score));
  return { name, best: avg, about: est, levels: avg == null ? {} : Object.fromEntries(rows.map((x) => [x.effort, { avg: Math.round(avg * x.score / top), about: est || x.score !== top }])) };
}
/* The level whose score counts for `effort`: itself, or the nearest one below it that has a score. */
const levelUsed = (levels, effort) => THINKING.slice(0, THINKING.indexOf(effort) + 1).reverse().find((x) => levels[x]);
function suggestedStrength(model, effort, ownApp = false) {
  if (!model || !ratings) return null;
  const { levels } = levelScores(model), use = levelUsed(levels, effort);
  if (use) return 1 + [20, 35, 55, 72, 88].filter((step) => levels[use].avg >= step).length;
  const usual = ownApp && effort && ratings.app_strengths?.find(([words]) => new RegExp(words, "i").test(model));
  return usual ? usual[1][["none", "minimal", "low"].includes(effort) ? 0 : effort === "medium" ? 1 : 2] : null;
}
const levelName = (e) => (EFFORTS[e] || e).toLowerCase();
const thinkingAt = (e) => ({ none: "no thinking", max: "the most thinking" }[e] || `${levelName(e)} thinking`);
/* One line about the score at this level. `now`: the strength that is chosen; `act`: attributes for the button that takes the suggested one. */
function levelNote(model, effort, now, act, ownApp = false) {
  if (!model || !S.openrouter) return "";
  if (!ratings) return '<p class="small muted level-note">Looking up its score...</p>';
  const { name, best, about, levels } = levelScores(model), use = levelUsed(levels, effort), any = Object.keys(levels).length, swe = sweFor([name]);
  const of = (x) => `<strong>${x.about ? "about " : ""}${x.avg}</strong> of 100`, whole = { avg: best, about };
  const maker = swe ? `${sweText(swe).replace(" · self-reported", "")}${swe.self_reported ? ` by its maker's own test${swe.source ? ` (<a href="${esc(swe.source)}" target="_blank" rel="noopener">source</a>)` : ""}` : ""}` : "";
  const text = best == null ? (maker ? `No Swampnet avg for this model. ${maker}.` : "No score found for this model.")
    : use === effort && use ? `Swampnet avg ${of(levels[use])} with ${thinkingAt(use)}.`
    : use ? `No score with ${thinkingAt(effort)}. With ${thinkingAt(use)}: Swampnet avg ${of(levels[use])}.`
    : `Swampnet avg ${of(whole)}${any ? ` at its best level${effort ? `, no score with ${thinkingAt(effort)}` : ""}` : ", with no score for each thinking level"}.${any || ratings.aa_on ? "" : " A free Artificial Analysis key adds those, under Settings, Model scores."}`;
  const want = suggestedStrength(model, effort, ownApp);
  const same = sweNorm(name) === sweNorm(String(model).replace(/\(.*/, "")) || !any && best == null;
  return `<p class="small muted level-note">${same ? "" : `${esc(name.split("/").pop())}: `}${text}${want && want !== +now ? ` Suggested strength: ${want}. <button type="button" class="link" data-act="use-strength" ${act}>Use ${want}</button>` : ""}</p>`;
}
/* The page for changing an agent: its strength goes along with the level or model if it was the suggested one. One that the owner chose stays. */
const formSuggests = (a) => suggestedStrength(drafts["d-model"] ?? a.model, runsAt(a), inOwnApp(a));
const runsAt = (a) => (drafts["d-effort"] ?? a.effort) || offerOf(drafts["d-model"] ?? a.model)?.effort || "";
function followStrength() {
  const a = open.kind === "mate" ? mate(open.id) : byId(open.id), want = a && formSuggests(a);
  const follows = drafts["d-strength-auto"] ?? (a && +a.strength === suggestedStrength(a.model, a.effort || offerOf(a.model)?.effort || "", inOwnApp(a)));
  if (want && follows) { drafts["d-strength"] = String(want); drafts["d-strength-auto"] = true; }
}
const SCORES_BY = '<p class="small muted">Scores: <a href="https://artificialanalysis.ai/" target="_blank" rel="noopener">Artificial Analysis</a>, compared with the best model. Levels are estimated from its intelligence index.</p>';
const formNote = (a) => levelNote(drafts["d-model"] ?? a.model, runsAt(a), drafts["d-strength"] ?? a.strength, `data-id="${formSuggests(a)}"`, inOwnApp(a)).replace("</p>", ` Scores: <a href="https://artificialanalysis.ai/" target="_blank" rel="noopener">Artificial Analysis</a>.</p>`);
const effortField = (a) => {
  if (inOwnApp(a)) return field("How hard it thinks", `<select name="effort" ${draftAttr("d-effort")}>${options([["", "As the app does by itself"], ...["low", "medium", "high", "xhigh", "max"].map((e) => [e, EFFORTS[e]])], drafts["d-effort"] ?? a.effort ?? "")}</select>`, "Counts when Swampnet starts it. If the model doesn't have this level, it gets the next lower one. More thinking uses more of your limit.");
  const m = offerOf(drafts["d-model"] ?? a.model), now = drafts["d-effort"] ?? a.effort ?? "", can = [...new Set([...(m?.efforts || []), ...(now ? [now] : [])])];
  return can.length ? field("How hard it thinks", `<select name="effort" ${draftAttr("d-effort")}>${options([["", `As the model does by itself${m?.effort ? ` (${(EFFORTS[m.effort] || m.effort).toLowerCase()})` : ""}`], ...can.map((e) => [e, EFFORTS[e] || e])], now)}</select>`, "More thinking gives better answers on hard tasks. It is slower, and costs more with paid models.") : "";
};
const modelSelect = (f) => {
  const by = (a, b) => (b.score ?? 0) - (a.score ?? 0) || a.name.localeCompare(b.name), row = (m) => [`openrouter/${m.id}`, `${m.name}${m.free ? ", free" : `, ${dollars(m.price_in)} in, ${dollars(m.price_out)} out`}`];
  return `<select name="model" ${draftAttr("d-model")}>${offerOf(f.model) ? "" : options([[f.model, `${modelName(f)}, not on the list any more`]], f.model)}${LEVELS.map(([, l, is]) => `<optgroup label="${l}">${options(offers.filter(is).sort(by).map(row), f.model)}</optgroup>`).join("")}</select>`;
};

const modelLabel = (name) => esc(name).replace(/\(TEE\)/g, '<abbr class="hint" title="Trusted Execution Environment: same model inside a hardware-encrypted enclave for extra privacy. Usually much more expensive.">(TEE)</abbr>');
const offerSuggests = (m) => suggestedStrength(m.id, drafts[`d-ore-${m.id}`] || m.effort);
/* How hard an OpenRouter model should think, where its score differs by level. */
function offerLevel(m) {
  if (!(m.efforts?.length > 1) || !Object.keys(levelScores(m.id).levels).length) return "";
  const at = drafts[`d-ore-${m.id}`] || m.effort, want = offerSuggests(m);
  return `<div class="offer-level"><select ${draftAttr(`d-ore-${esc(m.id)}`)} aria-label="How hard ${esc(m.name)} thinks">${options([["", `Thinking: as usual${m.effort ? ` (${levelName(m.effort)})` : ""}`], ...THINKING.filter((e) => m.efforts.includes(e)).map((e) => [e, `Thinking: ${levelName(e)}`])], drafts[`d-ore-${m.id}`] || "")}</select>${levelNote(m.id, at, want, "").replace("</p>", want ? ` Strength ${want} of 6.</p>` : "</p>")}</div>`;
}
function pickModel(o) {
  const find = (drafts["d-find"] || "").toLowerCase().split(/\s+/).filter(Boolean), only = drafts["d-onlyfree"], level = LEVELS.find(([k]) => k === drafts["d-level"]);
  const sort = drafts["d-sort"] ?? localStorage.orSort ?? "both";
  const price = (m) => (3 * m.price_in + m.price_out) / 4;
  const list = (offers || []).map((m) => {
    const base = m.score != null ? m : (() => { const aaS = aaScoreFor(m.id); return aaS != null ? { ...m, score: aaS, aa_fill: true } : m; })();
    return withMode({ ...base, swe: sweFor(m.id) });
  }).filter((m) => (!only || m.free) && find.every((w) => `${m.id} ${m.name}`.toLowerCase().includes(w)) && (!level || level[2](m)));
  if (sort === "both") list.sort((a, b) => (b.swamp_avg ?? -1) - (a.swamp_avg ?? -1) || (b.swe?.resolved ?? -1) - (a.swe?.resolved ?? -1) || price(a) - price(b));
  else if (sort === "coding") list.sort((a, b) => (b.coding_score ?? -1) - (a.coding_score ?? -1) || (b.swamp_avg ?? -1) - (a.swamp_avg ?? -1) || (b.swe?.resolved ?? -1) - (a.swe?.resolved ?? -1) || price(a) - price(b));
  else if (sort === "score") list.sort((a, b) => (b.score ?? -1) - (a.score ?? -1) || (b.swamp_avg ?? -1) - (a.swamp_avg ?? -1) || (b.swe?.resolved ?? -1) - (a.swe?.resolved ?? -1) || price(a) - price(b));
  else if (sort === "swe") list.sort((a, b) => (b.swe?.resolved ?? -1) - (a.swe?.resolved ?? -1) || (b.swamp_avg ?? -1) - (a.swamp_avg ?? -1));
  else if (sort === "value") list.sort((a, b) => (valueOf(b) ?? -1) - (valueOf(a) ?? -1) || (b.swamp_avg ?? -1) - (a.swamp_avg ?? -1));
  else if (sort === "cost") list.sort((a, b) => price(a) - price(b) || (b.swamp_avg ?? -1) - (a.swamp_avg ?? -1));
  else if (sort === "cost-desc") list.sort((a, b) => price(b) - price(a) || (b.swamp_avg ?? -1) - (a.swamp_avg ?? -1));
  else if (sort === "context") list.sort((a, b) => b.context - a.context || (b.swamp_avg ?? -1) - (a.swamp_avg ?? -1));
  return `<div class="stack"><h2>Models from OpenRouter</h2>
    <p class="small muted">${o.free_left != null ? `${o.free_left} of ${o.free_limit} free requests left today. One task can take dozens. ` : ""}${o.new ? "OpenRouter says you haven't bought credit yet, so paid models won't answer. " : ""}Some companies behind free models may train on what you send. You choose that in OpenRouter's privacy settings.</p>
    <div class="row" style="flex-wrap:wrap"><input type="search" ${draftAttr("d-find")} placeholder="deepseek flash" aria-label="Find a model" autofocus style="flex:1;min-width:140px"><select ${draftAttr("d-level")} aria-label="Good for" style="width:auto;flex:none">${options([["", "Any level"], ...LEVELS.map(([k, l]) => [k, k === "unrated" ? l : `For ${k.replace("_", " ")} tasks`])], "")}</select><select ${draftAttr("d-sort")} aria-label="Sort by" style="width:auto;flex:none">${options([["", "Sort: Free, newest"], ["value", "Sort: Best value"], ["both", "Sort: Swampnet avg"], ["coding", "Sort: Coding score"], ["score", "Sort: Intel score"], ["swe", "Sort: SWE-bench"], ["cost", "Sort: Cheapest"], ["cost-desc", "Sort: Costliest"], ["context", "Sort: Context"]], sort)}</select><select ${draftAttr("d-rateby")} aria-label="Rate by" style="width:auto;flex:none">${options([["both", "Rate: Both"], ["coding", "Rate: Coding"], ["intel", "Rate: Intel"]], rateBy())}</select><label class="check" style="white-space:nowrap"><input type="checkbox" ${draftAttr("d-onlyfree")}> Only free</label></div>
    <p class="small muted">Scores are Artificial Analysis's v5 coding agent and intelligence indices, compared with the best model. Real benchmark sorts stay exact; Swampnet avg fills a missing intel or coding score from engineering_index and marks it est. Not rated doesn't mean weak: those start as medium, or easy if small. Swampnet also counts how well each one's own tasks go.</p>
    <div class="offers">${offers ? list.slice(0, 60).map((m) => { const again = S.team.some((a) => a.model === `openrouter/${m.id}`); return `<div class="offer"><div><strong>${modelLabel(m.name)}</strong>${m.free ? `<span class="free-tag">Free</span>` : valueText(m) ? `<span class="meta-tag">${valueText(m)}</span>` : ""}<div class="small muted"><strong>${levelOf(m)}</strong>. ${priceOf(m)}, remembers ${room(m.context)} tokens</div>${aaEffortLine(m.id)}${offerLevel(m)}</div>
      <button type="button" class="${again ? "btn-added" : "btn-add"}" data-act="openrouter-add" data-id="${esc(m.id)}" data-effort="${esc(drafts[`d-ore-${m.id}`] || "")}" data-strength="${offerSuggests(m) || ""}" aria-label="Add ${esc(m.name)}">${again ? "Add another" : "Add"}</button></div>`; }).join("") || "<p>Nothing matches.</p>" : "<p>Loading the list...</p>"}${list.length > 60 ? `<p class="small muted">${list.length - 60} more. Type a name to narrow it down.</p>` : ""}</div>
    <div class="row dialog-foot">${S.openrouter ? '<button type="button" data-act="add-back">Back</button>' : ""}<button type="button" class="plain danger" data-act="openrouter-forget">Remove the key</button><button type="button" class="primary" data-act="next" style="margin-left:auto">Done</button></div></div>`;
}

function openRouterUsage(o) {
  if (!o?.on) return "";
  return `<div class="stack"><h2>OpenRouter</h2><p>${o.problem ? esc(o.problem) : `${o.free_left != null ? `${o.free_left} of ${o.free_limit} free requests left today. ` : ""}${dollars(o.today)} spent today.${o.cap != null ? ` The key has ${dollars(o.cap_left)} left of its ${dollars(o.cap)} limit.` : " The key has no spending limit of its own. You can set one on openrouter.ai."}`}</p>
    ${field("Most to spend in a day, in dollars", `<input type="number" min="0" step="0.01" id="or-daily" style="width:110px" value="${o.daily ?? ""}" placeholder="No limit">`, "Swampnet checks about once a minute while these agents work, and ends their run when it is reached, even in the middle of a task. A limit on the key itself is the only one that can't be passed.")}</div>`;
}

const folderField = (id, name, label, value, example) => `<div class="field"><label for="${id}">${label}</label><div class="row" style="flex-wrap:nowrap"><input name="${name}" ${draftAttr(id)} value="${esc(value || "")}" required placeholder="${example}">${S.remote ? `<button type="button" data-act="browse" data-id="${id}">Browse</button>` : ""}</div></div>`;

/* What every agent gets with each job: from the project's own documents, and from its lead or owner. */
const rulesField = (p, id = "d-rules") => `${p.guides.map((g) => `<details><summary>Rules from ${esc(g.name)}</summary><pre tabindex="0"><span>${esc(g.rules)}</span></pre></details>`).join("")}
  ${field("Rules for every agent", `<textarea name="rules" ${draftAttr(id)} rows="4" maxlength="4000" placeholder="One on each line">${esc(p.rules)}</textarea>`, `Every agent gets these word for word with each task and review.${p.guides.length ? " To change the ones from a file, edit that file." : ""}`)}`;

const APP_PRESETS = {
  claude: { label: "Claude Code", base: "claude", family: "claude", strength: 5, cost: "high", account: "Claude", wake: "follow", modelHint: "Opus 5.5" },
  gemini: { label: "Antigravity", base: "antigravity", family: "gemini", strength: 4, cost: "medium", account: "Google", wake: "follow", modelHint: "Gemini Neon" },
  gpt: { label: "Codex", base: "codex", family: "gpt", strength: 4, cost: "medium", account: "OpenAI", wake: "follow", modelHint: "GPT-6.2-Sol" },
  other: { label: "Other (paste only)", base: "agent", family: "other", strength: 3, cost: "medium", account: "", wake: "self", modelHint: "Model name" },
};
const nextFreeName = (base, taken = []) => {
  const used = new Set([...S.team.map((m) => m.name.toLowerCase()), ...taken]);
  if (!used.has(base)) return base;
  for (let i = 2; i < 100; i++) if (!used.has(`${base}-${i}`)) return `${base}-${i}`;
  return base;
};
const applyAppPreset = (k) => {
  addApp = APP_PRESETS[k] ? k : "claude";
  const p = APP_PRESETS[addApp];
  drafts["d-name"] = nextFreeName(p.base);
  drafts["d-family"] = p.family;
  drafts["d-strength"] = String(p.strength);
  drafts["d-cost"] = p.cost;
  drafts["d-account"] = p.account;
  drafts["d-wake"] = p.wake;
  drafts["d-model"] = "";
  resetCan();
  for (const k of Object.keys(drafts)) if (k.startsWith("d-am")) delete drafts[k];
  if (addApp !== "other") loadAppModels(addApp);
};
/* The models of Claude Code, Antigravity or Codex. Each one that is ticked becomes an agent of its own. */
async function loadAppModels(k) {
  if (!S.openrouter) { appModels[k] = { models: [], problem: "Open Swampnet on its own computer to see the models here. You can also type a name." }; return; }
  const r = await send("app_models", { app: { gemini: "antigravity", gpt: "codex" }[k] || k });
  appModels[k] = r || { models: [], problem: "The models couldn't be read." };
  if (r?.signed_in && addApp === k && drafts["d-account"] === APP_PRESETS[k].account) drafts["d-account"] = r.signed_in;
  if (open?.kind === "add-agent") drawDialog();
}
const appRows = (k) => [...(appModels[k]?.models || []), { model: "", name: APP_PRESETS[k].base, usual: true, strength: APP_PRESETS[k].strength, cost: APP_PRESETS[k].cost, levels: [], effort: "", about: `Whatever ${APP_PRESETS[k].label} is set to` }]
  .map((m) => ({ ...m, key: m.model.replace(/[^\w.]+/g, "-") || "usual" }));
const picked = (m) => {
  const effort = drafts[`d-ame-${m.key}`] ?? m.effort;
  return { ...m, effort, strength: drafts[`d-ams-${m.key}`] ?? suggestedStrength(m.model, effort, true) ?? m.strength, cost: drafts[`d-amc-${m.key}`] ?? m.cost };
};
/* A model that was typed, because it isn't in the list. */
const typedRow = (k) => (drafts["d-model"] || "").trim() ? { model: drafts["d-model"].trim(), key: "typed", typed: true, name: drafts["d-model"].toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^(gemini|claude|gpt)-(?=.)|^-|-$/g, "") || APP_PRESETS[k].base, strength: APP_PRESETS[k].strength, cost: APP_PRESETS[k].cost, levels: ["low", "medium", "high", "xhigh", ...(k === "gemini" ? [] : ["max"])], effort: "" } : null;
const tickedRows = (k) => [...appRows(k).filter((m) => drafts[`d-am-${m.key}`]), typedRow(k)].filter(Boolean).map(picked);
const rowChoices = (k, m, now = picked(m)) => `<div class="three">${field("Strength", `<select ${draftAttr(`d-ams-${m.key}`)}>${options(STRENGTHS, now.strength)}</select>`)}${field("Cost to run", `<select ${draftAttr(`d-amc-${m.key}`)}>${options(Object.entries(COST_NAMES).filter(([c]) => c !== "free"), now.cost)}</select>`)}
      ${m.levels.length ? field("How hard it thinks", `<select ${draftAttr(`d-ame-${m.key}`)}>${options([...(k !== "gemini" || m.typed ? [["", "As it does by itself"]] : []), ...m.levels.map((e) => [e, EFFORTS[e] || e])], now.effort)}</select>`) : ""}</div>
      ${levelNote(m.model, now.effort, now.strength, `data-drop="d-ams-${m.key}"`, true)}`;
function appModelRow(k, m) {
  const on = !!drafts[`d-am-${m.key}`], now = picked(m), fam = APP_PRESETS[k].family, known = appModels[k]?.accounts || [];
  const have = S.team.some((t) => t.family === fam && !t.runs_on && t.model.toLowerCase() === m.model.toLowerCase());
  const level = (v) => (STRENGTHS.find(([n]) => n === +v)?.[1] || "").replace(/^\d, /, "").replace(/ \(.*/, "").replace(/^(basic|extreme)$/, "$1 tasks");
  const where = known.length > 1 && m.accounts ? (m.accounts.length === known.length ? "On all your accounts" : `Only on ${m.accounts.join(" and ")}`) : "";
  return `<div class="app-model${on ? " on" : ""}"><label class="check"><input type="checkbox" ${draftAttr(`d-am-${m.key}`)}> <span><strong>${m.usual ? "Its usual model" : esc(m.model)}</strong>${have ? '<span class="meta-tag">On your team</span>' : ""}${where ? `<span class="meta-tag">${esc(where)}</span>` : ""}
      <span class="small muted app-model-about">${[m.about ? esc(m.about) + (/[.?]$/.test(m.about) ? "" : ".") : "", on ? "" : `Suggested for ${level(now.strength)}, ${costLabel(m.cost)} cost${m.effort ? `, ${EFFORTS[m.effort].toLowerCase()} thinking` : ""}.`, m.small ? "Uses a small limit of its own, so it gets easy tasks unless you allow more on the Usage page." : ""].filter(Boolean).join(" ")}</span></span></label>
    ${on ? rowChoices(k, m, now) : ""}</div>`;
}

/* Save points. The list is asked for when it has changed while the dialog is open. */
let points = null, pointLook = null, pointBusy = "";
const pointDay = (t) => { const d = new Date(t * 1000); return d.toDateString() === new Date(S.now * 1000).toDateString() ? "Today" : d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short", ...(S.now - t > 2e7 ? { year: "numeric" } : {}) }); };
const GIT_PAGE = '<a href="https://git-scm.com/downloads" target="_blank" rel="noopener">Install Git</a>';
async function loadPoints() {
  const want = `${current}:${S.project.points.rev}`;
  if (pointBusy === want) return;
  pointBusy = want;
  const r = await send("points", { project: current });
  points = { of: current, key: want, ...(r || { points: [], left: { files: [], folders: [] } }) };
  pointBusy = "";
  if (open?.kind === "points") drawDialog();
}
function pointGoing(g) {
  if (!g.over) return `<p role="status">${esc(g.text)}</p><p class="small muted">You can close this. It goes on.</p>${closeRow("")}`;
  return `<p role="status"${g.ok ? "" : ' class="late"'}>${esc(g.text)}</p>
    ${g.ok ? "<p>The project is paused. Look at it first if you like, then press Resume.</p>" : g.failed ? '<p class="muted">The project is still paused. If some files were changed already, go back to the newest save point to have them as they were.</p>' : '<p class="muted">The project is still paused. Close its app, or go back anyway if you know that it has stopped.</p>'}
    <div class="row">${g.ok ? '<button class="primary" data-act="point-resume">Resume the project</button>' : g.busy ? `<button class="danger" data-act="point-go" data-id="${g.point}" data-force="1">Go back anyway</button>` : ""}<button data-act="point-seen">Show the save points</button></div>`;
}
function pointChanges(c) {
  const WORDS = { back: "changes back", new: "comes back", gone: "goes away" }, nums = (xs) => `${xs.length > 1 ? "Tasks" : "Task"} ${names(xs.map(String))}`, one = (xs) => xs.length === 1;
  const says = [c.undone.length && `<li>${nums(c.undone)} ${one(c.undone) ? "was finished later and counts" : "were finished later and count"} as undone.</li>`, c.done.length && `<li>${nums(c.done)} ${one(c.done) ? "counts" : "count"} as finished again.</li>`,
    c.again.length && `<li>${nums(c.again)} ${one(c.again) ? "is" : "are"} in progress and ${one(c.again) ? "starts" : "start"} again.</li>`,
    ...c.commits.map((x) => `<li><strong>${x === "." ? "The project's Git repository" : `The Git repository in <code>${esc(x)}</code>`} has moved to another commit since.</strong> Its commits, branches and staged changes stay as they are, so Git will show the older files as changes you haven't committed.</li>`),
    c.kept.length && `<li>These can't be saved as they are now, so they are left alone: ${c.kept.map((x) => `<code>${esc(x)}</code>`).join(", ")}</li>`].filter(Boolean);
  return `<div><h2>${esc(c.title)}</h2><p class="muted">${pointDay(c.at)} ${clock(c.at)}</p></div>
    ${!c.n ? "<p>Nothing has changed since then, so there is nothing to go back to.</p>" : `<p><strong>${plural(c.n, "file")} will change.</strong> Agents stop first. How things are now is saved too, so you can come back.</p>
    ${says.length ? `<ul>${says.join("")}</ul>` : ""}
    <details${c.n <= 12 ? " open" : ""}><summary>Files</summary><ul class="small point-files">${c.files.map(([x, k]) => `<li><code>${esc(x)}</code> <span class="muted">${WORDS[k]}</span></li>`).join("")}</ul>${c.n > c.files.length ? `<p class="small muted">And ${c.n - c.files.length} more.</p>` : ""}</details>`}
    <div class="row dialog-foot">${c.n ? `<button class="primary" data-act="point-go" data-id="${c.id}">Go back to this</button>` : ""}<button class="plain" data-act="points">Back to the list</button></div>`;
}

const DIALOGS = {
  points: () => {
    const p = S.project;
    if (!p) return "";
    const s = p.points, mine = points?.of === p.id ? points : null;
    if (s.going) return `<div class="stack"><h2>Going back</h2>${pointGoing(s.going)}</div>`;
    if (pointLook?.of === p.id) return `<div class="stack">${pointLook.n === undefined ? `<h2>Looking at what would change...</h2>${closeRow("")}` : pointChanges(pointLook)}</div>`;
    if (mine?.key !== `${p.id}:${s.rev}`) loadPoints();
    let day = "";
    const rows = (mine?.points || []).map((x) => {
      const d = pointDay(x.at), head = d === day ? "" : `<h3>${d}</h3>`;
      day = d;
      return `${head}<div class="point"><span class="muted">${clock(x.at)}</span><span>${esc(x.title)}</span><button data-act="point-look" data-id="${x.id}">Go back...</button>${x.by_you && x.store === "own" ? `<button class="plain" data-act="point-drop" data-id="${x.id}" aria-label="Remove ${esc(x.title)}">Remove</button>` : ""}</div>`;
    }).join("");
    const left = mine?.left, out = left ? [...left.files.map(([x, why]) => `<code>${esc(x)}</code> (${esc(why)})`), ...left.folders.map((x) => `<code>${esc(x)}/</code>`)] : [];
    const more = left ? (left.more || 0) + (left.more_folders || 0) : 0;
    return `<div class="stack"><div><h2>Save points</h2><p class="muted">The whole project as it was, ${s.mode === "off" ? "from before you turned them off" : "before and after each task"}. Go back to any of them.</p></div>
      <form data-form="point" class="row point-new"><input name="name" ${draftAttr("d-point")} maxlength="80" aria-label="Name" placeholder="Optional name, such as Before the redesign"><button class="primary"${s.saving ? " disabled" : ""}>${s.saving ? "Saving..." : "Save now"}</button></form>
      ${s.trouble ? `<p class="late" role="alert">The last one wasn't made. ${esc(s.trouble)}</p>` : ""}
      <div class="points">${rows || `<p class="muted">${mine ? "None yet. The first is made before the next task." : "Loading..."}</p>`}</div>
      ${out.length ? `<details><summary>What isn't saved</summary><p class="small">${out.join(", ")}${more ? ` and ${more} more` : ""}. Going back leaves these as they are.</p></details>` : ""}
      <p class="small muted">${s.mode === "git" ? (s.git ? "Kept in a hidden Git history of Swampnet's own. Your own repository isn't used." : `Git isn't found on this computer, so Swampnet keeps them itself for now. ${GIT_PAGE}`) : `The automatic ones are kept for 30 days, and yours until you remove them.${s.mode === "on" && s.git ? ' You have Git, which can keep all of them in a hidden history, apart from your own repository. <button type="button" class="link" data-act="point-git">Use Git</button>' : ""}`}</p>
      <div class="row dialog-foot"><button class="plain" data-act="close">Close</button></div></div>`;
  },
  pause: () => {
    const p = S.project, busy = S.agents.filter((a) => a.job && a.hold !== "now"), doing = (word) => busy.map((a) => [`${word}-${a.id}`, `${word === "then" ? "When " : ""}${a.name} finishes ${a.job}`]);
    const there = (v) => !v || !v.includes("-") || busy.some((a) => v.endsWith(`-${a.id}`));      // it may finish while this is open
    for (const k of ["d-when", "d-until"]) if (!there(drafts[k])) delete drafts[k];
    const when = drafts["d-when"] || "now", then = when.startsWith("then"), till = then ? "" : drafts["d-until"] || "", other = +(then ? when : till).split("-")[1];
    const box = (a) => a.id !== other ? `${draftAttr(`d-who-${a.id}`)} checked` : then ? draftAttr(`d-also-${a.id}`) : "disabled";
    return `<form data-form="pause" class="stack"><h2>Pause</h2>
    <fieldset class="field" style="border:0;padding:0;margin:0"><span>Who</span><div class="stack" style="gap:6px">${S.agents.map((a) => `<label class="check"><input type="checkbox" name="who-${a.id}" ${box(a)}> ${esc(a.name)}${a.hold === "now" ? ' <span class="small muted">paused</span>' : a.job ? ` <span class="small muted">${esc(a.job)}</span>` : ""}</label>`).join("")}</div></fieldset>
    ${field("When", `<select name="when" ${draftAttr("d-when")}>${options([["now", "Now"], ["task", "After the work each is on"], ...doing("then")], when)}</select>`)}
    ${then ? "" : field("Until", `<select name="until" ${draftAttr("d-until")}>${options([["", "I press Resume"], ...doing("until")], till)}</select>`)}
    <p class="small muted">They keep their tasks. Agents in Claude Code, Codex, OpenCode or a recent Antigravity go on in the same conversation. Others start again from their saved notes.</p>
    ${S.agents.some((a) => a.wake === "self" && a.joined_at) ? `<p class="small muted">Swampnet can't stop an app that you pasted the start message into (${esc(names(S.agents.filter((a) => a.wake === "self" && a.joined_at).map((a) => a.name)))}). That agent stops at its next step. To stop it at once, press stop in its app too.</p>` : ""}
    ${when === "now" && p.handover && busy.length ? `<label class="check"><input type="checkbox" name="note" ${draftAttr("d-note-first")}> Have them save a note for the handover first</label><p class="small muted">Only those in the middle of something are asked. They get up to 3 minutes.</p>` : ""}
    ${closeRow('<button class="primary" autofocus>Pause</button>')}</form>`;
  },
  "new-project": () => `<form data-form="new-project" class="stack"><h2>New project</h2>
    ${field("Name", `<input name="name" ${draftAttr("d-name")} required autofocus>`)}
    ${field("Where it goes", `<select name="place" ${draftAttr("d-place")}>${options([["new", "A new folder in my main projects folder"], ["pick", "A folder I choose"]], "new")}</select>`)}
    ${(drafts["d-place"] || "new") === "new" ? folderField("d-home", "home", "Main projects folder", S.home, "C:\\Projects") + `<p class="small muted">The project gets a new folder in there with its own name. Agents can stay open in the main folder: Swampnet tells each one where its project is.</p>`
      : folderField("d-folder", "folder", "Project folder", "", "C:\\Projects\\my-app")}
    <fieldset class="field" style="border:0;padding:0;margin:0"><span>Who works on it</span><div class="stack" style="gap:6px">${pickChoices()}</div>
      <span class="small muted" style="font-weight:400"><button type="button" class="link" data-act="change-team">Change your team</button></span></fieldset>
    ${field("Test command", `<input name="test_cmd" ${draftAttr("d-test")} placeholder="npm test">`, "Optional. Runs in the project folder after each task.")}
    <label class="check"><input type="checkbox" name="ask_me" ${draftAttr("d-ask")} checked> Ask me before they start coding</label>
    <label class="check"><input type="checkbox" name="ask_usage" ${draftAttr("d-askusage")}> Ask each agent how much usage it has left when it joins</label>
    ${closeRow('<button class="primary">Create project</button>')}</form>`,

  "project-settings": () => {
    const p = S.project;
    if (!p) return "";
    return `<form data-form="project-settings" class="stack"><div><h2>${esc(p.name)}</h2><p class="muted text">${esc(p.folder)}</p></div>
      ${fold("s-basics", "Name and lead", field("Name", `<input name="name" ${draftAttr("d-name")} value="${esc(p.name)}">`) +
        field("Lead", `<select name="lead_id" ${draftAttr("d-lead")}>${options([["", `Let Swampnet choose${p.suggested_lead ? ` (suggests ${p.suggested_lead.name}${p.suggested_lead.why ? `: ${p.suggested_lead.why}` : ""})` : ""}`], ...S.agents.map((a) => [a.id, a.name])], p.lead_by_you === 0 ? "" : p.lead_id)}</select>`, "The lead turns the suggestions into one plan. Suggestions use strength, usage limits, and cached benchmark scores.") + planning())}
      ${fold("s-start", "How the agents start", `<label class="check"><input type="checkbox" name="auto" ${draftAttr("d-auto")}${p.auto ? " checked" : ""}> Automatic mode: Swampnet starts the agents by itself when there's work, with nothing to paste</label>
        <p class="small muted">The same switch is above the agents.</p>
        <label class="check"><input type="checkbox" name="commands" ${draftAttr("d-commands")}${p.commands ? " checked" : ""}> Let agents run ordinary commands without asking</label>
        <p class="small muted">Uses Claude Code's and Antigravity's own auto mode: they run what they judge safe, such as tests, and still refuse risky steps. Off, they may only edit files. It counts when Swampnet or a watcher starts them. Codex runs commands in a sandbox that can only change the project. With this on, a second model may also let single commands out of it, which uses more of your limit. OpenCode has no such check: it runs any command unless your OpenCode settings forbid it.</p>
        ${option("any_command", "Where they have no auto mode, let them run any command", "For every project, and changed at once. Without it they can only edit files there, and no builds or tests. Antigravity has no auto mode on Windows 10. <strong>Nothing checks these commands first and there is no sandbox</strong>, so a wrong one can change or delete files outside the project, which Swampnet can't undo. Keep a backup. What you forbid in the app's own settings stays forbidden.")}
        <label class="check"><input type="checkbox" name="ask_usage" ${draftAttr("d-askusage")}${p.ask_usage ? " checked" : ""}> Ask each agent how much usage it has left when it joins</label><p class="small muted">Antigravity isn't asked, because it can't see its usage. See the Usage page for that.</p>`)}
      ${fold("s-fails", "When an agent fails or goes quiet", `<label class="check"><input type="checkbox" name="retry" ${draftAttr("d-retry")}${p.retry ? " checked" : ""}> Try a failed agent again by itself</label>
        <p class="small muted">After 1 minute, then 3, 15 and 60. After three failures in a row it's set aside between tries: nobody waits for it, and its tasks go to others. After five it waits for you.</p>
        ${field("Minutes until planning goes on without it", `<input name="go_on" type="number" min="0" max="1440" ${draftAttr("d-goon")} value="${p.go_on ?? 5}">`, "Counted once it has failed or gone silent and the others are done. An agent that is still busy isn't left out, and at least one answer is needed. 0 waits for as long as it takes. You still approve the plan as before.")}`)}
      ${fold("s-rules", "Rules", rulesField(p))}
      ${fold("s-checks", "Tests and reviews", field("Test command", `<input name="test_cmd" ${draftAttr("d-test")} value="${esc(p.test_cmd)}" placeholder="npm test">`, "Runs in the project folder after each task.") +
        field("Check finished work", `<select name="review_every" ${draftAttr("d-every")}>${options([[1, "After every task"], [2, "Every 2 tasks"], [4, "Every 4 tasks"], [6, "Every 6 tasks"], [10, "Every 10 tasks"], [0, "Only at the end"]], p.review_every)}</select>`, "One agent checks the finished tasks together, and whatever is left at the end. Risky tasks, failed tests and models without a good record are checked straight away. Your tests still run on every task.") +
        `<label class="check"><input type="checkbox" name="ask_me" ${draftAttr("d-ask")}${p.ask_me ? " checked" : ""}> Ask me before they start coding</label>` +
        field("When an agent refuses a task", `<select name="ask_other" ${draftAttr("d-other")}>${options([[0, "Come to me"], [1, "Ask one other agent first"]], p.ask_other ? 1 : 0)}</select>`, "This is for an agent that declines, and for one that its model's safety check stops. The other agent sees the reason and a warning not to do anything that could harm your files or computer. It takes the task or sends it to you. If deleting or damaging something may be involved, it always comes to you. Refused tasks don't count as failed work."))}
      ${fold("s-points", "Save points", field("Save the whole project before and after each task", `<select name="points" ${draftAttr("d-points")}>${options([["git", p.points.git ? "Yes, with Git (suggested, you have it)" : "Yes, with Git"], ["on", "Yes, in Swampnet's own storage"], ["off", "No"]], p.points.mode)}</select>`, "You go back to one with Save points, above the tasks. With Git they're all kept, in a hidden history in Swampnet's data folder. Your own repository, its branches and its commits aren't used or changed. Without Git, the automatic ones are kept for 30 days.") +
        (p.points.git ? "" : `<p class="small muted">Git isn't found on this computer. ${GIT_PAGE}</p>`) + `<p class="small muted">Left out are files that usually hold keys, folders that tools make such as node_modules, and files over 50 MB. Changes outside the project folder can't be undone, so keep a normal backup too.</p>`)}
      ${fold("s-share", "Other computers", `<p class="small muted">Agents on other computers normally don't get these. Tick what they should get in this project.</p>` +
        SHARE.map(([k, l, note]) => `<div><label class="check"><input type="checkbox" name="share" value="${k}" ${draftAttr(`d-share-${k}`)}${(p.share || "").split(" ").includes(k) ? " checked" : ""}> ${l}</label><p class="small muted">${note}</p></div>`).join("") +
        `<p class="small muted">When you untick one, its copies are deleted there at the next update, except files that were changed there.</p>`)}
      ${fold("s-handover", "Handover", `<label class="check"><input type="checkbox" name="handover" ${draftAttr("d-handover")}${p.handover ? " checked" : ""}> Keep HANDOVER.md in the project folder up to date</label>
        <p class="small muted">Swampnet writes one marked section in it, with the facts and the agents' notes. Agents don't change the file. If you have a HANDOVER.md already, your own text stays as it is, and a copy of the file is kept first.</p>
        <label class="check"><input type="checkbox" name="handover_mine" ${draftAttr("d-handover-mine")}${p.handover_mine ? " checked" : ""}> Keep my own HANDOVER.md as it is</label>
        <p class="small muted">Swampnet then writes HANDOVER-swampnet.md instead.</p>
        <div><button type="button" data-act="handover">Write it now</button></div>`)}
      ${closeRow('<button class="primary">Save</button>').replace('class="row"', 'class="row dialog-foot"')}</form>`;
  },

  settings: () => {
    const tabs = [["team", "Added models"], ["scores", "Model scores"], ["prefs", "Preferences"], ...(S.window ? [["window", "Window"]] : []), ...(S.remote ? [["devices", "Other devices"]] : []), ...(S.update ? [["updates", "Updates"]] : [])];
    const page = (k, html) => `<section${settingsTab === k ? "" : " hidden"}>${html}</section>`;
    return `<form data-form="settings" class="settings"><nav class="set-tabs" aria-label="Settings">${tabs.map(([k, l]) => `<button type="button" data-act="settings-tab" data-id="${k}" aria-pressed="${settingsTab === k}">${l}</button>`).join("")}</nav>
    <div class="set-pages">${page("team", `<h2>Added models</h2><p class="muted">For every project, grouped by where each model comes from. Changes here apply at once.</p>${teamList(true)}<div class="row"><button type="button" data-act="add-mate">Add a model or account</button><button type="button" class="plain" data-act="setup">Setup steps</button></div>`)}
    ${page("scores", aaKeyBox())}
    ${page("prefs", `<h2>Appearance</h2><div class="stack" style="gap:8px"><div class="small muted">Color theme (saved in this window, applies immediately).</div><div class="wiz-pills" role="group" aria-label="Color theme">${THEMES.map(([k, l, hex]) => `<button type="button" class="theme-pill" data-act="set-theme" data-id="${k}" aria-pressed="${(localStorage.theme || "swamp") === k}"><span class="theme-swatch" style="background:${hex}"></span>${l}</button>`).join("")}</div><div class="row" style="gap:10px;flex-wrap:wrap"><div class="wiz-pills" role="group" aria-label="Brightness">${[["system", "Follow system"], ["dark", "Dark"], ["light", "Light"]].map(([k, l]) => `<button type="button" data-act="set-mode" data-id="${k}" aria-pressed="${(localStorage.colorMode || "system") === k}">${l}</button>`).join("")}</div><div class="wiz-pills" role="group" aria-label="Accents">${[["calm", "Calm accents"], ["bright", "Bright accents"]].map(([k, l]) => `<button type="button" data-act="set-accents" data-id="${k}" aria-pressed="${(localStorage.accentMode || "calm") === k}">${l}</button>`).join("")}</div></div></div><h2>What you prefer</h2>${field("In every project", `<textarea name="preferences" ${draftAttr("d-prefs")} rows="10" placeholder="Simple over clever. Works offline. Ask me before adding a paid service.">${esc(S.preferences)}</textarea>`, "Agents read this before they suggest, plan or vote. Keep it short.")}`)}
    ${S.window ? page("window", `<h2>Window</h2>${windowRow(S.window)}`) : ""}
    ${S.remote ? page("devices", `<h2>Other devices</h2><p>${S.remote.url ? `On, at <code>${esc(S.remote.url)}</code>` : S.remote.problem ? esc(S.remote.problem) : "Off"}</p><p class="muted">Open Swampnet on your phone, or let agents on another computer join.</p><div><button type="button" data-act="remote">${S.remote.url ? "Change..." : "Set it up..."}</button></div>`) : ""}
    ${S.update ? page("updates", `<h2>Updates</h2>${updateBox(S.update)}${LOOK()}`) : ""}</div>
    <div class="row set-foot">${["prefs"].includes(settingsTab) ? '<button class="primary">Save</button>' : ""}<button type="button" class="plain" data-act="close">Close</button></div></form>`; },

  remote: () => { const r = S.remote; return r && `<form data-form="remote" class="stack"><h2>Open from other devices</h2>
    <p>Lets your phone or another computer reach this page. Anyone who gets in can direct agents that run code on this computer, so use a private network such as ZeroTier and a strong password.</p>
    ${r.url ? `<p><strong>On.</strong> Open <code>${esc(r.url)}</code> on your other device.</p>` : r.problem ? `<p><strong>${esc(r.problem)}</strong></p>` : ""}
    ${field("Network", `<select name="address" ${draftAttr("d-address")}>${options(addresses.map(([ip, n]) => [ip, `${n || "Network"} (${ip})`]), r.address)}</select>`)}
    ${field(r.has_password ? "New password" : "Password", `<input type="password" name="password" ${draftAttr("d-password")} minlength="10" autocomplete="new-password"${r.has_password ? ' placeholder="Leave empty to keep the current one"' : " required"}>`, "At least 10 characters.")}
    <label class="check"><input type="checkbox" name="agents" ${draftAttr("d-agents")}${r.agents ? " checked" : ""}> Let agents on other computers join</label>
    <p class="small muted">Copies the project to that computer, except files that look like passwords or keys. Agents there can only change the files of the task they are doing. Turning this off disconnects them all.</p>
    <p class="small muted">Windows may ask whether Python can use the network. Allow it on private networks only.</p>
    <div class="row"><button class="primary">${r.on ? "Save" : "Turn on"}</button>${r.on ? '<button type="button" data-act="remote-off">Turn off</button>' : ""}<button type="button" class="plain" data-act="close">Close</button></div></form>`; },

  model: (id) => { const a = byId(id), m = models; return a && m && `<form data-form="model" data-id="${id}" class="stack"><h2>Start ${who(a)}</h2>
    <p>Loads the model with Local Model Launchpad, then starts the agent's watcher. This uses your graphics card.</p>
    ${m.running ? `<div class="card call"><p><strong>${esc(m.running)}</strong> is running now.${m.ours ? "" : " It wasn't started from Swampnet, so stop it in Launchpad if you want a different one."}</p></div>` : ""}
    ${field("Model", `<select name="profile" ${draftAttr("d-profile")}>${options(m.profiles.map((x) => [x.id, x.name + (x.id === m.best ? " (recommended)" : "") + (x.about ? `, ${x.about}` : "")]), m.profile)}</select>`, "Pick one that remembers 64K or more. OpenCode's own instructions already take about 16K. Only one local model can be loaded at a time.")}
    ${field("Watcher opens", `<select name="watch" ${draftAttr("d-watch")}>${options([["opencode", "OpenCode"], ["goose", "Goose"], ["", "Nothing, I'll run it myself"]], m.watch)}</select>`)}
    <label class="check"><input type="checkbox" name="agents" ${draftAttr("d-agents")}${m.agents ? " checked" : ""}> Let the other agents start it too</label>
    <p class="small muted">They would use the model picked here, without asking you first.</p>
    <div class="row"><button class="primary">Start</button><button type="button" data-act="model-save">Save without starting</button>${m.ours ? '<button type="button" data-act="model-stop">Stop the model</button>' : ""}<button type="button" class="plain" data-act="close">Close</button></div></form>`; },

  setup: () => `<form data-form="setup" class="stack"><h2>Set up your agents</h2>
    <p>You do this once. After that you only tick who works on each project. What do you have?</p>
    <div class="stack" style="gap:6px">${setupChoices()}</div>
    <p class="small muted">Next you pick the models, and see how each agent starts. You can add a second account or another computer there too.</p>
    ${S.update ? LOOK() : ""}
    <div class="row"><button class="primary">Next</button><button type="button" class="plain" data-act="close">Not now</button></div></form>`,

  "any-command": () => { const many = limitedApps().includes(" and "); return `<div class="stack"><h2>May ${limitedApps()} run any command?</h2>
    <p>${many ? "They have" : "It has"} no auto mode on this computer, which would check commands first. So you choose, for every project:</p>
    <div class="card"><strong>Only edit files</strong><p class="small">The safer choice. ${many ? "They" : "It"} can't build or test, and a run can stop halfway when ${many ? "one of them" : "it"} tries another command.</p></div>
    <div class="card"><strong>Run any command</strong><p class="small">${many ? "They" : "It"} can build and test without asking you. <strong>Nothing checks these commands first and there is no sandbox</strong>, so a wrong one can change or delete files outside the project, which Swampnet can't undo. Keep a backup. What you forbid in the app's own settings stays forbidden.</p></div>
    <p class="small muted">This counts for Claude Code and Antigravity wherever they have no auto mode. You can change it under How the agents start, in a project's settings.</p>
    <div class="row"><button data-act="any-choose" data-id="no">Only edit files</button><button data-act="any-choose" data-id="yes">Run any command</button><button class="plain" data-act="next">Decide later</button></div></div>`; },

  team: () => `<div class="stack"><h2>Added models</h2><p class="muted">Pick from these for each project, grouped by source. Changes here apply to the projects they are on.</p>
    ${teamList()}
    <div class="row dialog-foot"><button class="primary" data-act="next">Done</button><button data-act="add-mate">Add a model or account</button><button class="plain" data-act="setup">Setup steps</button></div></div>`,

  pick: () => { const here = S.agents.map((a) => a.name), left = S.team.filter((m) => !here.includes(m.name)); return `<div class="stack"><h2>Add to ${esc(S.project.name)}</h2>
    ${left.length ? '<p class="small muted">Edit changes an agent for every project. To change it only here, add it and press Edit on its card.</p>' : ""}
    <div class="offers">${left.map((m) => `<div class="offer"><div><strong>${esc(m.name)}</strong><div class="small muted">${aboutMate(m)}</div></div>
      <div class="row"><button type="button" data-act="mate" data-back="pick" data-id="${m.id}" aria-label="Edit ${esc(m.name)}">Edit</button><button type="button" class="btn-add" data-act="pick-one" data-id="${m.id}" aria-label="Add ${esc(m.name)}">Add</button></div></div>` + (m.machine ? thereField(m) : "")).join("") || "<p>Everyone on your team is on this project.</p>"}</div>
    <div class="row dialog-foot"><button class="primary" data-act="close">Done</button><button data-act="add-mate" data-id="pick">Set up another agent</button></div></div>`; },

  mate: (id) => { const m = mate(id); return m && `<form data-form="mate" data-id="${id}" class="stack"><h2>${who(m)}</h2>
    ${m.machine ? `<div class="card${m.connected ? "" : " call"}">${m.connected ? `<p><strong>Connected</strong> on ${esc(m.machine)}. Projects start there by themselves when you pick ${esc(m.name)}. Keep its terminal open.</p>` : `<p><strong>Not connected.</strong> ${
      !(S.remote?.url && S.remote.agents) ? 'First let other computers in: <button type="button" data-act="remote">Open from other devices...</button> and tick "Let agents on other computers join". Then come back here.'
      : m.wake !== "watcher" ? "Because you paste its message, it is set up for each project: press <strong>Set it up</strong> on its card there."
      : `On the Linux or Mac computer, install the app and sign in with the account it should use. Then run the setup command in a terminal there. It works for every project, now and later. <button type="button" data-act="copy-setup" data-id="${id}">Copy the setup command</button>`}</p>`}</div>` : ""}
    ${padOf(m) ? field("Launchpad preset", `<select name="preset" ${draftAttr("d-preset")}>${presetOptions(padOf(m), m.profile)}</select>`, presetWhy(padOf(m))) : ""}${agentFields(m)}${whereField(m)}
    <p class="small muted">This is for your team, so it counts in every project. To change it for one project only, press Edit on its card there.</p><div class="row dialog-foot"><button type="button" class="plain" data-act="${mateBack}">Back</button><button type="button" class="plain danger" data-act="remove-mate" data-id="${id}">Remove from the team</button><button class="primary" style="margin-left:auto">Save</button></div></form>`; },

  "add-agent": () => {
    if (addStep === "pick" && S.openrouter) {
      return `<div class="stack"><h2>Add a model or app</h2>
        <p class="muted">Choose where this agent runs.</p>
        <div class="wiz-grid">
          <button type="button" class="wiz-card" data-act="add-app-step"><strong>An app on this computer</strong><span class="small muted">Claude Code, Antigravity, Codex, or paste into any app</span></button>
          <button type="button" class="wiz-card" data-act="openrouter"><strong>OpenRouter</strong><span class="small muted">Free and cheap models with daily spend limits</span></button>
          <button type="button" class="wiz-card" data-act="api"><strong>An API / free tier (BYOK)</strong><span class="small muted">Z.AI, Google AI Studio, Groq, NVIDIA NIM &amp; more via OpenCode</span></button>
          <button type="button" class="wiz-card" data-act="local"><strong>A local model</strong><span class="small muted">Local Model Launchpad, Strata, Ollama, or LM Studio</span></button>
        </div>
        <div class="row"><button type="button" class="plain" data-act="next">Cancel</button></div></div>`;
    }
    const p = APP_PRESETS[addApp] || APP_PRESETS.claude;
    const fam = drafts["d-family"] ?? p.family;
    const nameVal = drafts["d-name"] ?? nextFreeName(p.base);
    const tabs = `<div class="wiz-pills" role="group" aria-label="App">${Object.entries(APP_PRESETS).map(([k, x]) => `<button type="button" data-act="add-preset" data-id="${k}" aria-pressed="${addApp === k}">${esc(x.label)}</button>`).join("")}</div>`;
    const starts = field("How it starts", `<select name="wake" ${draftAttr("d-wake")}>${options(HOW, drafts["d-wake"] ?? p.wake)}</select>`);
    const acc = field("Account", `<input name="account" ${draftAttr("d-account")} value="${esc(drafts["d-account"] ?? p.account)}" placeholder="Any name" autocomplete="off">`, "Same name shares usage.");
    const skills = canField({ family: fam });
    const foot = (label, off = false) => `<div class="row dialog-foot">${S.openrouter ? '<button type="button" class="plain" data-act="add-back">Back</button>' : ""}<button type="button" class="plain" data-act="next">Cancel</button><button class="primary" style="margin-left:auto"${off ? " disabled" : ""}>${label}</button></div>`;
    const more = (html) => `<details class="group-fold" data-fold="add-app-more"${folded("add-app-more", false) ? " open" : ""}><summary><h3>More options</h3></summary><div class="stack">${html}</div></details>`;
    if (addApp !== "other") {
      const r = appModels[addApp], n = tickedRows(addApp).length, other = field(r?.models.length ? "Another model" : "Model", `<input name="model" ${draftAttr("d-model")} value="${esc(drafts["d-model"] || "")}" placeholder="${esc(p.modelHint)}">`, "Its name, if it isn't in the list.") + (typedRow(addApp) ? `<div class="app-model on">${rowChoices(addApp, typedRow(addApp))}</div>` : "");
      return `<form data-form="add-agent" class="stack"><h2>Add an app</h2>${tabs}
        <p class="muted">Tick the models you want. Each becomes an agent of its own, and they share your account's usage.</p>
        ${!r ? "<p>Looking up the models...</p>" : ""}${r?.problem ? `<p class="small late">${esc(r.problem)}</p>` : ""}
        ${addApp === "gemini" && r?.accounts?.length ? `<p class="small muted">${r.signed_in ? `Antigravity is signed in with ${esc(r.signed_in)} now. ` : ""}An agent waits while you're signed in with an account that doesn't have its model. To see the models of another account, switch to it in Antigravity and <button type="button" class="link" data-act="add-look">look again</button>.</p>` : ""}
        <div class="app-models">${appRows(addApp).map((m) => appModelRow(addApp, m)).join("")}</div>
        ${S.openrouter && ratings && n ? SCORES_BY : ""}
        ${r && !r.models.length ? other : ""}
        ${addApp === "gemini" ? starts : `<div class="two">${starts}${acc}</div>`}
        ${drafts["d-wake"] === "self" ? `<p class="small late">When you paste, Swampnet can't choose the model. Pick it in ${esc(p.label)} yourself.</p>` : ""}
        ${fam === "gemini" ? `<p class="small muted">${AGY}</p>` : ""}
        ${more(`${r?.models.length ? other : ""}${addApp === "gemini" ? `${followsField({ family: fam })}${acc}` : ""}${skills}${whereField()}`)}
        ${foot(n > 1 ? `Add ${n} agents` : "Add agent", !n)}</form>`;
    }
    return `<form data-form="add-agent" class="stack"><h2>Add an app</h2>${tabs}
      <div class="two">${field("Name", `<input name="name" ${draftAttr("d-name")} value="${esc(nameVal)}" required autofocus>`)}
        ${field("Model (optional)", `<input name="model" ${draftAttr("d-model")} value="${esc(drafts["d-model"] || "")}" placeholder="${esc(p.modelHint)}">`)}</div>
      <div class="two">${starts}${acc}</div>
      <p class="small muted">Paste the start message into any app with a terminal. Auto-start supports Claude Code, Antigravity, Codex and OpenCode (plus custom CLIs via <code>watch --run</code>).</p>
      ${more(`<div class="three">${field("Model family", `<select name="family" ${draftAttr("d-family")}>${options(Object.entries(NAMES).filter(([k]) => k !== "you"), fam)}</select>`)}
          ${field("Strength", `<select name="strength" ${draftAttr("d-strength")}>${options(STRENGTHS, drafts["d-strength"] ?? p.strength)}</select>`)}
          ${field("Cost to run", `<select name="cost" ${draftAttr("d-cost")}>${options(Object.entries(COST_NAMES), drafts["d-cost"] ?? p.cost)}</select>`)}</div>
        ${followsField({ family: fam })}${skills}${whereField()}`)}
      ${foot("Add agent")}</form>`;
  },

  planners: () => `<form data-form="planners" class="stack"><h2>Who plans</h2>
    <p>These agents suggest how to do the work and check the plan. The others only build and review, which saves time and usage.</p>
    <p class="muted">Normally that's every agent with strength 4 to 6. If none of those is available, the strongest one plans.</p>
    <div>${S.agents.map((a) => `<label class="check"><input type="checkbox" name="planner" value="${a.id}"${(S.project.planners.length ? S.project.planners : S.planning).includes(a.id) ? " checked" : ""}> ${who(a)} <span class="small muted">strength ${a.strength} of 6${a.joined_at ? "" : ", not joined yet"}</span></label>`).join("")}</div>
    <div class="row"><button class="primary">Save</button>${S.project.planners.length ? '<button type="button" data-act="planners-auto">Let Swampnet choose</button>' : ""}<button type="button" class="plain" data-act="close">Cancel</button></div></form>`,
  rename: (id) => `<form data-form="rename" data-id="${id}" class="stack"><h2>Rename project</h2>
    ${field("Name", `<input name="name" ${draftAttr("d-name")} required autofocus value="${esc(S.projects.find((x) => x.id === id)?.name)}">`, "Its folder keeps its name.")}${closeRow('<button class="primary">Rename</button>')}</form>`,

  "delete-project": () => deleting && `<form data-form="delete-project" class="stack"><h2>Delete ${esc(deleting.name)}?</h2>
    <p>Its conversation, tasks and undo copies are deleted from Swampnet for good, and its agents are stopped. To keep them, archive it instead.</p>
    ${!deleting.there ? "<p>Its folder is gone already.</p>" : deleting.refuse ? `<p>The files in <code>${esc(deleting.folder)}</code> stay, because Swampnet won't delete that folder: ${esc(deleting.refuse)}</p>`
      : !S.openrouter ? `<p>The files in <code>${esc(deleting.folder)}</code> stay. You can only delete those on the computer that runs Swampnet.</p>`
      : `<label class="check"><input type="checkbox" name="files" ${draftAttr("d-files-too")}> Also move the project's folder to the Recycle Bin</label>
      <p class="small muted"><code>${esc(deleting.folder)}</code><br>${deleting.all ? "" : "More than "}${plural(deleting.files, "file")}, ${bytes(deleting.size)}. That is everything in it, also what was there before Swampnet. If it's too big for the Recycle Bin, Windows asks you before deleting it for good.</p>`}
    ${deleting.copies.length ? `<p>These copies on other computers stay, so delete them there yourself: ${deleting.copies.map((c) => `<code>${esc(c.folder)}</code> on ${esc(c.machine)}`).join(", ")}</p>` : ""}
    <div class="row"><button class="danger">Delete project</button><button type="button" class="plain" data-act="close">Cancel</button></div></form>`,

  local: () => {
    if (!S.openrouter) return "";
    const padModels = local?.launchpad?.models || [];
    const srvList = local?.servers || [];
    const localOC = Object.entries(ocProviders || {}).filter(([id]) => isLocalOC(id) && id.toLowerCase() !== "launchpad").sort((a, b) => localOCLabel(a[0]).localeCompare(localOCLabel(b[0])));
    const nothing = local && !padModels.length && !srvList.length && !localOC.length;
    const ocSections = localOC.map(([id, n]) => {
      const key = `local-oc-${id}`;
      const isOpen = folded(key, false);
      let body = "";
      if (isOpen) {
        const st = ocModelsCache[id];
        if (!st) setTimeout(() => { if (open?.kind === "local" && !ocModelsCache[id]) loadOCProviderModels(id); }, 0);
        const list = st?.models || [];
        const lFind = (drafts[`d-loc-find-${id}`] || "").toLowerCase().split(/\s+/).filter(Boolean);
        const entries = list.map((full) => {
          const short = full.startsWith(`${id}/`) ? full.slice(id.length + 1) : full;
          const meta = apiModelMeta(short, id);
          const m = localRatingFor(short, full) || { score: null, coding_score: null, engineering_score: null, both_score: null, swe: null, strength: 2, context: meta.context };
          if (!m.context) m.context = meta.context;
          return { full, short, meta, m };
        }).filter((x) => lFind.every((w) => x.full.toLowerCase().includes(w)));
        const rows = entries.slice(0, 80).map(({ full, short, meta, m }) => {
          const has = S.team.some((a) => a.model === full);
          const tags = `<span class="free-tag">Free</span>${meta.vision ? `<span class="meta-tag">Vision</span>` : ""}`;
          const parts = [hasRating(m) || m.swe ? `<strong>${levelOf(m)}</strong>` : "", m.context ? `remembers ${room(m.context)} tokens` : ""].filter(Boolean);
          return `<div class="offer"><div><strong>${esc(short)}</strong>${tags}<div class="small muted">${parts.length ? `${parts.join(" · ")}<br>` : ""}${esc(full)}</div></div>
            <button type="button" class="${has ? "btn-added" : "btn-add"}" data-act="api-add" data-target="${esc(id)}" data-model="${esc(full)}" data-strength="${m.strength || 2}" data-context="${m.context || ""}" data-cost="free">${has ? "Add another" : "Add"}</button></div>`;
        }).join("");
        body = `<div class="stack" style="gap:8px">
          <div class="row" style="justify-content:space-between;flex-wrap:wrap"><span class="small muted">${n} model${n === 1 ? "" : "s"} via OpenCode</span><button type="button" class="plain" data-act="oc-reload" data-target="${esc(id)}">Reload</button></div>
          ${!st || st.loading ? `<p class="small muted">Loading models…</p>`
            : st.error ? `<p class="small late">${esc(st.error)}</p>`
            : list.length ? `${list.length > 5 ? `<input type="search" ${draftAttr(`d-loc-find-${id}`)} placeholder="Find a model" aria-label="Find a model">` : ""}
            <div class="offers local-list">${rows || "<p>Nothing matches.</p>"}${entries.length > 80 ? `<p class="small muted">${entries.length - 80} more. Type a name to narrow it down.</p>` : ""}</div>`
            : `<p class="small muted">No models returned.</p>`}
        </div>`;
      }
      return `<details class="group-fold" data-fold="${key}" data-oc-fold="${esc(id)}"${isOpen ? " open" : ""}><summary><h3 class="team-group-head">${esc(localOCLabel(id))}<span class="free-tag">Free</span><span class="meta-tag">OpenCode</span><span class="small muted group-count">${n} model${n === 1 ? "" : "s"}</span></h3></summary>${body}</details>`;
    });
    const padFold = padModels.length ? `<details class="group-fold" data-fold="local-launchpad"${folded("local-launchpad", false) ? " open" : ""}><summary><h3 class="team-group-head">Local Model Launchpad<span class="free-tag">Free</span><span class="small muted group-count">${padModels.length} model${padModels.length === 1 ? "" : "s"}</span></h3></summary><div class="stack" style="gap:6px"><div class="offers local-list">${padModels.map(padModel).join("")}</div></div></details>` : "";
    const srvCount = srvList.reduce((acc, x) => acc + x.models.length, 0);
    const srvFold = srvList.length ? `<details class="group-fold" data-fold="local-servers"${folded("local-servers", false) ? " open" : ""}><summary><h3 class="team-group-head">Local servers<span class="free-tag">Free</span><span class="small muted group-count">${srvCount} model${srvCount === 1 ? "" : "s"}</span></h3></summary><div class="stack" style="gap:8px">${field("How much they remember, in tokens", `<select ${draftAttr("d-context")}>${options([[32768, "32K"], [65536, "64K"], [131072, "128K"], [262144, "256K"]], 65536)}</select>`, "Set the same size in Ollama or LM Studio (Ollama may default to 4K).")}<div class="offers local-list">${srvList.flatMap((x) => x.models.map((m) => { const again = S.team.some((a) => a.model === `local/${m}` && a.runs_on === x.url); return `<div class="offer"><div><strong>${esc(m)}</strong><span class="free-tag">Free</span><div class="small muted">${esc(x.name)}</div></div><button type="button" class="${again ? "btn-added" : "btn-add"}" data-act="local-add" data-server="${esc(x.url)}" data-model="${esc(m)}" aria-label="Add ${esc(m)}">${again ? "Add another" : "Add"}</button></div>`; })).join("")}</div></div></details>` : "";
    const urlFold = `<details class="group-fold" data-fold="local-url"${folded("local-url", !!nothing) ? " open" : ""}><summary><h3 class="team-group-head">Add a local server URL${(local?.typed || []).length ? `<span class="small muted group-count">${local.typed.length} saved</span>` : ""}</h3></summary><div class="stack" style="gap:8px"><form data-form="server" class="row"><input name="address" ${draftAttr("d-address")} required placeholder="http://192.168.1.5:1234" aria-label="Another server's address" style="flex:1"><button>Add server</button></form>${(local?.typed || []).map((x) => `<div class="row small"><code>${esc(x)}</code><button type="button" class="link" data-act="local-forget" data-id="${esc(x)}">Forget it</button></div>`).join("")}</div></details>`;
    const padNote = local && !local.apps.opencode ? ` <span class="late">OpenCode wasn't found on this computer.</span>` : "";
    return `<div class="stack"><h2>Models on this computer</h2>
      <p class="muted small">Free models run via OpenCode (its instructions take ~16K tokens, so prefer 64K+).${padNote}</p>
      ${local || localOC.length ? `<div class="team-list">${padFold}${srvFold}${ocSections.join("")}${!ocProviders ? `<p class="small muted">Checking OpenCode for local providers…</p>` : ""}${nothing ? `<p class="muted small">Nothing was found yet. Start Ollama, LM Studio, Strata, or Local Model Launchpad, then press Look again.</p>` : ""}${urlFold}</div>` : `<p class="muted">Looking for local models…</p>`}
      <div class="row dialog-foot"><button type="button" data-act="add-back">Back</button><button type="button" data-act="local-look"${lookingLocal ? " disabled" : ""}>${lookingLocal ? "Looking…" : "Look again"}</button><button type="button" class="primary" data-act="next" style="margin-left:auto">Done</button></div></div>`;
  },

  api: () => {
    const ocAdded = Object.entries(ocProviders || {}).filter(([id]) => !isLocalOC(id)).sort((a, b) => a[0].localeCompare(b[0]));
    const customList = S.custom_apis || [];
    const addedSet = new Set(ocAdded.map(([id]) => id));
    const totalAdded = ocAdded.length + customList.length;
    const rawTarget = drafts["d-api-target"] || "";
    const firstConnected = customList.length ? `custom:${customList[0].slug}` : ocAdded.length ? ocAdded[0][0] : "";
    const provFreeTag = (p) => {
      if (!p || p.sub) return false;
      const flp = p.flSlug ? ratings?.free_llm?.[p.flSlug] : null;
      return !!(flp?.category || p.group === "Free tiers & popular");
    };
    const isCustomTarget = rawTarget.startsWith("custom:");
    const target = rawTarget || (apiTab === "connected" ? firstConnected : (API_PROVIDERS.find((p) => !addedSet.has(p.id))?.id || "custom:new"));
    const isCustom = target.startsWith("custom:");
    const prov = apiProv(target), isSub = !isCustom && !!prov.sub;
    const savedCustom = isCustom ? customList.find((x) => `custom:${x.slug}` === target) : null;
    const customFlSlug = isCustom ? (drafts["d-custom-fl"] ?? savedCustom?.fl_slug ?? "") : "";
    const flSlug = isCustom ? customFlSlug : (prov.flSlug || "");
    const fl = flSlug ? ratings?.free_llm?.[flSlug] : null;
    const cmd = ocCmd("login", target);
    const shortCmd = `opencode auth login ${target}`;
    const account = drafts["d-api-account"] ?? prov.account;
    const tabs = `<div class="tabs"><button type="button" data-act="api-tab" data-tab="connected" aria-pressed="${apiTab === "connected"}">Connected${totalAdded ? ` (${totalAdded})` : ""}</button><button type="button" data-act="api-tab" data-tab="connect" aria-pressed="${apiTab === "connect"}">Connect a provider</button><button type="button" data-act="api-tab" data-tab="best" aria-pressed="${apiTab === "best"}">Best free right now</button><button type="button" data-act="api-tab" data-tab="value" aria-pressed="${apiTab === "value"}">Best value</button></div>`;
    const credit = `<div class="api-credit"><p class="small muted">Free-tier limits &amp; uptime from <a href="https://free-llm.com" target="_blank" rel="noopener">free-llm.com</a> · Scores: <a href="https://artificialanalysis.ai/" target="_blank" rel="noopener">Artificial Analysis</a> (via OpenRouter${ratings?.aa_on ? " + API v2" : ""}) &amp; SWE-bench · Pricing: models.dev.</p></div>`;

    const customModelSection = (sc, flObj) => {
      const sk = sc.slug;
      const cFind = (drafts[`d-custom-find-${sk}`] || "").toLowerCase().split(/\s+/).filter(Boolean);
      const cSort = drafts[`d-custom-sort-${sk}`] ?? localStorage.customSort ?? "both";
      const flModels = (flObj?.models || []).map((x) => {
        const cands = [x.key, x.id, x.name];
        const rt = ratingFor(cands), swe = sweFor(cands);
        const m = (rt || swe) ? withMode({ score: rt?.score ?? null, coding_score: rt?.coding_score ?? null, engineering_score: rt?.engineering_score ?? null, both_score: rt?.both_score ?? null, swe, strength: rt?.strength ?? 3, context: x.context || 0 }) : { score: null, coding_score: null, engineering_score: null, both_score: null, swe: null, strength: 3, context: x.context || 0 };
        const isFree = /:free$/i.test(x.id || "") || flObj?.category === "permanent";
        const isTrial = !isFree && flObj?.category === "trial_credit";
        return { ...x, m, isFree, isTrial };
      }).filter((x) => cFind.every((w) => `${x.id} ${x.name}`.toLowerCase().includes(w)));
      if (cSort === "both") flModels.sort((a, b) => (b.m.swamp_avg ?? -1) - (a.m.swamp_avg ?? -1) || (b.m.swe?.resolved ?? -1) - (a.m.swe?.resolved ?? -1));
      else if (cSort === "coding") flModels.sort((a, b) => (b.m.coding_score ?? -1) - (a.m.coding_score ?? -1) || (b.m.swamp_avg ?? -1) - (a.m.swamp_avg ?? -1));
      else if (cSort === "score") flModels.sort((a, b) => (b.m.score ?? -1) - (a.m.score ?? -1) || (b.m.swamp_avg ?? -1) - (a.m.swamp_avg ?? -1));
      else if (cSort === "context") flModels.sort((a, b) => (b.m.context || 0) - (a.m.context || 0));
      const modelRows = flModels.map((x) => {
        const full = `${sc.slug}/${x.id}`;
        const has = S.team.some((a) => a.model === full && a.runs_on === `custom:${sc.slug}`);
        const tags = `${x.isFree ? `<span class="free-tag">Free</span>` : x.isTrial ? `<span class="meta-tag">Trial credit</span>` : ""}${x.vision ? `<span class="meta-tag">Vision</span>` : ""}`;
        return `<div class="offer"><div><strong>${esc(x.name || x.id)}</strong>${tags}<div class="small muted"><strong>${levelOf(x.m)}</strong>${x.m.context ? ` · remembers ${room(x.m.context)} tokens` : ""}<br>${esc(x.id)}</div></div>
          <button type="button" class="${has ? "btn-added" : "btn-add"}" data-act="custom-add" data-slug="${esc(sc.slug)}" data-model="${esc(x.id)}" data-strength="${x.m.strength || 3}" data-context="${x.m.context || 0}" data-cost="${x.isFree ? "free" : "low"}">${has ? "Add another" : "Add"}</button></div>`;
      }).join("");
      const manualForm = `<form data-form="custom-model" class="row" style="flex-wrap:wrap"><input type="hidden" name="slug" value="${esc(sc.slug)}"><input name="model" ${draftAttr(`d-custom-model-${sk}`)} required placeholder="Model ID (e.g. qwen4-35b-a3b-abliterated:free)" style="flex:1;min-width:180px"><button class="primary">Add model</button></form>`;
      const editForm = `<form data-form="custom-api" class="stack">
          <div class="two">${field("Name", `<input name="name" ${draftAttr(`d-custom-name-${sk}`)} required value="${esc(drafts[`d-custom-name-${sk}`] ?? sc.name)}" placeholder="UncensoredLabs">`)}
            ${field("Base URL", `<input name="base_url" ${draftAttr(`d-custom-url-${sk}`)} required value="${esc(drafts[`d-custom-url-${sk}`] ?? sc.base_url)}" placeholder="https://example.com/v1">`)}</div>
          ${field("API key", `<input type="password" name="key" ${draftAttr(`d-custom-key-${sk}`)} autocomplete="off" placeholder="${sc.has_key ? "Leave blank to keep saved key" : "Paste your API key"}"${sc.has_key ? "" : " required"}>`, "Stored locked with Windows DPAPI. Never written to OpenCode.")}
          <input type="hidden" name="slug" value="${esc(sc.slug)}">
          <input type="hidden" name="fl_slug" value="${esc(sc.fl_slug || "")}">
          <div class="row"><button class="primary">Save changes</button><button type="button" class="plain danger" data-act="custom-remove" data-slug="${esc(sc.slug)}" style="margin-left:auto">Remove</button></div>
        </form>`;
      const hasFlModels = (flObj?.models || []).length > 0;
      const manKey = `custom-manual-${sk}`, editKey = `custom-edit-${sk}`;
      return `<div class="stack" style="gap:8px">
        ${hasFlModels ? `<div class="row" style="flex-wrap:wrap"><input type="search" ${draftAttr(`d-custom-find-${sk}`)} placeholder="Find a model" aria-label="Find a model" style="flex:1;min-width:140px"><select ${draftAttr(`d-custom-sort-${sk}`)} aria-label="Sort by" style="width:auto;flex:none">${options([["", "Sort: Default"], ["both", "Sort: Swampnet avg"], ["coding", "Sort: Coding score"], ["score", "Sort: Intel score"], ["context", "Sort: Context"]], cSort)}</select></div>
        <div class="offers">${modelRows || "<p>Nothing matches.</p>"}</div>` : ""}
        <details class="group-fold" data-fold="${manKey}"${folded(manKey, !hasFlModels) ? " open" : ""}><summary><h3>Add a model manually</h3></summary><div class="stack">${manualForm}</div></details>
        <details class="group-fold" data-fold="${editKey}"${folded(editKey, false) ? " open" : ""}><summary><h3>Edit provider &amp; key</h3></summary><div class="stack">${editForm}</div></details></div>`;
    };

    if (apiTab === "value") {
      const bvFind = (drafts["d-bv-find"] || "").toLowerCase().split(/\s+/).filter(Boolean);
      const bvMin = Number(drafts["d-bv-min"] || 0);
      const bvMax = drafts["d-bv-max"] ? Number(drafts["d-bv-max"]) : Infinity;
      const bvSort = drafts["d-bv-sort"] ?? localStorage.bvSort ?? "value";
      const items = Object.entries(ratings?.scores || {}).map(([slug, v]) => {
        const m = withMode({ id: slug, name: slug.split("/").pop(), ...v, swe: sweFor(slug) });
        const bp = blendPrice(m);
        return { ...m, bp, val: bp != null && bp > 0 ? (ratingRatio(m) ?? 0) * 100 / bp : bp === 0 ? Infinity : null };
      }).filter((m) => hasRating(m) && m.bp != null && m.strength >= bvMin && m.bp <= bvMax && bvFind.every((w) => m.id.toLowerCase().includes(w)));
      if (bvSort === "value") items.sort((a, b) => (b.val ?? -1) - (a.val ?? -1) || (b.swamp_avg ?? -1) - (a.swamp_avg ?? -1));
      else if (bvSort === "both") items.sort((a, b) => (b.swamp_avg ?? -1) - (a.swamp_avg ?? -1) || (a.bp ?? 999) - (b.bp ?? 999));
      else if (bvSort === "coding") items.sort((a, b) => (b.coding_score ?? -1) - (a.coding_score ?? -1) || (b.swamp_avg ?? -1) - (a.swamp_avg ?? -1) || (a.bp ?? 999) - (b.bp ?? 999));
      else if (bvSort === "score") items.sort((a, b) => (b.score ?? -1) - (a.score ?? -1) || (b.swamp_avg ?? -1) - (a.swamp_avg ?? -1) || (a.bp ?? 999) - (b.bp ?? 999));
      else if (bvSort === "cost") items.sort((a, b) => (a.bp ?? 999) - (b.bp ?? 999) || (b.swamp_avg ?? -1) - (a.swamp_avg ?? -1));
      else if (bvSort === "context") items.sort((a, b) => (b.context || 0) - (a.context || 0) || (b.val ?? -1) - (a.val ?? -1));
      const rows = items.slice(0, 60).map((m) => {
        const pref = m.id.split("/")[0], matchProv = API_PROVIDERS.find((p) => p.scorePrefix === `${pref}/`);
        const orHit = (offers || []).find((x) => x.id.split(":")[0].toLowerCase() === m.id);
        const btn = orHit ? `<button type="button" class="btn-add" data-act="openrouter-add" data-id="${esc(orHit.id)}">Add</button>`
          : matchProv ? `<button type="button" data-act="api-pick" data-target="${esc(matchProv.id)}">Connect</button>`
          : `<button type="button" data-act="api-pick" data-target="openrouter">OpenRouter</button>`;
        const badge = m.val === Infinity ? `<span class="free-tag">Free</span>` : m.val != null ? `<span class="meta-tag">${Math.round(m.val)} pts/$</span>` : "";
        return `<div class="offer"><div><strong>${esc(m.id)}</strong>${badge}<div class="small muted"><strong>${levelOf(m)}</strong> · ${dollars(m.bp)}/M blended (${dollars(m.price_in)} in, ${dollars(m.price_out)} out)${m.context ? ` · ${room(m.context)}` : ""}</div></div>${btn}</div>`;
      }).join("");
      return `<div class="stack"><h2>Add an API</h2>${tabs}
        <div class="row" style="flex-wrap:wrap"><input type="search" ${draftAttr("d-bv-find")} placeholder="deepseek glm gemini" aria-label="Find a model" style="flex:1;min-width:130px"><select ${draftAttr("d-bv-min")} aria-label="Minimum level" style="width:auto;flex:none">${options([["0", "Any level"], ["3", "Medium+"], ["4", "Hard+"], ["5", "Very hard+"], ["6", "Extreme"]], String(bvMin))}</select><select ${draftAttr("d-bv-max")} aria-label="Max price" style="width:auto;flex:none">${options([["", "Any $/M"], ["0.25", "≤ $0.25/M"], ["0.5", "≤ $0.50/M"], ["1", "≤ $1/M"], ["3", "≤ $3/M"], ["5", "≤ $5/M"]], drafts["d-bv-max"] || "")}</select><select ${draftAttr("d-bv-sort")} aria-label="Sort by" style="width:auto;flex:none">${options([["value", "Sort: Best value"], ["both", "Sort: Swampnet avg"], ["coding", "Sort: Coding score"], ["score", "Sort: Intel score"], ["cost", "Sort: Cheapest"], ["context", "Sort: Context"]], bvSort)}</select><select ${draftAttr("d-rateby")} aria-label="Rate by" style="width:auto;flex:none">${options([["both", "Rate: Both"], ["coding", "Rate: Coding"], ["intel", "Rate: Intel"]], rateBy())}</select></div>
        <p class="small muted">Value is <strong>score (0–100) ÷ blended $ per 1M tokens</strong> (75% input / 25% output).</p>
        <div class="offers">${ratings?.sources?.openrouter ? (rows || "<p>Nothing matches.</p>") : "<p>Loading scores &amp; pricing...</p>"}</div>
        ${credit}
        <div class="row dialog-foot">${S.openrouter ? '<button type="button" data-act="add-back">Back</button>' : ""}<button type="button" class="plain" data-act="api-refresh">Refresh data</button><button type="button" class="primary" data-act="next" style="margin-left:auto">Done</button></div></div>`;
    }

    if (apiTab === "best") {
      const bfFind = (drafts["d-bf-find"] || "").toLowerCase().split(/\s+/).filter(Boolean);
      const noCard = !!drafts["d-bf-nocard"], onlyOC = drafts["d-bf-opencode"] ?? true;
      const bfSort = drafts["d-bf-sort"] ?? localStorage.bfSort ?? "both";
      const grouped = new Map();
      for (const [slug, p] of Object.entries(ratings?.free_llm || {})) {
        if (noCard && p.signup !== "no") continue;
        const oc = apiByFlSlug(slug);
        if (onlyOC && !oc) continue;
        for (const m of p.models || []) {
          const norm = (m.key || m.id || m.name).toLowerCase().split(":")[0];
          const cands = [m.key, m.id, m.name, norm];
          const rt = ratingFor(cands, oc?.scorePrefix || "");
          const swe = sweFor(cands);
          if (!grouped.has(norm)) {
            const entry = { key: norm, name: m.name, id: m.id, context: m.context || 0, vision: !!m.vision,
              score: rt?.score ?? null, coding_score: rt?.coding_score ?? null, engineering_score: rt?.engineering_score ?? null,
              both_score: rt?.both_score ?? null, swe, strength: rt?.strength ?? 3, providers: [] };
            grouped.set(norm, withMode(entry));
          } else {
            const g = grouped.get(norm);
            if (!hasRating(g) && rt) {
              Object.assign(g, withMode({ ...g, score: rt.score ?? null, coding_score: rt.coding_score ?? null,
                engineering_score: rt.engineering_score ?? null, both_score: rt.both_score ?? null }));
            }
            if (!g.swe && swe) g.swe = swe;
          }
          const g = grouped.get(norm);
          if (m.context > g.context) g.context = m.context;
          if (m.vision) g.vision = true;
          if (!g.providers.some((x) => x.slug === slug)) {
            g.providers.push({ slug, name: p.name, status: p.status, signup: p.signup, rate_limit: p.rate_limit,
              daily_limit: p.daily_limit, url: p.key_help_url || p.website, website: p.website || "", baseUrl: p.openai_base_url || "", ocId: oc?.id || "" });
          }
        }
      }
      const list = [...grouped.values()].filter((g) => bfFind.every((w) => `${g.name} ${g.key} ${g.providers.map((p) => p.name).join(" ")}`.toLowerCase().includes(w)));
      if (bfSort === "both") list.sort((a, b) => (b.swamp_avg ?? -1) - (a.swamp_avg ?? -1) || (b.swe?.resolved ?? -1) - (a.swe?.resolved ?? -1) || b.providers.length - a.providers.length);
      else if (bfSort === "coding") list.sort((a, b) => (b.coding_score ?? -1) - (a.coding_score ?? -1) || (b.swamp_avg ?? -1) - (a.swamp_avg ?? -1) || (b.swe?.resolved ?? -1) - (a.swe?.resolved ?? -1) || b.providers.length - a.providers.length);
      else if (bfSort === "score") list.sort((a, b) => (b.score ?? -1) - (a.score ?? -1) || (b.swamp_avg ?? -1) - (a.swamp_avg ?? -1) || (b.swe?.resolved ?? -1) - (a.swe?.resolved ?? -1) || b.providers.length - a.providers.length);
      else if (bfSort === "swe") list.sort((a, b) => (b.swe?.resolved ?? -1) - (a.swe?.resolved ?? -1) || (b.swamp_avg ?? -1) - (a.swamp_avg ?? -1));
      else if (bfSort === "providers") list.sort((a, b) => b.providers.length - a.providers.length || (b.swamp_avg ?? -1) - (a.swamp_avg ?? -1));
      else if (bfSort === "context") list.sort((a, b) => b.context - a.context || (b.swamp_avg ?? -1) - (a.swamp_avg ?? -1));
      const rows = list.slice(0, 60).map((g) => {
        const chips = g.providers.slice(0, 5).map((p) => {
          const isUp = p.status === "ok" || p.status === "up";
          const st = isUp ? "ok" : p.status === "down" ? "down" : "";
          const stText = p.status === "ok" ? "Inference verified today" : p.status === "up" ? "Online today" : p.status === "down" ? "Down today" : p.status ? `Status: ${p.status}` : "";
          const warn = watchOutText(p.slug);
          const tip = [stText, flCardLabel(p.signup), p.rate_limit, p.daily_limit, warn ? `Watch out: ${warn}` : "", !p.ocId && p.baseUrl ? "Click to set up as OpenAI-compatible API" : ""].filter(Boolean).join(" · ");
          const act = p.ocId ? `<button type="button" data-act="api-pick" data-target="${esc(p.ocId)}">${esc(p.name)}${watchOutBadge(p.slug)}</button>`
            : p.baseUrl ? `<button type="button" data-act="custom-pick" data-fl="${esc(p.slug)}">${esc(p.name)}${watchOutBadge(p.slug)}</button>`
            : `<a href="${esc(p.url)}" target="_blank" rel="noopener">${esc(p.name)}${watchOutBadge(p.slug)} ↗</a>`;
          return `<span class="bf-chip" title="${esc(tip)}"><span class="status-dot ${st}"></span>${act}</span>`;
        }).join("") + (g.providers.length > 5 ? `<span class="bf-chip">+${g.providers.length - 5} more</span>` : "");
        const tags = `<span class="free-tag">Free</span>${g.vision ? `<span class="meta-tag">Vision</span>` : ""}`;
        return `<div class="offer"><div><strong>${esc(g.name)}</strong>${tags}<div class="small muted"><strong>${levelOf(g)}</strong>${g.context ? ` · remembers ${room(g.context)} tokens` : ""} · ${g.providers.length} provider${g.providers.length === 1 ? "" : "s"}</div><div class="bf-provs">${chips}</div></div></div>`;
      }).join("");
      const ready = ratings?.sources?.free_llm;
      return `<div class="stack"><h2>Add an API</h2>${tabs}
        <div class="row" style="flex-wrap:wrap"><input type="search" ${draftAttr("d-bf-find")} placeholder="glm deepseek gemini" aria-label="Find a free model" style="flex:1;min-width:140px"><select ${draftAttr("d-bf-sort")} aria-label="Sort by" style="width:auto;flex:none">${options([["both", "Sort: Swampnet avg"], ["coding", "Sort: Coding score"], ["score", "Sort: Intel score"], ["swe", "Sort: SWE-bench"], ["providers", "Sort: Most providers"], ["context", "Sort: Context"]], bfSort)}</select><select ${draftAttr("d-rateby")} aria-label="Rate by" style="width:auto;flex:none">${options([["both", "Rate: Both"], ["coding", "Rate: Coding"], ["intel", "Rate: Intel"]], rateBy())}</select><label class="check" style="white-space:nowrap"><input type="checkbox" ${draftAttr("d-bf-opencode")}${onlyOC ? " checked" : ""}> In OpenCode</label><label class="check" style="white-space:nowrap"><input type="checkbox" ${draftAttr("d-bf-nocard")}> No card only</label></div>
        <div class="offers">${ready ? (rows || "<p>Nothing matches.</p>") : "<p>Loading live free-tier directory from free-llm.com...</p>"}${list.length > 60 ? `<p class="small muted">${list.length - 60} more. Type a name to narrow it down.</p>` : ""}</div>
        ${credit}
        <div class="row dialog-foot">${S.openrouter ? '<button type="button" data-act="add-back">Back</button>' : ""}<button type="button" class="plain" data-act="api-refresh">Refresh data</button><button type="button" class="primary" data-act="next" style="margin-left:auto">Done</button></div></div>`;
    }

    if (apiTab === "connected") {
      if (!totalAdded) {
        return `<div class="stack"><h2>Connected providers</h2>${tabs}
          <p class="muted">No providers connected yet. Connect one to browse its models.</p>
          <div class="row dialog-foot">${S.openrouter ? '<button type="button" data-act="add-back">Back</button>' : ""}<button type="button" class="plain" data-act="next">Done</button><button type="button" class="primary" data-act="api-tab" data-tab="connect" style="margin-left:auto">Connect a provider</button></div></div>`;
      }
      const matchOffer = (short) => {
        if (!offers?.length) return null;
        const slug = short.toLowerCase().split("/").pop();
        return offers.find((m) => m.id.split("/").pop().split(":")[0].toLowerCase() === slug)
          || offers.find((m) => m.id.toLowerCase().includes(`/${slug}`) && !m.id.includes(":"));
      };
      const customFolds = customList.map((sc) => {
        const key = `conn-custom-${sc.slug}`;
        const isOpen = folded(key, false);
        const sFlSlug = sc.fl_slug || "";
        const sFl = sFlSlug ? ratings?.free_llm?.[sFlSlug] : null;
        const isUp = sFl?.status === "ok" || sFl?.status === "up";
        const statusDot = sFl?.status ? `<span class="status-dot ${isUp ? "ok" : sFl.status === "down" ? "down" : ""}" title="${esc(sFl.status === "ok" ? "Verified today" : sFl.status === "up" ? "Online today" : sFl.status)}"></span>` : "";
        const headTag = sFl?.category === "permanent" ? `<span class="free-tag">Free</span>` : sFl?.category === "trial_credit" ? `<span class="meta-tag">Trial credit</span>` : sFl?.category === "renewable" ? `<span class="free-tag">Free tier</span>` : `<span class="meta-tag">Custom</span>`;
        const limits = flLimits(sFl);
        const body = isOpen ? `<div class="stack" style="gap:8px">
          ${limits ? `<div class="small limits-line"><strong>Limits:</strong> ${esc(limits)}</div>` : ""}
          ${watchOutBox(sFlSlug)}
          ${customModelSection(sc, sFl)}
        </div>` : "";
        return `<details class="group-fold" data-fold="${key}"${isOpen ? " open" : ""}><summary><h3 class="team-group-head">${statusDot}${esc(sc.name)}${headTag}<span class="small muted group-count">${sc.has_key ? "key saved" : "no key"}</span></h3></summary>${body}</details>`;
      });
      const ocFolds = ocAdded.map(([id, n]) => {
        const key = `conn-oc-${id}`;
        const isOpen = folded(key, false);
        const p = apiProv(id), isPSub = !!p.sub;
        const pFlSlug = p.flSlug || "", pFl = pFlSlug ? ratings?.free_llm?.[pFlSlug] : null;
        const isUp = pFl?.status === "ok" || pFl?.status === "up";
        const statusDot = pFl?.status ? `<span class="status-dot ${isUp ? "ok" : pFl.status === "down" ? "down" : ""}" title="${esc(pFl.status === "ok" ? "Verified today" : pFl.status === "up" ? "Online today" : pFl.status)}"></span>` : "";
        const headTag = isPSub ? `<span class="meta-tag">Sub</span>` : provFreeTag(p) ? `<span class="free-tag">Free</span>` : "";
        let body = "";
        if (isOpen) {
          const st = ocModelsCache[id];
          if (!st) setTimeout(() => { if (open?.kind === "api" && apiTab === "connected" && !ocModelsCache[id]) loadOCProviderModels(id); }, 0);
          const limits = flLimits(pFl);
          const list = st?.models || [];
          const aFind = (drafts[`d-oc-find-${id}`] || "").toLowerCase().split(/\s+/).filter(Boolean);
          const aOnlyFree = !isPSub && !!drafts[`d-oc-free-${id}`];
          const aSort = drafts[`d-oc-sort-${id}`] ?? localStorage.apiSort ?? "both";
          const priceVal = (x) => x.meta.free ? 0 : x.meta.price_in != null && x.meta.price_out != null ? (3 * x.meta.price_in + x.meta.price_out) / 4 : 999;
          const entries = list.map((full) => {
            const short = full.startsWith(`${id}/`) ? full.slice(id.length + 1) : full;
            const meta = apiModelMeta(short, id);
            const r = ratingFor(short, p.scorePrefix || ""), om = matchOffer(short), swe = sweFor(short);
            const m = (r || om || swe) ? withMode({ score: om?.score ?? r?.score ?? null, coding_score: om?.coding_score ?? r?.coding_score ?? null, engineering_score: om?.engineering_score ?? r?.engineering_score ?? null, both_score: om?.both_score ?? r?.both_score ?? null, swe, strength: om?.strength ?? r?.strength ?? 3, context: meta.context || om?.context || r?.context || 0 }) : { score: null, coding_score: null, engineering_score: null, both_score: null, swe: null, strength: 3, context: meta.context };
            return { full, short, meta, m };
          }).filter((x) => (!aOnlyFree || x.meta.free) && aFind.every((w) => x.full.toLowerCase().includes(w)));
          if (aSort === "both") entries.sort((a, b) => (b.m.swamp_avg ?? -1) - (a.m.swamp_avg ?? -1) || (b.m.swe?.resolved ?? -1) - (a.m.swe?.resolved ?? -1) || a.short.localeCompare(b.short));
          else if (aSort === "coding") entries.sort((a, b) => (b.m.coding_score ?? -1) - (a.m.coding_score ?? -1) || (b.m.swamp_avg ?? -1) - (a.m.swamp_avg ?? -1) || a.short.localeCompare(b.short));
          else if (aSort === "score") entries.sort((a, b) => (b.m.score ?? -1) - (a.m.score ?? -1) || (b.m.swamp_avg ?? -1) - (a.m.swamp_avg ?? -1) || a.short.localeCompare(b.short));
          else if (aSort === "cost") entries.sort((a, b) => priceVal(a) - priceVal(b) || (b.m.swamp_avg ?? -1) - (a.m.swamp_avg ?? -1));
          else if (aSort === "context") entries.sort((a, b) => (b.m.context || 0) - (a.m.context || 0));
          else if (aSort === "name") entries.sort((a, b) => a.short.localeCompare(b.short));
          const rows = entries.slice(0, 60).map(({ full, short, meta, m }) => {
            const has = S.team.some((a) => a.model === full);
            const tags = `${meta.free ? `<span class="free-tag">Free</span>` : ""}${meta.vision ? `<span class="meta-tag">Vision</span>` : ""}`;
            const priceText = meta.isSub ? "Included in plan" : priceOf(meta);
            const parts = [`<strong>${levelOf(m)}</strong>`, priceText, m.context ? `remembers ${room(m.context)} tokens` : ""].filter(Boolean);
            return `<div class="offer"><div><strong>${esc(short)}</strong>${tags}<div class="small muted">${parts.join(" · ")}<br>${esc(full)}</div>${aaEffortLine(short)}</div>
              <button type="button" class="${has ? "btn-added" : "btn-add"}" data-act="api-add" data-target="${esc(id)}" data-model="${esc(full)}" data-strength="${m.strength || 3}" data-context="${m.context || ""}" data-cost="${meta.cost}">${has ? "Add another" : "Add"}</button></div>`;
          }).join("");
          body = `<div class="stack" style="gap:8px">
            <div class="row" style="justify-content:space-between;flex-wrap:wrap"><span class="small muted">${n} model${n === 1 ? "" : "s"} in OpenCode</span><div class="row"><button type="button" class="plain" data-act="oc-reload" data-target="${esc(id)}">Reload</button><button type="button" class="plain" data-act="copy-logout" data-target="${esc(id)}" title="Copy command to log out">Log out</button></div></div>
            ${limits ? `<div class="small limits-line"><strong>Limits:</strong> ${esc(limits)}</div>` : ""}
            ${watchOutBox(pFlSlug)}
            ${!st || st.loading ? `<p class="small muted">Loading models…</p>`
              : st.error ? `<p class="small late">${esc(st.error)}</p>`
              : list.length ? `<div class="row" style="flex-wrap:wrap"><input type="search" ${draftAttr(`d-oc-find-${id}`)} placeholder="Find a model" aria-label="Find a model" style="flex:1;min-width:130px"><select ${draftAttr(`d-oc-sort-${id}`)} aria-label="Sort by" style="width:auto;flex:none">${options([["", "Sort: Default"], ["both", "Sort: Swampnet avg"], ["coding", "Sort: Coding score"], ["score", "Sort: Intel score"], ...(isPSub ? [] : [["cost", "Sort: Cheapest"]]), ["context", "Sort: Context"], ["name", "Sort: Name"]], aSort)}</select>${isPSub ? "" : `<label class="check" style="white-space:nowrap"><input type="checkbox" ${draftAttr(`d-oc-free-${id}`)}> Only free</label>`}</div>
              <div class="offers">${rows || "<p>Nothing matches.</p>"}${entries.length > 60 ? `<p class="small muted">${entries.length - 60} more. Type a name to narrow it down.</p>` : ""}</div>`
              : `<p class="small muted">No models returned.</p>`}
          </div>`;
        }
        return `<details class="group-fold" data-fold="${key}" data-oc-fold="${esc(id)}"${isOpen ? " open" : ""}><summary><h3 class="team-group-head">${statusDot}${esc(p.account || id)}${headTag}<span class="small muted group-count">${n} model${n === 1 ? "" : "s"}</span></h3></summary>${body}</details>`;
      });
      return `<div class="stack"><h2>Connected providers</h2>${tabs}
        <div class="team-list">${[...customFolds, ...ocFolds].join("")}</div>
        ${credit}
        <div class="row dialog-foot">${S.openrouter ? '<button type="button" data-act="add-back">Back</button>' : ""}<button type="button" class="plain" data-act="api-refresh">Refresh data</button><button type="button" class="primary" data-act="next" style="margin-left:auto">Done</button></div></div>`;
    }

    const addable = API_PROVIDERS.filter((p) => !addedSet.has(p.id));
    const groups = [...new Set(addable.map((p) => p.group))];
    const provLabel = (p) => `${p.label}${provFreeTag(p) ? " — Free tier" : p.sub ? "" : " — BYOK"}`;
    const provSelect = `<select ${draftAttr("d-api-target")}>${groups.map((gr) => `<optgroup label="${esc(gr)}">${options(addable.filter((p) => p.group === gr).map((p) => [p.id, provLabel(p)]), target)}</optgroup>`).join("")}<optgroup label="Custom OpenAI-compatible API">${options([["custom:new", "+ New custom OpenAI-compatible API…"]], target)}</optgroup></select>`;
    if (isCustom) {
      const cName = drafts["d-custom-name"] ?? savedCustom?.name ?? fl?.name ?? "";
      const cUrl = drafts["d-custom-url"] ?? savedCustom?.base_url ?? fl?.openai_base_url ?? "";
      const isUp = fl?.status === "ok" || fl?.status === "up";
      const statusDot = fl?.status ? `<span class="status-dot ${isUp ? "ok" : fl.status === "down" ? "down" : ""}"></span><span class="small muted">${fl.status === "ok" ? "Verified today" : fl.status === "up" ? "Online today" : fl.status === "down" ? "Down today" : esc(fl.status)}</span>` : "";
      const limits = flLimits(fl);
      const keySite = fl?.website || "";
      const headTag = fl?.category === "permanent" ? `<span class="free-tag">Free</span>` : fl?.category === "trial_credit" ? `<span class="meta-tag">Trial credit</span>` : fl?.category === "renewable" ? `<span class="free-tag">Free tier</span>` : "";
      const hasInfo = !!(keySite || fl?.key_help_url || limits || flSlug);
      const infoCard = hasInfo ? `<div class="prov-card">
        <div class="step-head"><div class="row" style="gap:8px;flex-wrap:nowrap"><span class="step-num">1</span><span class="small muted step-label">Get your API key</span></div><div class="row">${statusDot}</div></div>
        <div class="row" style="justify-content:space-between"><div><strong>${esc(cName || "Custom OpenAI-compatible API")}</strong>${headTag}</div></div>
        ${limits ? `<div class="small limits-line"><strong>Limits:</strong> ${esc(limits)}</div>` : ""}
        ${watchOutBox(flSlug)}
        ${(keySite || fl?.key_help_url) ? `<div class="row">${keySite ? `<a class="btn outline-accent" href="${esc(keySite)}" target="_blank" rel="noopener">Open key page ↗</a>` : ""}${fl?.key_help_url ? `<a class="btn" href="${esc(fl.key_help_url)}" target="_blank" rel="noopener">Setup guide ↗</a>` : ""}</div>` : ""}</div>` : "";
      const editForm = `<div class="prov-card">${hasInfo ? `<div class="step-head"><div class="row" style="gap:8px;flex-wrap:nowrap"><span class="step-num">2</span><span class="small muted step-label">Enter provider details &amp; key</span></div></div>` : ""}
        <form data-form="custom-api" class="stack">
          <div class="two">${field("Name", `<input name="name" ${draftAttr("d-custom-name")} required value="${esc(cName)}" placeholder="UncensoredLabs">`)}
            ${field("Base URL", `<input name="base_url" ${draftAttr("d-custom-url")} required value="${esc(cUrl)}" placeholder="https://example.com/v1">`)}</div>
          ${field("API key", `<input type="password" name="key" ${draftAttr("d-custom-key")} autocomplete="off" placeholder="Paste your API key" required>`, "Stored locked with Windows DPAPI. Never written to OpenCode.")}
          <input type="hidden" name="slug" value="">
          <input type="hidden" name="fl_slug" value="${esc(flSlug)}">
          <div class="row"><button class="primary">Save provider</button></div>
        </form></div>`;
      return `<div class="stack"><h2>Add an API</h2>${tabs}
        ${field("Provider", provSelect)}
        ${infoCard}
        ${editForm}
        ${credit}
        <div class="row dialog-foot">${S.openrouter ? '<button type="button" data-act="add-back">Back</button>' : ""}<button type="button" class="plain" data-act="api-refresh">Refresh data</button><button type="button" class="plain" data-act="next" style="margin-left:auto">Done</button></div></div>`;
    }
    const isUp = fl?.status === "ok" || fl?.status === "up";
    const statusDot = fl?.status ? `<span class="status-dot ${isUp ? "ok" : fl.status === "down" ? "down" : ""}"></span><span class="small muted">${fl.status === "ok" ? "Verified today" : fl.status === "up" ? "Online today" : fl.status === "down" ? "Down today" : esc(fl.status)}</span>` : "";
    const badges = [isSub ? `<span class="meta-tag">Subscription</span>` : provFreeTag(prov) ? `<span class="free-tag">Free</span>` : "", fl?.category ? `<span class="meta-tag">${esc(flCatLabel(fl.category))}</span>` : "",
      !isSub && fl?.signup ? `<span class="meta-tag">${esc(flCardLabel(fl.signup))}</span>` : ""].filter(Boolean).join("");
    const limits = flLimits(fl);
    const infoCard = `<div class="prov-card">
      <div class="step-head"><div class="row" style="gap:8px;flex-wrap:nowrap"><span class="step-num">1</span><span class="small muted step-label">Get your API key</span></div><div class="row">${statusDot}</div></div>
      <div><strong>${esc(prov.label)}</strong>${badges}</div>
      ${limits ? `<div class="small limits-line"><strong>Limits:</strong> ${esc(limits)}</div>` : isSub ? `<div class="small muted">Uses your existing subscription quota.</div>` : ""}
      ${watchOutBox(prov.flSlug || "")}
      <div class="row"><a class="btn outline-accent" href="${esc(prov.keyUrl)}" target="_blank" rel="noopener">Open key page ↗</a>${fl?.key_help_url ? `<a class="btn" href="${esc(fl.key_help_url)}" target="_blank" rel="noopener">Setup guide ↗</a>` : ""}</div></div>`;
    const step2Card = `<div class="prov-card">
      <div class="row" style="gap:8px;flex-wrap:nowrap"><span class="step-num">2</span><span>Run this in ${S.windows ? "Command Prompt" : "a terminal"} and paste your <strong>${esc(prov.label)}</strong> key</span></div>
      <div class="cmd-box"><code title="${esc(cmd)}">${esc(shortCmd)}</code><button type="button" data-act="copy-api">Copy</button></div>
      <p class="small muted">Copies the full OpenCode command. OpenCode keeps the key — Swampnet never sees it (only needed for APIs or local models, not Claude Code, Antigravity or Codex).</p></div>`;
    return `<div class="stack"><h2>Add an API</h2>${tabs}
      ${field("Provider", provSelect)}
      ${infoCard}
      ${target === "openrouter" ? `<p class="small muted">Tip: Swampnet also has its built-in <strong>Models from OpenRouter</strong> button if you want Swampnet to track daily dollar limits automatically.</p>` : ""}
      ${step2Card}
      ${credit}
      <div class="row dialog-foot">${S.openrouter ? '<button type="button" data-act="add-back">Back</button>' : ""}<button type="button" class="primary" data-act="api-check" style="margin-left:auto"><span class="step-num step-num-on">3</span>I've signed in — Check models</button></div></div>`;
  },

  pasting: (id) => { const a = byId(id); return a && `<div class="stack"><h2>Paste this into ${who(a)}</h2><p>Open its app in the project folder, <code>${esc(S.project.folder)}</code>, and paste this in. ${POLLS} Swampnet no longer starts it in this project. The others stay as they are.</p>${inOpenCode(a) ? `<p class="small muted">${OPENCODE}</p>` : ""}
    <pre tabindex="0"><span>${esc(a.message)}</span></pre><div class="row"><button class="primary" data-act="copy-start" data-id="${id}">Copy start message</button><button class="plain" data-act="close">Close</button><button class="plain" data-act="self-start" data-id="${id}" style="margin-left:auto">Start it automatically again</button></div></div>`; },
  log: (id) => { const a = byId(id); return a && `<div class="stack"><h2>${who(a)}'s log</h2><p class="small muted">What its app printed since Swampnet last started it. New lines appear by themselves.${inOpenCode(a) && !a.machine ? ` To watch in OpenCode instead, open the folder <code>${esc(S.project.folder)}</code> there. Its conversations are called <strong>Swampnet ${esc(a.name)}</strong>.` : ""}</p>${S.auto.problems[id] ? `<div><button data-act="try-again" data-id="${id}">Try again</button></div>` : ""}
    <div class="log-view" tabindex="0">${renderLog(agentLog)}</div><div class="row"><button class="plain" data-act="close">Close</button></div></div>`; },

  openrouter: () => S.openrouter && (S.openrouter.on ? pickModel(S.openrouter) : `<form data-form="openrouter" class="stack"><h2>Models from OpenRouter</h2>
    <p>One key gives you many models. OpenCode runs them on this computer, so install that first.</p>
    <div class="row"><a class="btn" href="https://openrouter.ai/settings/keys" target="_blank" rel="noopener">Open the key page ↗</a></div>
    ${field("OpenRouter key", `<input type="password" name="key" ${draftAttr("d-orkey")} required autofocus autocomplete="off">`, "Make one on openrouter.ai under Keys, and give it a spending limit there. It is kept in Swampnet's own folder on this computer.")}
    <div class="row">${S.openrouter ? '<button type="button" data-act="add-back">Back</button>' : ""}<button type="button" class="plain" data-act="next">Skip</button><button class="primary" style="margin-left:auto">Save key</button></div></form>`),

  agent: (id) => { const a = byId(id); return a && `<form data-form="agent" data-id="${id}" class="stack"><h2>${who(a)}</h2>
    <div class="row">${itself(a) || (a.machine && !a.folder) ? "" : `<button type="button" data-act="copy-start" data-id="${id}">Copy start message</button><button type="button" data-act="copy-watch" data-id="${id}">Copy watcher command</button>`}${S.remote ? `<button type="button" data-act="copy-setup" data-id="${id}">Run it on another computer</button>` : ""}</div>
    ${a.machine && !a.folder ? `<div class="card call"><p><strong>Not set up yet.</strong> ${S.remote?.url && S.remote.agents ? `On the Linux or Mac computer, install the agent's app and sign in with the account it should use. Then press <strong>Run it on another computer</strong> and paste the command into a terminal there.${a.setup !== a.badge ? " Once is enough for all your projects." : ""}` : 'First let other computers in: <button type="button" data-act="remote">Open from other devices...</button> and tick "Let agents on other computers join".'}</p></div>` : a.machine ? `<p>Set up on <strong>${esc(a.machine)}</strong>, in <code>${esc(a.folder)}</code>. These messages are for that computer.</p>` : ""}
    ${a.machine ? field("Project folder there", `<input name="there" ${draftAttr("d-there")} value="${esc(a.want_folder || "")}" placeholder="${esc(a.folder || "Swampnet makes one")}">`, THERE + (a.setup === a.badge ? " After a change, run the setup command there again." : "")) + leftOut() : ""}
    <p class="small muted">${a.machine && !a.folder ? "" : itself(a) ? "Swampnet starts this one itself, so there's nothing to copy." : a.machine && a.wake === "watcher" ? "It starts by itself while its setup command is running there. After a restart of that computer, run the same command again." : "Paste the start message into the agent's app. " + POLLS + " Or run the watcher command in a terminal, and it opens the agent only when there is work. For Goose, change the word opencode to goose."}</p>
    ${!itself(a) && a.wake === "self" && inOpenCode(a) ? `<p class="small muted">${OPENCODE}</p>` : ""}
    ${a.wake === "self" && LESS_ASKING[a.family] ? `<p class="small muted"><strong>If it keeps asking for permission:</strong> ${LESS_ASKING[a.family]} It then runs what it judges safe and still asks about risky steps.</p>` : ""}
    ${agentFields(a, S.project.auto)}<p class="small muted">Only for this project. To change it for all of them, press Team at the top.</p><div class="row dialog-foot"><button class="primary">Save</button><button type="button" class="plain" data-act="close">Close</button>${a.aside || !a.joined_at ? "" : `<button type="button" class="plain" data-act="set-aside" data-id="${id}" title="Nobody waits for it and it gets no work, until you press Try again" style="margin-left:auto">Set aside</button>`}<button type="button" class="plain danger" data-act="remove-agent" data-id="${id}"${a.aside || !a.joined_at ? ' style="margin-left:auto"' : ""}>Remove</button></div></form>`; },

  "add-task": () => `<form data-form="add-task" class="stack"><h2>Add a task</h2>${field("Title", `<input name="title" ${draftAttr("d-title")} required autofocus>`)}
    ${field("What to do", `<textarea name="details" ${draftAttr("d-details")} rows="4" required></textarea>`)}
    ${field("Files it may change", `<input name="files" ${draftAttr("d-files")} placeholder="Leave empty to let the agent work it out">`, "Or name them, separated by commas, like src/app.py, tests/**.")}
    <div class="two">${field("Difficulty", `<select name="difficulty" ${draftAttr("d-diff")}>${options([["", "Let the agent judge"], ["basic", "Basic"], ["easy", "Easy"], ["medium", "Medium"], ["hard", "Hard"], ["very_hard", "Very hard"], ["extreme", "Extreme"]], "")}</select>`)}
    ${field("Who", `<select name="owner_id" ${draftAttr("d-owner")}>${options([["", "Let Swampnet choose"], ...S.agents.map((a) => [a.id, a.name])])}</select>`)}</div>
    ${abilities().length ? field("Needs someone who can", `<select name="needs" ${draftAttr("d-needs")}>${options([["", "Anyone can do it"], ...abilities().map((x) => [x, x[0].toUpperCase() + x.slice(1)])])}</select>`) : ""}
    <label class="check"><input type="checkbox" name="risky" ${draftAttr("d-risky")}> A mistake here would be costly, so use a strong reviewer</label>${closeRow('<button class="primary">Add task</button>')}</form>`,

  task: (id) => {
    const t = S.tasks.find((t) => t.id === id); if (!t) return null;
    const owner = byId(t.owner_id), can = ["planned", "todo", "doing", "changes", "stuck", "refused"].includes(t.status) && !t.recheck, declined = t.status === "stuck" && t.refusals?.length > 0, judge = ["review", "stuck"].includes(t.status) && !declined;
    const diff = t.diff && t.diff.split("\n").slice(0, 3000).map((l) => `<span class="${/^(---|\+\+\+|@@)/.test(l) ? "h" : l[0] === "+" ? "a" : l[0] === "-" ? "d" : ""}">${esc(l) || " "}</span>`).join("");
    return `<div class="stack"><h2>${t.num}. ${esc(t.title)}</h2>
      <p class="muted">${t.blocked ? `${t.blocked[0].toUpperCase()}${esc(t.blocked.slice(1))}` : t.recheck && t.status === "review" ? "Being checked again" : STATES[t.status][0] || "Proposed"}, ${t.guess ? "difficulty not judged yet" : t.difficulty}${t.risky ? ", risky" : ""}${t.after.length ? `, after task ${t.after.join(", ")}` : ""}</p>
      ${t.needs.length ? `<p class="small muted">Needs someone who can ${esc(t.needs.join(" and "))}.${t.simple ? " That didn't work, so this is a simple version." : owner && !t.needs.every((n) => owner.can.some((c) => c.toLowerCase() === n.toLowerCase())) ? ` ${esc(owner.name)} can't, so it makes a simple version.` : ""}</p>` : ""}
      ${t.status === "stuck" ? `<div class="card call"><strong>Why it needs you</strong><p class="text">${esc(t.note)}</p>${declined ? `<p>Give it to someone else:</p><div class="row">${S.agents.filter((a) => a.id !== t.owner_id && !t.refusals.some((r) => r.name === a.name)).map((a) => `<button data-act="hand" data-id="${id}" data-agent="${a.id}">${esc(a.name)}</button>`).join("") || '<span class="muted">No other agent is left.</span>'}</div>` : ""}</div>` : ""}
      ${t.status === "refused" ? `<div class="card"><strong>Declined</strong><p class="text">${esc(t.note)}</p><p class="small muted">${who(byId(t.asked_id))} is asked whether it can take it, or whether you should look first.</p></div>` : ""}
      ${declined ? `<label class="field"><span>Or change what it asks</span><textarea ${draftAttr("d-ask-text")} rows="5">${esc(t.details)}</textarea></label><div><button data-act="edit-task" data-id="${id}">Save, and let ${esc(owner?.name)} try again</button></div>` : `<p class="text">${esc(t.details)}</p>`}
      <div><h3>Files it may change</h3><p>${t.files.map((f) => `<code>${esc(f)}</code>`).join(", ") || "Its agent works that out first."}</p></div>
      <div><h3>Done by</h3>${can ? `<select data-task-owner="${id}" id="owner-${id}" aria-label="Done by">${owner ? "" : '<option value="">Pick an agent</option>'}${options(S.agents.map((a) => [a.id, a.name]), t.owner_id)}</select>` : `<p>${who(owner)}</p>`}${t.why ? `<p class="small muted">Why: ${esc(t.why)}</p>` : ""}</div>
      ${t.sent_at ? `<div><h3>What it ran on</h3><p>${ranOn(t.did_model, t.did_by, t.did_effort, t.did_effort_by) || "It didn't say."}${t.did_by === "you" ? ' <span class="small muted">Corrected by you.</span>' : ""}</p>
        <details><summary>Correct the model</summary><div class="row"><input id="ran-${id}" data-draft="d-ran" aria-label="The model that did it" placeholder="Opus 5.6"><button data-act="ran-model" data-id="${id}">Save</button></div></details></div>` : ""}
      ${t.sent_at || t.helpers.length ? `<div><h3>Helpers</h3>${t.helpers.length ? `<ul>${t.helpers.map((h) => `<li>${ranOn(h.model, h.seen ? "app" : "", h.effort, "") || "Unknown model"}: ${esc(h.job || "its job is not known")}<div class="small muted">${h.told ? h.seen ? "Its app confirms this." : `${esc(h.agent)} said this.` : `${esc(h.agent)} didn't say so. Its app showed it.`}</div></li>`).join("")}</ul>` : '<p class="muted">None were reported.</p>'}</div>` : ""}
      ${t.status === "review" ? `<div><h3>Checked by</h3><select data-task-reviewer="${id}" id="reviewer-${id}" aria-label="Checked by">${t.reviewer_id ? "" : '<option value="">Nobody yet</option>'}${options(S.agents.filter((a) => a.id !== t.owner_id).map((a) => [a.id, a.name]), t.reviewer_id)}</select>${t.review_why ? `<p class="small muted">Why: ${esc(t.review_why)}</p>` : ""}${t.check_why ? `<p class="small muted">Checked straight away because ${esc(t.check_why)}.</p>` : ""}</div>` : ""}
      ${t.status === "done" ? `<p class="small muted">${t.fix_num ? `Task ${t.fix_num} ${S.tasks.find((x) => x.num === t.fix_num)?.status === "done" ? "corrected" : "corrects"} this one.` : t.checked ? "" : "Another agent will check it in the next review."}</p>` : ""}
      ${t.recheck ? `<p class="text">${esc(t.recheck.why)}</p>` : ""}${t.since ? `<div><h3>Changed since it was handed in</h3><p class="text">${esc(t.since)}</p></div>` : ""}
      ${t.progress && t.status !== "done" ? `<div><h3>Progress</h3><p class="text">${esc(t.progress)} <span class="muted small">${ago(t.progress_at)}</span></p></div>` : ""}
      ${["doing", "changes"].includes(t.status) && owner ? `<div><button data-act="ask-update" data-id="${id}">Ask ${esc(owner.name)} for an update</button></div>` : ""}
      ${t.status === "changes" && t.note ? `<div><h3>What came back</h3><p class="text">${esc(t.note)}</p></div>` : ""}
      ${t.summary ? `<div><h3>What was done</h3><p class="text">${esc(t.summary)}</p></div>` : ""}
      ${t.tests ? `<div><h3>Tests ${t.tests_ok ? "passed" : "failed"}</h3><pre><span>${esc(t.tests)}</span></pre></div>` : ""}
      ${t.strays.length ? `<div><h3>Also changed, outside this task</h3><p class="text">${esc(t.strays.join(", "))}</p></div>` : ""}${diff ? `<div><h3>Changes</h3><pre tabindex="0">${diff}</pre></div>` : ""}
      ${judge ? `<div class="stack"><label class="field"><span>Your note</span><textarea ${draftAttr("d-note")} rows="2" placeholder="Needed if you send it back"></textarea></label><div class="row"><button class="primary" data-act="approve" data-id="${id}">Approve</button><button data-act="back" data-id="${id}">Send back</button></div></div>` : ""}
      ${t.status === "done" ? `<details data-fold="again"${folded("again", false) ? " open" : ""}><summary>Check again</summary><div class="stack"><p class="small muted">Tasks that build on this one wait until the check is finished. A mistake becomes a new task, and its agent then says which later tasks it affects.</p>
        <textarea ${draftAttr("d-look")} rows="2" aria-label="What to look at" placeholder="Optional: what to look at"></textarea>
        <div class="row"><select ${draftAttr("d-again")} aria-label="Who checks it">${options([["", "Let Swampnet choose"], ...S.agents.filter((a) => a.joined_at && a.id !== t.owner_id).map((a) => [a.id, a.name])])}</select><button data-act="recheck" data-id="${id}">Check again</button></div></div></details>` : ""}
      ${undoing && undoing.id === id ? `<div class="card call"><h3>Some files can't simply be put back</h3>
        ${undoing.later.map((x) => `<p><code>${esc(x.path)}</code> was changed again ${x.tasks.length ? `by task ${x.tasks.join(", ")}` : "outside Swampnet's tasks"}.</p>`).join("")}
        ${undoing.lost.length ? `<p>There was no room to save these before the task, so they stay as they are: ${undoing.lost.map((x) => `<code>${esc(x)}</code>`).join(", ")}</p>` : ""}
        <div class="row">${undoing.ready ? `<button data-act="undo" data-id="${id}" data-mode="safe">Undo only the other ${plural(undoing.ready, "file")}</button>` : ""}${undoing.later.length ? `<button class="danger" data-act="undo" data-id="${id}" data-mode="all">Undo all, and lose the later changes too</button>` : ""}</div></div>`
        : t.saved && ["done", "review", "stuck", "doing", "changes"].includes(t.status) ? `<div><button data-act="undo" data-id="${id}">Undo this task</button><p class="small muted">Puts back ${t.status === "done" ? plural(t.saved, "file") : "its files"} as they were before the task. Nothing else changes, and you can put the changes back.</p></div>` : ""}
      ${t.status === "undone" ? `<div class="stack"><label class="field"><span>Your note</span><textarea ${draftAttr("d-note")} rows="2" placeholder="Optional: what to do differently"></textarea></label><div class="row"><button data-act="again" data-id="${id}">Have it done again</button>${t.saved ? `<button data-act="redo" data-id="${id}">Put the changes back</button>` : ""}</div></div>` : ""}
      <div class="row dialog-foot"><button class="plain" data-act="close">Close</button>${!["done", "undone"].includes(t.status) && !t.recheck ? `<button class="plain danger" data-act="drop" data-id="${id}" style="margin-left:auto">Drop this task</button>` : ""}</div></div>`;
  },
};
function drawDialog() {
  const html = DIALOGS[open.kind](open.id);
  if (!html) return close();
  const box = open.kind === "log" ? logBox() : null;
  const list = () => $("dialog-body").querySelector(".app-models"), listAt = list()?.scrollTop || 0;
  const at = box?.scrollTop || 0, end = !box || at + box.clientHeight > box.scrollHeight - 30;
  if (put($("dialog-body"), html) && open.kind === "log" && box) {
    const now = logBox();
    if (now) now.scrollTop = end ? now.scrollHeight : at;
  }
  if (list()) list().scrollTop = listAt;
}
$("dialog").addEventListener("close", () => {
  open = null; next = [];
  if (S?.setup) { S.setup = false; send("setup_done"); }
});
$("dialog").addEventListener("mousedown", (e) => { if (e.target === $("dialog") && !$("dialog").querySelector("form")) close(); });

/* ---- what buttons do ---- */

const startText = (a) => (a.wake === "watcher" ? copy(a.watch, `Copied. Run it in a terminal to watch for ${a.name}'s work.`) : copy(a.message, `Copied. Paste it into ${a.name}.`));
const ACTS = {
  tab: (id) => { tab = id; draw(); },
  close: () => { next = []; close(); },
  next: () => { const k = next.shift(); if (k) ACTS[k](); else close(); },
  "project-menu": (id, b) => { const r = b.getBoundingClientRect(); projectMenu(+id, r.left, r.bottom + 4); },
  planners: () => show("planners"),
  "planners-auto": async () => { if (await send("update_project", { project: current, planners: [] })) close(); },
  "project-settings": async (id) => {
    $("menu").hidePopover();
    const pid = +id;
    if (pid !== current) { tab = "project"; choose(pid); await heard(() => S.project?.id === pid); }
    if (S.project?.id === pid) show("project-settings");
  },
  rename: (id) => { $("menu").hidePopover(); show("rename", +id); },
  archive: async (id) => {
    $("menu").hidePopover();
    const p = S.projects.find((x) => x.id === +id), on = !p.archived;
    if (!await send("archive_project", { project: p.id, on })) return;
    toast(on ? `${p.name} is archived, and nobody works on it. You find it under Archived.` : `${p.name} is back. Press Resume to carry on.`);
    if (on && current === p.id) { await heard(() => S.projects.find((x) => x.id === p.id)?.archived); const next = S.projects.find((x) => !x.archived); if (next) choose(next.id); }
    if (!on) choose(p.id);
  },
  "delete-project": async (id) => { $("menu").hidePopover(); deleting = await send("about_project", { project: +id }); if (deleting) show("delete-project", +id); },
  "new-project": () => {
    if (!S.team.length) { next = ["new-project"]; return ACTS.setup(); }
    show("new-project");
    if (stash) { Object.assign(drafts, stash); stash = null; $("dialog-body")._html = null; drawDialog(); }
  },
  "change-team": () => { stash = Object.fromEntries(Object.entries(drafts).filter(([k]) => k.startsWith("d-"))); next = ["new-project"]; show("team"); },
  setup: () => { next = next.filter((k) => k === "new-project"); show("setup"); if (S.openrouter) lookLocal(); },
  "any-command": () => show("any-command"),
  "any-choose": async (id) => {
    const aside = S.agents.some((a) => a.aside && !a.denied && limited().includes(a));
    if (!await send("set_option", { name: "any_command", on: id === "yes" })) return;
    toast(id !== "yes" ? "They only edit files." : `They may run any command from their next start.${aside ? " Press Try again for an agent that was set aside." : ""}`);
    ACTS.next();
  },
  /* A step of the setup, only for someone who just added Antigravity and lets Swampnet start it. */
  "setup-commands": async () => {
    const mine = () => S.team.filter((m) => m.family === "gemini" && !m.machine && m.watch === "antigravity");
    await heard(() => mine().length, 15);
    if (!S.any_asked && mine().some((m) => m.wake !== "self")) show("any-command"); else ACTS.next();
  },
  team: () => { next = next.filter((k) => k !== "team"); show("team"); }, pick: () => show("pick"), mate: (id, b) => { mateBack = b?.dataset.back || "team"; show("mate", +id); needOffers(mate(+id)); if (mate(+id)?.runs_on === "launchpad" && !local && S.openrouter) lookLocal(); },
  "add-mate": (id) => { next = [id || "team", ...next]; addStep = S.openrouter ? "pick" : "app"; show("add-agent"); applyAppPreset("claude"); drawDialog(); },
  "use-strength": (want, b) => {
    if (b.dataset.drop) delete drafts[b.dataset.drop]; else { drafts["d-strength"] = want; drafts["d-strength-auto"] = true; }
    $("dialog-body")._html = null; drawDialog();
  },
  "add-app-step": () => { addStep = "app"; applyAppPreset(addApp); drawDialog(); },
  "add-back": () => { addStep = S.openrouter ? "pick" : "app"; show("add-agent"); },
  "add-preset": (id) => { applyAppPreset(id); drawDialog(); },
  "add-look": () => { delete appModels[addApp]; drawDialog(); loadAppModels(addApp); },
  ...Object.fromEntries(["claude", "gemini", "gpt"].map((k) => [`models-${k}`, () => { addStep = "app"; show("add-agent"); applyAppPreset(k); drafts["d-wake"] = "watcher"; drawDialog(); }])),
  "pick-one": async (id) => { const m = mate(+id); if (await send("pick", { project: current, members: [m.id], folders: { [id]: drafts[`d-there-${id}`] || "" } })) toast(`${m.name} is on this project.`); },
  "remove-mate": (id, b) => twice(b, "Press again to remove", async () => { if (await send("remove_agent", { id: +id })) show("team"); }),
  settings: () => { settingsTab = "team"; show("settings"); }, "add-agent": () => { next = ["team"]; addStep = S.openrouter ? "pick" : "app"; show("add-agent"); applyAppPreset("claude"); drawDialog(); }, "add-task": () => show("add-task"),
  remote: async () => { const r = await send("remote_choices"); if (!r) return; if (!r.addresses.length) return toast("This computer isn't on a network right now."); addresses = r.addresses; show("remote"); },
  model: async (id) => { models = await send("model_choices", { agent: +id }); if (models) show("model", +id); },
  "model-save": async (_, b) => { if (await send("model_save", { ...modelFields(b.form), agent: +b.form.dataset.id })) { toast("Saved."); close(); } },
  "model-stop": async () => { if (await send("model_stop")) { toast("Model stopped."); close(); } },
  local: () => { show("local"); if (!local) lookLocal(); if (!ocProviders) loadOCProviders(); if (!ratings) loadRatings(); },
  "local-look": async () => {
    if (lookingLocal) return;
    lookingLocal = true; drawDialog();
    try { await Promise.all([lookLocal(), loadOCProviders(true)]); }
    finally { lookingLocal = false; if (open?.kind === "local") drawDialog(); }
  },
  "local-add": async (_, b) => { const r = await send("local_add", { project: 0, ...b.dataset, context: +(drafts["d-context"] || 65536),
    ...(b.dataset.card ? { profile: $(`d-preset-${b.dataset.card}`)?.value || b.dataset.profile, strength: +$(`d-strong-${b.dataset.card}`)?.value || +b.dataset.strength || 0 } : {}) }); if (r) toast(`${r.name} is on your team.`); },
  "local-forget": async (id) => { const r = await send("local_forget", { address: id }); if (r) { local = r; drawDialog(); } },
  api: () => {
    apiState = null;
    const hasAny = (S.custom_apis?.length || 0) + Object.keys(ocProviders || {}).filter((id) => !isLocalOC(id)).length > 0;
    apiTab = hasAny ? "connected" : "connect";
    show("api");
    if (!local) lookLocal();
    if (!ratings) loadRatings();
    loadOCProviders();
  },
  "api-tab": (_, b) => {
    apiTab = b.dataset.tab || "connected";
    const curTarget = String(drafts["d-api-target"] || "");
    if (apiTab === "connect" && (ocProviders?.[curTarget] || (curTarget.startsWith("custom:") && curTarget !== "custom:new"))) delete drafts["d-api-target"];
    if (!ratings) loadRatings();
    if (apiTab === "value" && S.openrouter?.on && !offers?.length) loadOffers();
    drawDialog();
  },
  "oc-reload": (_, b) => { if (b.dataset.target) loadOCProviderModels(b.dataset.target, true); },
  "api-pick": (_, b) => {
    const t = b.dataset.target || "zai";
    if (isLocalOC(t)) return ACTS.local();
    drafts["d-api-target"] = t;
    delete drafts["d-api-account"];
    apiState = null;
    const isConn = t.startsWith("custom:") ? (S.custom_apis || []).some((x) => `custom:${x.slug}` === t) : !!ocProviders?.[t];
    apiTab = isConn ? "connected" : "connect";
    if (isConn) {
      localStorage[`fold-conn-${t.startsWith("custom:") ? `custom-${t.slice(7)}` : `oc-${t}`}`] = "1";
      if (!t.startsWith("custom:")) loadOCProviderModels(t);
    }
    drawDialog();
  },
  "custom-pick": (_, b) => {
    const flSlug = b.dataset.fl || "", fl = flSlug ? ratings?.free_llm?.[flSlug] : null;
    const existing = (S.custom_apis || []).find((x) => x.fl_slug === flSlug || x.slug === customSlugOf(flSlug));
    for (const k of ["d-custom-name", "d-custom-url", "d-custom-key", "d-custom-fl", "d-custom-model", "d-custom-find"]) delete drafts[k];
    drafts["d-api-target"] = existing ? `custom:${existing.slug}` : "custom:new";
    drafts["d-custom-fl"] = flSlug;
    if (!existing && fl) { drafts["d-custom-name"] = fl.name || flSlug; drafts["d-custom-url"] = fl.openai_base_url || ""; }
    apiState = null;
    apiTab = existing ? "connected" : "connect";
    if (existing) localStorage[`fold-conn-custom-${existing.slug}`] = "1";
    drawDialog();
    if (flSlug) loadWatchOut(flSlug);
  },
  "custom-remove": (_, b) => twice(b, "Press again to remove", async () => {
    const slug = b.dataset.slug;
    const r = await send("custom_remove", { slug });
    if (r) {
      S.custom_apis = r.providers;
      delete drafts["d-api-target"];
      for (const k of ["d-custom-name", "d-custom-url", "d-custom-key", "d-custom-fl", `d-custom-name-${slug}`, `d-custom-url-${slug}`, `d-custom-key-${slug}`, `d-custom-model-${slug}`, `d-custom-find-${slug}`]) delete drafts[k];
      delete localStorage[`fold-conn-custom-${slug}`];
      toast("Custom provider removed.");
      drawDialog();
    }
  }),
  "custom-add": async (_, b) => {
    const r = await send("custom_add", { project: 0, slug: b.dataset.slug, model: b.dataset.model, strength: +b.dataset.strength || 3, context: +b.dataset.context || 0, cost: b.dataset.cost || "free" });
    if (r) { toast(`${r.name} is on your team.`); drawDialog(); }
  },
  "copy-api": () => copy(ocCmd("login", drafts["d-api-target"] || "zai"), "Command copied."),
  "copy-logout": (_, b) => copy(ocCmd("logout", b.dataset.target || drafts["d-api-target"] || "zai"), `Log out command copied. Run it in ${S.windows ? "Command Prompt" : "a terminal"}.`),
  "api-back": () => { apiState = null; drawDialog(); },
  "api-check": async () => {
    const target = drafts["d-api-target"] || "zai";
    apiState = { checking: true, target }; drawDialog();
    if (!ratings) loadRatings();
    if (S.openrouter?.on && !offers?.length) loadOffers();
    const r = await send("opencode_models", { prefix: `${target}/` });
    if (r?.providers) ocProviders = r.providers;
    if (r) ocModelsCache[target] = { loading: false, models: r.models || [], error: r.error || "" };
    apiState = r ? { ...r, target } : { found: false, models: [], target, error: "Could not check OpenCode's models." };
    if (r?.models?.length) apiTab = "connected";
    drawDialog();
  },
  "api-refresh": async () => { toast("Refreshing model data..."); await loadRatings(true); toast("Model data updated."); },
  "api-add": async (_, b) => {
    const target = b.dataset.target || drafts["d-api-target"] || "zai", prov = apiProv(target);
    const full = b.dataset.model, short = full.startsWith(`${target}/`) ? full.slice(target.length + 1) : full;
    const base = short.toLowerCase().split("/").pop().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || target;
    const name = [base, ...Array.from({ length: 98 }, (_, i) => `${base}-${i + 2}`)].find((n) => !S.team.some((a) => a.name === n));
    const cost = b.dataset.cost || apiModelMeta(short, target).cost;
    const strength = +b.dataset.strength || 3, context = +b.dataset.context || 0;
    const r = await send("add_agent", { project: 0, name, family: guessFamily(full), model: full, account: isLocalOC(target) ? "" : prov.account, wake: "watcher", strength, cost, ...(context ? { context } : {}) });
    if (r) { toast(`${r.name} is on your team.`); drawDialog(); }
  },
  hide: (keys) => { localStorage.hidden = JSON.stringify([...hidden(), ...keys.split(" ")]); draw(); },
  updates: () => { settingsTab = "updates"; show("settings"); },
  "update-check": () => send("update_check"), "update-start": () => send("update_start"), "update-go": () => send("update_go"),
  "update-cancel": () => send("update_cancel"), "update-seen": () => send("update_seen"),
  "update-hide": () => { localStorage.hideUpdate = S.update.new.version; draw(); },
  "dismiss-updated": () => { sessionStorage.hideUpdated = "1"; draw(); },
  dismiss: (id) => { localStorage[`hide-${id}`] = S.auto.problems[id]; draw(); },
  undismiss: (id) => { delete localStorage[`hide-${id}`]; draw(); },
  "paste-instead": async (id) => { if (await send("set_wake", { id: +id, wake: "self" })) { await heard(() => byId(+id)?.wake === "self"); show("pasting", +id); } },
  "try-again": async (id) => { delete localStorage[`hide-${id}`]; if (await send("try_again", { id: +id })) toast("Trying again."); },
  "hung-retry": async (id) => { if (await send("restart_agent", { id: +id })) toast("Restarting watcher..."); },
  "hung-pass": async (id) => { if (await send("task", { id: +id, do: "pass" })) toast("Task passed on."); },
  "copy-install": (id) => copy(S.auto.missing?.[id].command, `${S.auto.missing?.[id].sign_in ? "Sign-in" : "Install"} command copied. Paste it into ${S.auto.missing?.[id].shell}.`),
  "ran-model": async (id) => { if (await send("task", { id: +id, do: "model", model: $(`ran-${id}`).value })) { delete drafts["d-ran"]; drawDialog(); } },
  "right-number": (id, b) => { const a = S.accounts.find((a) => a.id === +id); send("update_account", { id: +id, [b.dataset.field]: a[b.dataset.field] }); },
  "agent-log": async (id) => { const r = await send("agent_log", { id: +id }); if (r) { logOpen.clear(); agentLog = r.log; show("log", +id); logEnd(); } },
  openrouter: async () => { show("openrouter"); if (!ratings) loadRatings(); if (S.openrouter.on) loadOffers(); },
  "openrouter-add": async (id, b) => { const r = await send("openrouter_add", { project: 0, model: id, effort: b.dataset.effort, strength: +b.dataset.strength || 0 }); if (r) toast(`${r.name} is on your team.`); },
  "openrouter-forget": (_, b) => twice(b, "Press again to remove", async () => { if (await send("openrouter_key", { key: "" })) { offers = null; close(); toast("The key is gone from Swampnet."); } }),
  "aa-save": async () => { const key = ($("d-aakey")?.value ?? drafts["d-aakey"] ?? "").trim(); if (!key) return toast("Paste an API key first."); const r = await send("aa_key", { key }); if (r) { delete drafts["d-aakey"]; ratings = { ...ratings, ...r }; toast("Artificial Analysis key saved."); drawDialog(); } },
  "aa-forget": (_, b) => twice(b, "Press again to remove", async () => { const r = await send("aa_key", { key: "" }); if (r) { ratings = { ...ratings, ...r }; toast("Artificial Analysis key removed."); drawDialog(); } }),
  "get-window": () => send("get_window"),
  "open-window": () => send("open_window"),
  "use-browser": () => send("use_browser"),
  "win-min": () => window.pywebview?.api?.minimize?.(),
  "win-max": async () => { if (!window.pywebview?.api?.toggle_maximize) return; winMaxed = !!(await window.pywebview.api.toggle_maximize()); drawTop(); },
  "win-close": () => window.pywebview?.api?.close?.(),
  "remote-off": async () => { if (await send("set_remote", { on: false })) { toast("Other devices can no longer connect."); close(); } },
  agent: (id) => { show("agent", +id); needOffers(byId(+id)); }, task: (id) => show("task", +id),
  copy: (id) => startText(byId(+id)),
  "open-watcher": async (id) => { const r = await send("open_watcher", { id: +id }); if (r) toast(r.said); },
  "close-watcher": async (id) => { if (await send("close_watcher", { id: +id })) toast(`${byId(+id).name}'s watcher is stopped.`); },
  windows: () => send("show_windows", { ids: S.auto.shown.length ? S.auto.shown : S.auto.running, on: !S.auto.shown.length }),
  "copy-start": (id) => copy(byId(+id).message, "Start message copied."),
  "copy-watch": (id) => copy(byId(+id).watch, "Watcher command copied."),
  "copy-setup": (id) => {
    const m = mate(+id), a = m || byId(+id), r = S.remote, app = m ? m.watch : a.watch.split(" ").pop();
    if (!r.url || !r.agent_key) return toast('First turn on "Let agents on other computers join" in Settings, under Open from other devices.');
    const url = r.url.replace(/\/$/, ""), dir = "~/.swampnet-remote";
    copy(`mkdir -p ${dir} && curl -fsS -H "X-Swampnet-Agent: ${r.agent_key}" ${url}/client -o ${dir}/swamp.py && python3 ${dir}/swamp.py connect ${url} ${r.agent_key} ${m ? a.badge : a.setup}${a.wake === "watcher" ? ` --watch ${app}` : ""}`,
      `Copied. Run it in a terminal on the Linux or Mac computer where ${a.name} will work.`);
  },
  "copy-shared": () => copy(S.project.shared_message, "Copied. Paste the same message into every app."),
  pause: () => send("pause", { project: current, paused: !S.project.paused }),
  "pause-one": () => show("pause"),
  release: () => send("release", { project: current }),
  "send-now": async (to) => { const r = await send("send_now", { project: current, to }); if (r) toast(r.said); },
  "pause-for": (to) => to === "all" ? send("pause", { project: current, paused: true, one: true }) : send("hold", { project: current, agents: [S.agents.find((a) => a.name === to).id] }),
  skip: () => send("skip_wait", { project: current }),
  side: () => { side = !side; localStorage.side = side ? "1" : "0"; draw(); },
  choose: (id) => { tab = "project"; if (innerWidth <= 1080) side = false; choose(+id); draw(); },
  "fold-projects": () => { localStorage["fold-projects"] = folded("projects") ? "0" : "1"; draw(); },
  "fold-agents": () => { localStorage["fold-agents"] = folded("agents") ? "0" : "1"; draw(); },
  "settings-tab": (id) => { settingsTab = id; if (id === "scores" && !ratings) loadRatings(); drawDialog(); },
  "set-theme": (id) => { localStorage.theme = id; applyTheme(); drawDialog(); },
  "set-mode": (id) => { localStorage.colorMode = id; applyTheme(); drawDialog(); },
  "set-accents": (id) => { localStorage.accentMode = id; applyTheme(); drawDialog(); },
  mode: (id, b) => {
    const auto = !!id, go = async () => { if (auto !== !!S.project.auto && await send("update_project", { project: current, auto })) toast(auto ? "Swampnet starts the agents now." : "You start the agents yourself now."); };
    return !auto && S.agents.some((a) => itself(a) && a.state === "working") ? twice(b, "Ends running agents. Sure?", go) : go();
  },
  "self-start": async (id) => { if (await send("set_wake", { id: +id, wake: "watcher" })) { if ($("dialog").open) close(); toast(`Swampnet starts ${byId(+id).name} from now on.`); } },
  "self-start-all": async () => {
    for (const a of S.agents.filter((a) => !a.machine && a.wake === "self")) if (!await send("set_wake", { id: a.id, wake: "watcher" })) return;
    toast("Swampnet starts all of them from now on.");
  },
  "plan-ok": () => send("decide_plan", { project: current, ok: true }),
  "plan-back": async () => { if (await send("decide_plan", { project: current, ok: false, note: drafts["plan-note"] || "" })) delete drafts["plan-note"]; },
  "q-ok": async (id) => { if (await send("question", { id: +id, ok: true, note: drafts[`q-${id}`] || "" })) delete drafts[`q-${id}`]; },
  "q-answer": async (id) => { if (await send("question", { id: +id, ok: false, note: drafts[`q-${id}`] || "" })) delete drafts[`q-${id}`]; },
  browse: async (id) => { const r = await send("pick_folder"); if (r && r.folder) { drafts[id] = r.folder; if ($(id)) $(id).value = r.folder; } },
  "save-rules": async () => { if (await send("update_project", { project: current, rules: $("plan-rules").value })) { delete drafts["plan-rules"]; toast("Every agent gets these from now on."); } },
  "ask-update": async (id) => {
    const t = S.tasks.find((t) => t.id === +id), a = byId(t.owner_id);
    if (await send("say", { project: current, to: a.name, body: `How is task ${t.num} going? Please save a progress note.` })) toast(`Asked ${a.name}.`);
  },
  approve: async (id) => { if (await send("task", { id: +id, do: "approve", note: drafts["d-note"] || "" })) close(); },
  back: async (id) => { if (await send("task", { id: +id, do: "back", note: drafts["d-note"] || "" })) close(); },
  hand: async (id, b) => { if (await send("task", { id: +id, do: "owner", agent: +b.dataset.agent })) close(); },
  "edit-task": async (id) => { if (await send("task", { id: +id, do: "edit", details: $("d-ask-text").value })) close(); },
  drop: (id, b) => twice(b, "Press again to drop it", async () => { if (await send("task", { id: +id, do: "drop" })) close(); }),
  undo: async (id, b) => {
    const r = await send("undo", { id: +id, mode: b.dataset.mode });
    if (!r) return;
    undoing = r.later ? { ...r, id: +id } : null;
    if (undoing) drawDialog(); else { close(); toast("Undone. The files are as they were before the task."); }
  },
  points: () => { pointLook = null; show("points"); },
  "point-look": async (id) => {
    const look = pointLook = { of: current };
    drawDialog();
    const r = await send("point_changes", { project: current, id: +id });
    if (pointLook !== look) return;
    pointLook = r ? { ...r, of: look.of } : null;
    if (open?.kind === "points") { drawDialog(); $("dialog").scrollTop = 0; }
  },
  "point-go": async (id, b) => { b.disabled = true; if (await send("go_back", { project: current, point: +id, force: !!b.dataset.force })) pointLook = null; else b.disabled = false; },
  "point-seen": () => send("point_seen", { project: current }),
  "point-resume": async () => { const pid = current; if (await send("point_seen", { project: pid }) && await send("pause", { project: pid, paused: false })) close(); },
  "point-drop": (id, b) => twice(b, "Press again to remove", () => send("drop_point", { id: +id })),
  "point-git": async () => { if (await send("update_project", { project: current, points: "git" })) toast("New save points are kept with Git from now on. The older ones stay."); },
  redo: async (id) => { if (await send("redo", { id: +id })) { close(); toast("The changes are back."); } },
  again: async (id) => { if (await send("again", { id: +id, note: drafts["d-note"] || "" })) close(); },
  handover: async () => { const r = await send("handover", { project: current }); if (r) toast(`Wrote ${r.name} in the project folder.`); },
  "check-login": async (id) => { if (await send("check_login", { id: +id })) toast("Checking. This takes a few seconds."); },
  "forget-login": (id) => send("forget_login", { id: +id }),
  "has-reset": async (id) => { if (await send("reset_account", { id: +id })) toast("Its limits are set to 100%."); },
  recheck: async (id) => { if (await send("recheck", { id: +id, agent: +drafts["d-again"] || null, note: drafts["d-look"] || "" })) { close(); toast("It will be checked again."); } },
  "list-ok": async (id) => { if (await send("followup", { id: +id, ok: true })) toast("The task list is changed."); },
  "list-keep": (id) => send("followup", { id: +id, ok: false }),
  "pass-ok": (id) => send("pass", { id: +id, do: "approve" }),
  "pass-skip": (id) => send("pass", { id: +id, do: "skip" }),
  "bring-back": async (id) => {
    const a = byId(+id);
    if (!await send("bring_back", { id: +id })) return;
    if (itself(a)) { if (S.auto.problems[a.id]) await send("try_again", { id: +id }); return toast(`Trying ${a.name} again.`); }
    if (canOpen(a) && !a.there) { const r = await send("open_watcher", { id: +id }); return r && toast(r.said); }
    toast(a.there ? `Trying ${a.name} again.` : `${a.name} counts again. Start it the way you did before.`);
  },
  "set-aside": async (id) => { if (await send("set_aside", { id: +id })) close(); },
  "remove-agent": (id, b) => twice(b, "Press again to remove", async () => { if (await send("remove_agent", { id: +id })) close(); }),
};
function twice(b, text, go) {
  if (b.dataset.sure) return go();
  b.dataset.sure = "1"; b.textContent = text;
}
const bytes = (n) => n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : n >= 1e6 ? `${Math.round(n / 1e6)} MB` : `${Math.ceil(n / 1000)} KB`;
/* The options of a project in the list, next to where they were asked for. */
function projectMenu(id, x, y) {
  const p = S.projects.find((q) => q.id === id), m = $("menu");
  if (!p) return;
  m.innerHTML = [["project-settings", "Settings..."], ["rename", "Rename"], ["archive", p.archived ? "Restore" : "Archive"], ["delete-project", "Delete..."]]
    .map(([k, l]) => `<button role="menuitem" class="plain${k === "delete-project" ? " danger" : ""}" data-act="${k}" data-id="${id}">${l}</button>`).join("");
  m.showPopover();
  m.style.left = `${Math.max(8, Math.min(x, innerWidth - m.offsetWidth - 8))}px`;
  m.style.top = `${Math.max(8, Math.min(y, innerHeight - m.offsetHeight - 8))}px`;
  m.querySelector("button").focus();
}
$("menu").addEventListener("keydown", (e) => {
  const step = { ArrowDown: 1, ArrowUp: -1 }[e.key], all = [...$("menu").children];
  if (step) { e.preventDefault(); all[(all.indexOf(document.activeElement) + step + all.length) % all.length].focus(); }
});
$("projects").addEventListener("contextmenu", (e) => {
  const b = e.target.closest(".project-row")?.querySelector(".dots");
  if (b) { e.preventDefault(); projectMenu(+b.dataset.id, e.clientX, e.clientY); }
});
const modelFields = (f) => ({ profile: f.profile.value, watch: f.watch.value, agents: f.agents.checked });
/* The page hears of a change a moment after it is made. */
async function heard(yes, tries = 40) { for (let i = 0; i < tries && !yes(); i++) await new Promise((r) => setTimeout(r, 100)); }
const FORMS = {
  point: async (d) => { if (await send("save_point", { project: current, name: d.name })) { delete drafts["d-point"]; $("d-point").value = ""; toast("Saving the project as it is now."); } },
  pause: async (f) => {
    const agents = S.agents.filter((a) => f[`who-${a.id}`]).map((a) => a.id), when = f.when.startsWith("then-") ? +f.when.slice(5) : f.when, until = f.until ? +f.until.slice(6) : null;
    if (!agents.length) return toast("Tick who has to wait.");
    const note = !!f.note;
    const all = when === "now" && !until && !note && agents.length === S.agents.length;      // this also closes their watchers
    if (await (all ? send("pause", { project: current, paused: true, one: true }) : send("hold", { project: current, agents, when, until, note }))) close();
  },
  model: async (_, f) => { if (await send("model_start", { ...modelFields(f), agent: +f.dataset.id })) close(); },
  "new-project": async (d, f) => {
    const members = new FormData(f).getAll("member").map(Number);
    if (!members.length) return toast("Tick at least one agent.");
    const r = await send("create_project", { ...d, auto: true, ask_me: f.ask_me.checked, ask_usage: f.ask_usage.checked, members,
      folders: Object.fromEntries(members.map((id) => [id, d[`there-${id}`] || ""])) });
    if (!r) return;
    localStorage.picked = JSON.stringify(members);
    tab = "project"; choose(r.id); close(); $("say").focus();
  },
  planners: async (_, f) => {
    const planners = new FormData(f).getAll("planner").map(Number);
    if (!planners.length) return toast("Tick at least one agent.");
    if (await send("update_project", { project: current, planners })) close();
  },
  rename: async (d, f) => { if (await send("rename_project", { project: +f.dataset.id, name: d.name })) close(); },
  "delete-project": async (d, f) => {
    const p = deleting, files = !!f.files?.checked, b = f.querySelector(".danger");
    b.disabled = true; b.textContent = "Stopping its agents...";
    const ok = await send(files ? "recycle_project" : "delete_project", { project: p.id, folder: p.folder });
    b.disabled = false; b.textContent = "Delete project";
    if (!ok) return;
    if (current === p.id) { current = null; delete localStorage.project; poll?.abort(); }
    close(); toast(files ? `${p.name} is deleted, and its folder is in the Recycle Bin.` : `${p.name} is deleted from Swampnet. Its files are still there.`);
  },
  setup: async (_, f) => {
    const picked = new FormData(f).getAll("agent");
    for (const k of picked) if (k.startsWith("pad:")) await send("local_add", { project: 0, card: k.slice(4) });
    next = [...["claude", "antigravity", "codex"].filter((k) => picked.includes(k) && !onTeam[k]()).map((k) => `models-${{ antigravity: "gemini", codex: "gpt" }[k] || k}`), ...["local", "openrouter", "api"].filter((k) => picked.includes(k)),
      ...(!S.any_asked && S.no_auto.includes("gemini") && (picked.includes("antigravity") || onTeam.antigravity()) ? ["setup-commands"] : []), "team", ...next];
    ACTS.next();
  },
  mate: async (d, f) => { if (d.preset && d.preset !== mate(+f.dataset.id).profile && !await send("local_preset", { id: +f.dataset.id, profile: d.preset })) return; if (await send("update_agent", { ...withOffer(d), skills: skillsOf((f.dataset.form === "mate" ? mate : byId)(+f.dataset.id)), id: +f.dataset.id })) { d.elsewhere && !mate(+f.dataset.id).connected ? (await heard(() => mate(+f.dataset.id).machine), show("mate", +f.dataset.id)) : ACTS[mateBack](); } },
  api: async (d) => {
    const target = drafts["d-api-target"] || "zai", prov = apiProv(target), short = d.model.trim();
    const meta = apiModelMeta(short, target), rt = ratingFor(short, prov.scorePrefix || "");
    const context = meta.context || rt?.context || 0, full = `${target}/${short}`;
    const r = await send("add_agent", { project: 0, name: d.name, family: guessFamily(full), model: full, account: d.account, wake: "watcher", strength: rt?.strength || 3, cost: meta.cost, ...(context ? { context } : {}) });
    if (r) { toast(`${r.name} is on your team.`); ACTS.next(); }
  },
  server: async (d) => { const r = await send("local_server", { address: d.address }); if (r) { delete drafts["d-address"]; local = r; drawDialog(); } },
  "project-settings": async (d, f) => { if (!d.name.trim()) return toast("Give the project a name."); if (await send("update_project", { ...d, project: current, lead_id: +d.lead_id || null, share: new FormData(f).getAll("share"), auto: f.auto.checked, ask_me: f.ask_me.checked, ask_usage: f.ask_usage.checked, handover: f.handover.checked, handover_mine: f.handover_mine.checked, commands: f.commands.checked, ask_other: +f.ask_other.value, retry: f.retry.checked })) close(); },
  settings: async (d) => { if (d.preferences.trim() !== S.preferences && !await send("preferences", { text: d.preferences })) return; close(); },
  remote: async (d, f) => { const r = await send("set_remote", { ...d, agents: f.agents.checked, on: true }); if (r) { delete drafts["d-password"]; $("dialog-body")._html = null; S.remote = r; drawDialog(); if (r.url) toast("Other devices can connect now."); } },
  openrouter: async (d) => { if (await send("openrouter_key", { key: d.key })) { delete drafts["d-orkey"]; S.openrouter.on = true; drawDialog(); loadOffers(); } },
  "custom-api": async (d) => {
    const r = await send("custom_save", { name: d.name, base_url: d.base_url, key: d.key, slug: d.slug, fl_slug: d.fl_slug });
    if (r) {
      S.custom_apis = r.providers;
      drafts["d-api-target"] = `custom:${r.slug}`;
      for (const k of ["d-custom-name", "d-custom-url", "d-custom-key", "d-custom-fl", `d-custom-name-${r.slug}`, `d-custom-url-${r.slug}`, `d-custom-key-${r.slug}`]) delete drafts[k];
      localStorage[`fold-conn-custom-${r.slug}`] = "1";
      apiTab = "connected";
      toast("Custom provider saved. Now pick models to add.");
      drawDialog();
    }
  },
  "custom-model": async (d) => {
    const r = await send("custom_add", { project: 0, slug: d.slug, model: d.model, strength: 3, context: 0, cost: /:free$/i.test(d.model) ? "free" : "low" });
    if (r) { delete drafts[`d-custom-model-${d.slug}`]; toast(`${r.name} is on your team.`); drawDialog(); }
  },
  "add-agent": async (d, f) => {
    let r = null;
    if (addApp !== "other") {
      const names = [], b = f.querySelector(".primary");
      b.disabled = true;
      for (const m of tickedRows(addApp)) {
        const name = nextFreeName(m.name, names);
        r = await send("add_agent", { ...d, skills: skillsOf({ family: APP_PRESETS[addApp].family }), project: 0, name, family: APP_PRESETS[addApp].family, model: m.model, strength: m.strength, cost: m.cost, effort: m.effort });
        if (!r) break;
        names.push(name);
        for (const k of ["d-am-", "d-ams-", "d-amc-", "d-ame-"]) delete drafts[k + m.key];      // after an error, only the rest are still ticked
        if (m.typed) delete drafts["d-model"];
      }
      if (names.length) toast(`${names.join(" and ")} ${names.length > 1 ? "are" : "is"} on your team.`);
      if (!r || !names.length) { $("dialog-body")._html = null; return drawDialog(); }
      if (names.length > 1) return ACTS.next();
    } else r = await send("add_agent", { ...d, skills: skillsOf({ family: d.family }), project: 0 });
    if (!r) return;
    if (!d.elsewhere) return ACTS.next();
    await heard(() => mate(r.id));
    mateBack = "team"; show("mate", r.id);
  },
  agent: async (d, f) => { const before = limited().length; if ("there" in d && d.there.trim() !== (byId(+f.dataset.id).want_folder || "") && !await send("there", { id: +f.dataset.id, folder: d.there })) return; if (await send("update_agent", { ...withOffer(d), skills: skillsOf((f.dataset.form === "mate" ? mate : byId)(+f.dataset.id)), id: +f.dataset.id })) {
    close();
    await heard(() => !open && limited().length > before, 15);
    if (limited().length > before && !open && S.openrouter) show("any-command");      // it was just switched to being started by Swampnet
  } },
  "add-task": async (d, f) => { if (await send("add_task", { ...d, project: current, owner_id: +d.owner_id || null, risky: f.risky.checked, files: d.files.split(",").map((x) => x.trim()).filter(Boolean) })) close(); },
};

document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-act]");
  if (b) ACTS[b.dataset.act]?.(b.dataset.id, b);
});
/* The bar between projects and agents. The place is kept as a percentage, so it fits a window of any height. */
function splitAt(percent) {
  if (percent) localStorage.split = Math.round(Math.min(90, Math.max(10, percent)) * 10) / 10; else delete localStorage.split;
  drawSplit();
}
function drawSplit() {
  const at = Number(localStorage.split) || 0;
  $("side").classList.toggle("split", at > 0);
  $("side").style.setProperty("--agents", `${at}%`);
  $("split").setAttribute("aria-valuenow", Math.round(at || agentsShare()));
}
const agentsShare = () => 100 * $("agents").offsetHeight / ($("side").clientHeight || 1);
$("split").addEventListener("pointerdown", (e) => {
  if (e.button) return;
  const bar = e.currentTarget, side = $("side").getBoundingClientRect(), off = $("agents").getBoundingClientRect().top - e.clientY;
  const move = (m) => splitAt(100 * (side.bottom - m.clientY - off) / side.height);
  const stop = () => { bar.classList.remove("on"); bar.removeEventListener("pointermove", move); };
  bar.setPointerCapture(e.pointerId); bar.classList.add("on");
  bar.addEventListener("pointermove", move);
  bar.addEventListener("lostpointercapture", stop, { once: true });
});
$("split").addEventListener("dblclick", () => splitAt(0));
$("split").addEventListener("keydown", (e) => {
  const step = { ArrowUp: 4, ArrowDown: -4 }[e.key];
  if (step) { e.preventDefault(); splitAt(agentsShare() + step); }
});
drawSplit();

function workSplitAt(percent) {
  if (percent) localStorage.workSplit = Math.round(Math.min(75, Math.max(25, percent)) * 10) / 10; else delete localStorage.workSplit;
  drawWorkSplit();
}
function drawWorkSplit() {
  const at = Number(localStorage.workSplit) || 0;
  $("view-project").classList.toggle("work-split", at > 0);
  $("view-project").style.setProperty("--talk", `${at}%`);
  $("work-split").setAttribute("aria-valuenow", Math.round(at || talkShare()));
}
const talkShare = () => 100 * $("talk").offsetWidth / ($("view-project").clientWidth || 1);
const workSwapped = () => localStorage.workPos === "swap";
const sideRight = () => localStorage.sidePos === "right";
function drawColumnOrder() {
  $("columns").classList.toggle("side-right", sideRight());
  $("view-project").classList.toggle("swap", workSwapped());
}
function wireColDrag() {
  let dragKind = "";
  const clearDrop = () => document.querySelectorAll(".drop-target").forEach((el) => el.classList.remove("drop-target"));
  const markHandles = () => {
    for (const sel of ["#projects .head .foldhead", "#agents .head .foldhead", "#talk .head h2", "#work .head h2"]) {
      const h = document.querySelector(sel);
      if (!h || h.draggable) continue;
      h.draggable = true;
      h.classList.add("col-grip");
      h.title = "Drag to swap columns";
    }
  };
  document.addEventListener("dragstart", (e) => {
    const h = e.target.closest?.("#projects .head .foldhead, #agents .head .foldhead, #talk .head h2, #work .head h2");
    if (!h) return;
    dragKind = h.closest("#side") ? "side" : h.closest("#talk") ? "talk" : "work";
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", dragKind);
  });
  document.addEventListener("dragend", () => { dragKind = ""; clearDrop(); });
  document.addEventListener("dragover", (e) => {
    if (!dragKind) return;
    const hit = dragKind === "side"
      ? e.target.closest?.("#side, #talk, #work")
      : e.target.closest?.(dragKind === "talk" ? "#work" : "#talk");
    if (!hit) return;
    e.preventDefault();
    clearDrop();
    hit.classList.add("drop-target");
  });
  document.addEventListener("drop", (e) => {
    if (!dragKind) return;
    const hit = dragKind === "side"
      ? e.target.closest?.("#side, #talk, #work")
      : e.target.closest?.(dragKind === "talk" ? "#work" : "#talk");
    if (!hit) return;
    e.preventDefault();
    if (dragKind === "side") {
      const r = $("columns").getBoundingClientRect();
      const right = e.clientX > r.left + r.width / 2;
      if (right) localStorage.sidePos = "right"; else delete localStorage.sidePos;
    } else if ((dragKind === "talk" && hit.id === "work") || (dragKind === "work" && hit.id === "talk")) {
      if (workSwapped()) delete localStorage.workPos; else localStorage.workPos = "swap";
    }
    dragKind = ""; clearDrop(); drawColumnOrder();
  });
  drawColumnOrder();
  markHandles();
  new MutationObserver(markHandles).observe($("columns"), { childList: true, subtree: true });
}
wireColDrag();

$("work-split").addEventListener("pointerdown", (e) => {
  if (e.button) return;
  const bar = e.currentTarget, box = $("view-project").getBoundingClientRect(), swap = workSwapped();
  const talk = $("talk").getBoundingClientRect(), off = e.clientX - (swap ? talk.left : talk.right);
  const move = (m) => workSplitAt(100 * (swap ? box.right - (m.clientX - off) : (m.clientX - off) - box.left) / box.width);
  const stop = () => { bar.classList.remove("on"); bar.removeEventListener("pointermove", move); };
  bar.setPointerCapture(e.pointerId); bar.classList.add("on");
  bar.addEventListener("pointermove", move);
  bar.addEventListener("lostpointercapture", stop, { once: true });
});
$("work-split").addEventListener("dblclick", () => workSplitAt(0));
$("work-split").addEventListener("keydown", (e) => {
  const dir = workSwapped() ? -1 : 1;
  const step = { ArrowLeft: -4 * dir, ArrowRight: 4 * dir }[e.key];
  if (step) { e.preventDefault(); workSplitAt(talkShare() + step); }
});
drawWorkSplit();

function sideSplitAt(px) {
  if (px) localStorage.sideWidth = Math.round(Math.min(520, Math.max(220, px))); else delete localStorage.sideWidth;
  drawSideSplit();
}
function drawSideSplit() {
  const w = Number(localStorage.sideWidth) || 0;
  $("side").style.setProperty("--side", w ? `${w}px` : "280px");
  $("side-split").setAttribute("aria-valuenow", Math.round(w || $("side").offsetWidth || 280));
}
$("side-split").addEventListener("pointerdown", (e) => {
  if (e.button) return;
  const bar = e.currentTarget, box = $("side").getBoundingClientRect(), right = sideRight();
  const off = e.clientX - (right ? box.left : box.right);
  const move = (m) => sideSplitAt(right ? box.right - (m.clientX - off) : (m.clientX - off) - box.left);
  const stop = () => { bar.classList.remove("on"); bar.removeEventListener("pointermove", move); };
  bar.setPointerCapture(e.pointerId); bar.classList.add("on");
  bar.addEventListener("pointermove", move);
  bar.addEventListener("lostpointercapture", stop, { once: true });
});
$("side-split").addEventListener("dblclick", () => sideSplitAt(0));
$("side-split").addEventListener("keydown", (e) => {
  const dir = sideRight() ? -1 : 1;
  const step = { ArrowLeft: -20 * dir, ArrowRight: 20 * dir }[e.key];
  if (step) { e.preventDefault(); sideSplitAt(($("side").offsetWidth || 280) + step); }
});
drawSideSplit();

$("agents").addEventListener("toggle", (e) => {
  const el = e.target;
  if (!el.matches?.(".agent-err")) return;
  const id = Number(el.dataset.errId);
  if (el.open) errOpen.add(id); else errOpen.delete(id);
}, true);
$("feed").addEventListener("toggle", (e) => {
  const el = e.target;
  if (!el.matches?.(".msg-fold")) return;
  const id = Number(el.dataset.msgId);
  if (el.open) feedOpen.add(id); else feedOpen.delete(id);
}, true);
document.addEventListener("keydown", (e) => {
  if (e.target?.id === "d-aakey" && e.key === "Enter" && !e.isComposing) { e.preventDefault(); ACTS["aa-save"](); }
});
document.addEventListener("click", (e) => {
  const a = e.target.closest?.('a[target="_blank"][href]');
  if (!a || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
  const href = a.href || "";
  if (!/^https?:\/\//i.test(href) || !["127.0.0.1", "localhost"].includes(location.hostname)) return;
  e.preventDefault();
  send("open_url", { url: href });
});
document.addEventListener("toggle", (e) => {
  const k = e.target.dataset?.fold;
  if (k) {
    const nextVal = e.target.open ? "1" : "0";
    const changed = localStorage[`fold-${k}`] !== nextVal;
    localStorage[`fold-${k}`] = nextVal;
    if (k.startsWith("watch-")) {
      const h = e.target.querySelector(".watch-hint");
      if (h) h.textContent = e.target.open ? "Hide" : "Click to read caveat";
    } else if (changed && k.startsWith("conn-") && open?.kind === "api" && apiTab === "connected") {
      if (e.target.open && e.target.dataset?.ocFold && !ocModelsCache[e.target.dataset.ocFold]) loadOCProviderModels(e.target.dataset.ocFold);
      else drawDialog();
    } else if (changed && k.startsWith("local-oc-") && open?.kind === "local") {
      if (e.target.open && e.target.dataset?.ocFold && !ocModelsCache[e.target.dataset.ocFold]) loadOCProviderModels(e.target.dataset.ocFold);
      else drawDialog();
    }
  }
}, true);
document.addEventListener("submit", (e) => {
  e.preventDefault();
  if (e.target.id === "composer") return speak();
  FORMS[e.target.dataset.form]?.(Object.fromEntries(new FormData(e.target)), e.target);
});
document.addEventListener("input", (e) => {
  const k = e.target.dataset?.draft;
  if (k) drafts[k] = e.target.type === "checkbox" ? e.target.checked : e.target.value;
  const editing = ["agent", "mate"].includes(open?.kind);
  if (editing && k === "d-strength") drafts["d-strength-auto"] = false;
  if (editing && ["d-effort", "d-model"].includes(k)) followStrength();
  if (editing && ["d-effort", "d-model", "d-strength"].includes(k) || /^d-(am[se]?|ore)-/.test(k || "") || open?.kind === "add-agent" && ["d-model", "d-wake"].includes(k)) drawDialog();
  if (k === "d-rateby") localStorage.rateBy = drafts[k];
  if (k === "d-sort") localStorage.orSort = drafts[k];
  if (k === "d-api-sort" || /^d-oc-sort-/.test(k || "")) localStorage.apiSort = drafts[k];
  if (/^d-custom-sort-/.test(k || "")) localStorage.customSort = drafts[k];
  if (k === "d-bf-sort") localStorage.bfSort = drafts[k];
  if (k === "d-bv-sort") localStorage.bvSort = drafts[k];
  if (k === "d-find" || k === "d-onlyfree" || k === "d-level" || k === "d-sort" || k === "d-rateby" || k === "d-api-find" || k === "d-api-onlyfree" || k === "d-api-level" || k === "d-api-sort" || k === "d-bf-find" || k === "d-bf-nocard" || k === "d-bf-opencode" || k === "d-bf-sort" || k === "d-bv-find" || k === "d-bv-min" || k === "d-bv-max" || k === "d-bv-sort" || /^d-(oc-(find|sort|free)|loc-find|custom-(find|sort))-/.test(k || "")) drawDialog();
});
document.addEventListener("change", (e) => {
  const x = e.target;
  if (x.id === "quiet") return drawFeed();
  if (x.dataset?.draft === "d-api-target") { drafts["d-api-target"] = x.value; delete drafts["d-api-account"]; for (const k of ["d-custom-name", "d-custom-url", "d-custom-key", "d-custom-fl", "d-custom-model"]) delete drafts[k]; apiState = null; return drawDialog(); }
  if ("prefer" in x.dataset) return send("update_project", { project: current, prefer: x.value }).then((r) => r && toast("Tasks that haven't started may move to other agents."));
  if (x.id === "or-daily") return send("openrouter_daily", { daily: x.value });
  if (x.id === "d-model" && offerOf(x.value)) {      // what goes with the model that was picked
    const m = offerOf(x.value);
    drafts["d-effort"] = "";
    for (const k of ["family", "strength", "cost", "account"]) if (k !== "family" || NAMES[m.family]) { drafts[`d-${k}`] = String(m[k]); $(`d-${k}`).value = m[k]; }
    drafts["d-strength-auto"] = true;
    followStrength();
    drawDialog();
  }
  if (["d-place", "d-when", "d-until"].includes(x.id)) return drawDialog();
  if (x.id === "d-family") {           // sensible starting points for each family
    const base = S.families[x.value] || S.families.other;
    for (const k of ["strength", "cost", ...(open.kind !== "agent" || S.project.auto ? [] : ["wake"])]) { drafts[`d-${k}`] = String(base[k]); $(`d-${k}`).value = base[k]; }
    resetCan();
    drawDialog();
  }
  if (x.dataset.mateWake) { const m = mate(+x.dataset.mateWake); send("update_agent", { id: m.id, family: m.family, strength: m.strength, cost: m.cost, model: m.model, account: account(m)?.name || "", wake: x.value }); }
  if (x.dataset.option) send("set_option", { name: x.dataset.option, on: x.checked });
  if (x.dataset.account) send("update_account", { id: +x.dataset.account, [x.dataset.field]: x.value });
  if (x.dataset.short) {               // a time today, or tomorrow when it has passed
    const at = new Date(S.now * 1000), [h, m] = x.value.split(":");
    at.setHours(+h, +m, 0, 0);
    if (at / 1000 <= S.now) at.setDate(at.getDate() + 1);
    send("update_account", { id: +x.dataset.short, short_resets: x.value ? at / 1000 : null });
  }
  if (x.dataset.every || x.dataset.reset) {
    const a = S.accounts.find((a) => a.id === +(x.dataset.every || x.dataset.reset));
    const choice = $(`every-${a.id}`).value, typed = $(`reset-${a.id}`).value, dated = !choice || choice === "month";
    // Going from a day to a date keeps the next reset; a month needs a date to count from
    const time = dated && typed.length === 5 ? localTime(a.cycle_at) : typed;
    if (choice === "month" && !time) { x.value = repeats(a); return toast("Pick the date first, then choose Every month."); }
    if (time && time.length > 5 && time < "2020") return;      // still typing the year
    send("update_account", { id: a.id, ...resetTime(a, choice, time) });
  }
  if (x.dataset.pass && x.value) send("pass", { id: +x.dataset.pass, do: "reviewer", agent: +x.value });
  if (x.dataset.taskOwner) send("task", { id: +x.dataset.taskOwner, do: "owner", agent: +x.value });
  if (x.dataset.taskReviewer) send("task", { id: +x.dataset.taskReviewer, do: "reviewer", agent: +x.value });
});
async function lookLocal() {
  const r = await send("local_models");
  if (r) local = r;
  if (open) drawDialog();
}
function cacheAllOCModels(allModels, providers) {
  const byProv = {};
  for (const id of Object.keys(providers || {})) byProv[id] = [];
  for (const full of (allModels || [])) {
    const i = full.indexOf("/");
    if (i > 0) (byProv[full.slice(0, i)] ||= []).push(full);
  }
  for (const [id, list] of Object.entries(byProv)) {
    ocModelsCache[id] = { loading: false, models: list, error: "" };
  }
}
async function loadOCProviderModels(id, force = false) {
  if (!id || (!force && ocModelsCache[id])) return;
  ocModelsCache[id] = { loading: true, models: [] };
  if ((open?.kind === "api" && apiTab === "connected") || open?.kind === "local") drawDialog();
  const r = await send("opencode_models", { prefix: `${id}/` });
  if (r?.providers) ocProviders = r.providers;
  ocModelsCache[id] = r ? { loading: false, models: r.models || [], error: r.error || "" } : { loading: false, models: [], error: "Could not load models." };
  if ((open?.kind === "api" && apiTab === "connected") || open?.kind === "local") drawDialog();
}
async function loadOCProviders(force = false) {
  if (!force && ocProviders) return;
  const r = await send("opencode_models", { prefix: "" });
  if (r?.providers) {
    const cloudKeys = (obj) => Object.keys(obj || {}).filter((id) => !isLocalOC(id));
    const hadAny = cloudKeys(ocProviders).length > 0 || (S.custom_apis?.length || 0) > 0;
    ocProviders = r.providers;
    cacheAllOCModels(r.models, r.providers);
    if (open?.kind === "api" && !hadAny && cloudKeys(ocProviders).length && apiTab === "connect" && !drafts["d-api-target"]) apiTab = "connected";
    if (open?.kind === "api" || open?.kind === "local") drawDialog();
  }
}
async function loadRatings(refresh = false) {
  const r = await send("model_ratings", refresh ? { refresh: true } : {});
  if (r) ratings = { ...ratings, ...r };
  if (open) drawDialog();
}
const needOffers = (a) => { if (isOffer(a) && !offers?.length && S.openrouter?.on) loadOffers(); };
async function loadOffers() {
  const r = await send("openrouter_models");
  offers = r ? r.models : [];
  drawDialog();
}
async function speak() {
  const body = $("say").value.trim(), to = $("say-to").value, p = S.project;
  if (!body || $("say-go").disabled) return;
  $("say-go").disabled = true;
  if (to === "goal" && p.auto) {           // agents that Swampnet starts need a few seconds to get here
    const coming = () => S.agents.some((a) => itself(a) && a.state === "new" && !S.auto.problems[a.id]);
    if (coming()) toast("Waiting for the agents to start...");
    await heard(() => !coming(), 100);
  }
  if (await send(to === "goal" ? "start_planning" : "say", to === "goal" ? { project: p.id, brief: body } : { project: p.id, to, body, when: $("say-when").hidden ? "now" : $("say-when").value })) {
    delete drafts[`say-${p.id}`];
    if (current === p.id) $("say").value = "";
    $("say-when").value = "now";
  }
  $("say-go").disabled = false;
}
$("say").addEventListener("input", () => { drafts[`say-${current}`] = $("say").value; });
$("say-to").addEventListener("change", composerWords);
$("say").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); speak(); } });
$("feed").dataset.key = "";
setInterval(() => { if (S && !document.hidden) draw(); }, 30000);

/* Parse [thinking]...[/thinking] and [message]...[/message] blocks into collapsible sections. */
function renderLogItem(key, kind, tag, body) {
  const clean = body.trim();
  const first = (clean.split(/\r?\n/)[0] || "").replace(/\s+/g, " ");
  const isOpen = logOpen.has(key) ? " open" : "";
  return `<details class="log-fold log-item log-${kind}" data-log-key="${key}"${isOpen}><summary><span class="log-tag">${esc(tag)}</span><span class="log-preview">${esc(first)}</span></summary><div class="log-body">${esc(clean)}</div></details>`;
}
function renderLogPlain(plain, seq) {
  const out = [], rest = [];
  const flush = () => { if (rest.length) { out.push(`<div class="log-plain">${esc(rest.join("\n"))}</div>`); rest.length = 0; } };
  for (const raw of plain.split(/\r?\n/)) {
    const line = raw.replace(/\r$/, "");
    if (!line.trim()) { flush(); continue; }
    const tool = /^  \[([a-zA-Z0-9_.-]+)\](?:\s+(.*))?$/.exec(line);
    if (tool) {
      flush();
      const detail = tool[2] || "";
      out.push(detail ? renderLogItem(`i-${seq.i++}`, "tool", tool[1], detail) : `<div class="log-item log-tool log-one"><span class="log-tag">${esc(tool[1])}</span></div>`);
    } else if (/^Error:/.test(line)) {
      flush();
      out.push(renderLogItem(`i-${seq.i++}`, "error", "Error", line.replace(/^Error:\s*/, "")));
    } else if (/^(\[\d\d:\d\d\] |Watching for work\.|Stopped from Swampnet\.|Started \d+ times|That did not work\.|Swampnet is not running\.|It is set aside now\.)/.test(line)) {
      flush();
      out.push(renderLogItem(`i-${seq.i++}`, "swamp", "Swampnet", line));
    } else {
      rest.push(line);
    }
  }
  flush();
  return out.join("");
}
function renderLog(text) {
  if (!text) return '<div class="log-line muted">Nothing yet.</div>';
  const parts = [], seq = { i: 0, b: 0 };
  const re = /\[(thinking|message)\]\r?\n([\s\S]*?)\r?\n\[\/\1\]/g;
  let at = 0, m;
  while ((m = re.exec(text))) {
    if (m.index > at) {
      const plain = text.slice(at, m.index).replace(/^\r?\n+|\r?\n+$/g, "");
      if (plain) parts.push(renderLogPlain(plain, seq));
    }
    const kind = m[1], body = m[2].trim(), first = body.split(/\r?\n/)[0] || "";
    const preview = first.length > 90 ? first.slice(0, 90) + "..." : first;
    const key = `b-${seq.b++}`, isOpen = logOpen.has(key) ? " open" : "";
    parts.push(`<details class="log-fold log-${kind}" data-log-key="${key}"${isOpen}><summary><strong>${kind === "thinking" ? "Thinking" : "Message"}</strong><span class="log-preview">${esc(preview)}</span></summary><div class="log-body">${esc(body)}</div></details>`);
    at = re.lastIndex;
  }
  const rest = text.slice(at).replace(/^\r?\n+|\r?\n+$/g, "");
  if (rest) parts.push(renderLogPlain(rest, seq));
  return parts.join("") || '<div class="log-line muted">Nothing yet.</div>';
}
$("dialog-body").addEventListener("toggle", (e) => {
  const el = e.target;
  if (!el.matches?.(".log-fold")) return;
  const key = el.dataset.logKey;
  if (el.open) logOpen.add(key); else logOpen.delete(key);
}, true);

/* An open log follows along, unless its reader scrolled up. */
const logBox = () => $("dialog-body").querySelector(".log-view");
const logEnd = () => { const box = logBox(); if (box) box.scrollTop = box.scrollHeight; };
setInterval(async () => {
  if (open?.kind !== "log" || document.hidden) return;
  const id = open.id, r = await send("agent_log", { id });
  if (!r || open?.kind !== "log" || open.id !== id || r.log === agentLog) return;
  agentLog = r.log;
  drawDialog();
}, 2000);
function wireOwnWindow() {
  if (WINDOW !== "own") return;
  const top = $("top");
  let drag = null;
  const stopDrag = () => {
    if (!drag) return;
    drag.done = true;
    if (drag.raf) cancelAnimationFrame(drag.raf);
    drag = null;
  };
  top.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || winMaxed || !document.body.classList.contains("own-win") || !window.pywebview?.api?.get_rect || !window.pywebview?.api?.set_pos) return;
    if (e.target.closest("button, a, input, select, textarea, .tabs, .stages, .win-controls")) return;
    e.preventDefault();
    try { top.setPointerCapture(e.pointerId); } catch {}
    const cur = { sx: e.screenX, sy: e.screenY, active: false, done: false, start: null, raf: 0, last: null };
    drag = cur;
    Promise.resolve(window.pywebview.api.get_rect()).then((rect) => {
      if (drag === cur && !cur.done && rect) cur.start = rect;
    }).catch(() => {});
  });
  top.addEventListener("pointermove", (e) => {
    const cur = drag;
    if (!cur || cur.done || winMaxed) return;
    if (!cur.active) {
      if (Math.hypot(e.screenX - cur.sx, e.screenY - cur.sy) < 3) return;
      cur.active = true;
    }
    if (!cur.start) return;
    const dpr = window.devicePixelRatio || 1;
    cur.last = [Math.round(cur.start.x + (e.screenX - cur.sx) * dpr), Math.round(cur.start.y + (e.screenY - cur.sy) * dpr)];
    if (!cur.raf) cur.raf = requestAnimationFrame(() => {
      cur.raf = 0;
      if (!cur.done && cur.last) window.pywebview.api.set_pos(...cur.last);
    });
  });
  top.addEventListener("pointerup", stopDrag);
  top.addEventListener("pointercancel", stopDrag);
  top.addEventListener("lostpointercapture", stopDrag);
  top.addEventListener("dblclick", (e) => {
    if (!document.body.classList.contains("own-win") || e.target.closest("button, a, input, select, textarea, .tabs, .stages, .win-controls")) return;
    ACTS["win-max"]();
  });
  for (const edge of ["n", "s", "w", "e", "nw", "ne", "sw", "se"]) {
    const el = document.createElement("div");
    el.className = `win-edge win-${edge}`;
    el.addEventListener("pointerdown", async (ev) => {
      if (ev.button !== 0 || winMaxed || !window.pywebview?.api?.get_rect) return;
      ev.preventDefault();
      try { el.setPointerCapture(ev.pointerId); } catch {}
      let done = false, raf = 0, last = null;
      const sx = ev.screenX, sy = ev.screenY;
      let start = null;
      const stop = () => { done = true; if (raf) { cancelAnimationFrame(raf); raf = 0; } el.removeEventListener("pointermove", move); el.removeEventListener("pointerup", stop); el.removeEventListener("pointercancel", stop); };
      const move = (m) => {
        if (done || !start) return;
        const dpr = window.devicePixelRatio || 1;
        const dx = (m.screenX - sx) * dpr, dy = (m.screenY - sy) * dpr;
        let { x, y, w, h } = start;
        if (edge.includes("e")) w = Math.max(420 * dpr, start.w + dx);
        if (edge.includes("s")) h = Math.max(480 * dpr, start.h + dy);
        if (edge.includes("w")) { const nw = Math.max(420 * dpr, start.w - dx); x = start.x + (start.w - nw); w = nw; }
        if (edge.includes("n")) { const nh = Math.max(480 * dpr, start.h - dy); y = start.y + (start.h - nh); h = nh; }
        last = [Math.round(x), Math.round(y), Math.round(w), Math.round(h)];
        if (!raf) raf = requestAnimationFrame(() => { raf = 0; if (!done && last) window.pywebview.api.set_rect(...last); });
      };
      el.addEventListener("pointermove", move);
      el.addEventListener("pointerup", stop, { once: true });
      el.addEventListener("pointercancel", stop, { once: true });
      el.addEventListener("lostpointercapture", stop, { once: true });
      start = await Promise.resolve(window.pywebview.api.get_rect()).catch(() => null);
      if (done || !start) stop();
    });
    document.body.append(el);
  }
}
wireOwnWindow();
listen();
