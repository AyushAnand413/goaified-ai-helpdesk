import {listen, stopSpeech, cancelVoice, finishVoice, resumeVoice, startVoice} from "./voice.js";

const $ = id => document.getElementById(id);
const status = message => { $("status").textContent = message; };
const stamp = (at, options) => new Date(at).toLocaleString(undefined, options);
const time = at => stamp(at, {hour:"numeric",minute:"2-digit"});
const date = at => stamp(at, {day:"numeric",month:"short",year:"numeric"});
const channel = "BroadcastChannel" in window ? new BroadcastChannel("desk-auth") : null;
let profile, selected, mode, expiryTimer, phase = "idle";
let history = {conversations:[], tickets:[]};

function node(tag, text, css) {
  const el = document.createElement(tag);
  if (text) el.textContent = text;
  if (css) el.className = css;
  return el;
}

function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns,"svg");
  const use = document.createElementNS(ns,"use");
  use.setAttribute("href","#" + name);
  svg.setAttribute("aria-hidden","true");
  svg.append(use);
  return svg;
}

function button(label, onClick, css) {
  const el = node("button", label, css);
  el.type = "button";
  el.onclick = onClick;
  return el;
}

async function request(path, data, conversation) {
  const view = profile?.view;
  const headers = {};
  if (view) headers["X-Desk-View"] = view;
  if (conversation) headers["X-Conversation"] = conversation;
  const options = {headers,cache:"no-store"};
  if (data !== undefined) {
    options.method = "POST";
    if (data instanceof FormData) options.body = data;
    else {
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(data);
    }
  }
  const response = await fetch("/api/" + path, options);
  const result = await response.json().catch(() => ({}));
  if (view && view !== profile?.view) throw Error("This session has ended.");
  if (!response.ok) {
    if (response.status === 401 && view) signedOut("Your session ended. Sign in again to continue.");
    const error = Error(result.detail || "We couldn’t complete your request. Please try again.");
    error.status = response.status;
    throw error;
  }
  return result;
}

function menu(open) {
  $("sidebar").classList.toggle("open",open);
  $("shade").hidden = !open;
  $("openMenu").setAttribute("aria-expanded",String(open));
  $("desk").inert = open;
  if (open) $("closeMenu").focus();
}
$("openMenu").onclick = () => menu(true);
$("shade").onclick = $("closeMenu").onclick = () => menu(false);
document.addEventListener("keydown",e => {
  if (e.key === "Escape" && !$("shade").hidden) {
    menu(false);
    $("openMenu").focus();
  }
});
matchMedia("(max-width:940px)").addEventListener("change",() => menu(false));

function setPhase(next, message="") {
  phase = next;
  $("announcement").textContent="";
  const recording = ["recording","paused","limit"].includes(phase);
  $("resume").hidden = phase !== "paused";
  const busy = phase !== "idle";
  $("workspace").querySelectorAll("nav button, #suggestions button, #recent button, #thread button").forEach(b => b.disabled=busy);
  $("question").disabled = $("speak").disabled = busy;
  $("speak").hidden = $("question").hidden = recording;
  $("discard").hidden = !recording && phase !== "waiting";
  $("recording").hidden = !recording;
  $("send").disabled = busy && !recording;
  $("send").querySelector("span").textContent = phase === "recording" ? "Stop & send" : "Send";
  status(message);
}

function signedOut(message="") {
  clearTimeout(expiryTimer);
  stopSpeech();
  cancelVoice();
  profile = selected = null;
  history = {conversations:[],tickets:[]};
  menu(false);
  setPhase("idle");
  for (const id of ["recent","thread","ticketList","name","role","avatar","heading","greeting","badge","notice","count","announcement"]) $(id).replaceChildren();
  $("compose").reset();
  $("login").reset();
  $("password").type = "password";
  $("showPassword").setAttribute("aria-pressed","false");
  $("showPassword").setAttribute("aria-label","Show password");
  $("workspace").hidden = $("loading").hidden = true;
  $("signin").hidden = false;
  $("loginError").textContent=message;
}

function scheduleExpiry(session) {
  clearTimeout(expiryTimer);
  if (!Number.isFinite(session.remaining_seconds)) return;
  expiryTimer=setTimeout(()=>{
    if (session.view===profile?.view) signedOut("Your session expired. Sign in again to continue.");
  },session.remaining_seconds*1000);
}

// A tab can outlive the server process or the session in another tab.
// Verify on return without replaying the employee's previous request.
window.addEventListener("focus",async ()=>{
  const view=profile?.view;
  if (!view || $("workspace").hidden) return;
  try {
    const session=await request("auth/session");
    if (view===profile?.view) scheduleExpiry(session);
  } catch {
    if (view===profile?.view) signedOut("Connection lost. Refresh to reconnect.");
  }
});

if (channel) channel.onmessage = () => signedOut("Sign-in changed in another tab. Refresh to continue.");
window.addEventListener("pagehide",() => signedOut());
window.addEventListener("pageshow",e => { if (e.persisted) location.reload(); });
$("showPassword").onclick = () => {
  const show = $("password").type === "password";
  $("password").type = show ? "text" : "password";
  $("showPassword").setAttribute("aria-pressed",String(show));
  $("showPassword").setAttribute("aria-label",show ? "Hide password" : "Show password");
};

async function signIn(method) {
  $("loginError").textContent="";
  const controls = $("login").querySelectorAll("button,input");
  controls.forEach(el => el.disabled = true);
  try {
    const body = method === "login" ? {employee_id:$("employee").value.trim(),password:$("password").value} : method === "demo" ? {} : undefined;
    profile = await request("auth/"+method,body);
    scheduleExpiry(profile);
    $("password").value="";
    if (method !== "session") channel?.postMessage("login");
    history = await request("history");
    const first = profile.name.split(" ")[0];
    $("name").textContent=profile.name;
    $("avatar").textContent=profile.name.split(" ").map(n=>n[0]).join("");
    $("role").textContent=profile.team+" · "+profile.employee_id;
    $("badge").textContent=profile.guest ? "Demo · E102" : profile.employee_id;
    $("greeting").textContent="How can I help, "+first+"?";
    $("notice").textContent="Use fictional details only. Include the context in each question.";
    $("loading").hidden=$("signin").hidden=true;
    $("workspace").hidden=false;
    show("new");
  } catch(e) {
    signedOut(method==="session" && e.status===401 ? "" : e.message);
  } finally { controls.forEach(el=>el.disabled=false); }
}
$("login").onsubmit = e => {e.preventDefault(); signIn("login");};
$("demo").onclick = () => signIn("demo");
$("logout").onclick = async () => {
  cancelVoice();
  stopSpeech();
  try {
    await request("auth/logout",{});
    channel?.postMessage("logout");
    signedOut();
  } catch {
    if (profile) {
      setPhase("idle","Sign out failed. Check your connection and try again.");
      menu(false);
    }
  }
};

function recent() {
  $("recent").replaceChildren();
  $("count").textContent=history.tickets.length || "";
  if (!history.conversations.length) {
    $("recent").append(node("p","Your conversations will appear here.","empty"));
  }
  let previous;
  for (const chat of history.conversations) {
    const group = date(chat.updated) === date(Date.now()) ? "Today" : date(chat.updated);
    if (group !== previous) $("recent").append(node("p",group));
    previous=group;
    const item=button("",()=>show("chat",chat.id));
    item.title=chat.title+" · "+time(chat.updated);
    const details=node("span",null,"chat-label");
    const count=chat.turns.length;
    details.append(node("span",chat.title),node("small",time(chat.updated)+" · "+count+(count===1?" question":" questions")));
    item.append(icon("chatIcon"),details);
    if (selected===chat.id) item.setAttribute("aria-current","page");
    $("recent").append(item);
  }
}

function evidence(name, title, body, footnote) {
  const box = node("details",null,name ? "evidence" : "technical");
  const line = node("summary");
  if (name) line.append(icon(name));
  line.append(node("span",title),icon("chevron"));
  const content=node("p",body);
  if (footnote) content.append(node("small",footnote));
  box.append(line,content);
  return box;
}

function policyEvidence(source) {
  const box=evidence("book",source.title+" · "+source.heading,source.excerpt,
    "Section ID "+source.section_id+" · Version "+source.version+
    " · Policy effective "+date(source.effective+"T00:00:00"));
  const sections=node("div",null,"policy");
  sections.hidden=true;
  const toggle=button("View full policy",async ()=>{
    if (!sections.childElementCount) {
      toggle.disabled=true;
      try {
        const policy=await request("policies/"+encodeURIComponent(source.section_id));
        const cited=policy.sections.find(s=>s.section_id===source.section_id);
        if (policy.version!==source.version || policy.effective!==source.effective ||
            policy.title!==source.title || cited?.text!==source.excerpt) {
          throw Error("The policy has changed. Ask again for the latest version.");
        }
        for (const part of policy.sections) {
          const row=node("section");
          if (part===cited) row.className="cited";
          row.append(node("strong",part.heading),node("p",part.text));
          sections.append(row);
        }
        status("");
      } catch(e) {
        if (box.isConnected) status(e.message);
        return;
      } finally { toggle.disabled=phase!=="idle"; }
    }
    sections.hidden=!sections.hidden;
    toggle.textContent=sections.hidden ? "View full policy" : "Hide full policy";
    toggle.setAttribute("aria-expanded",String(!sections.hidden));
  },"policy-toggle");
  toggle.setAttribute("aria-expanded","false");
  box.append(toggle,sections);
  return box;
}

function renderTurn(turn) {
  const item = node("article",null,"turn");
  const mine=node("div",turn.display_question.replaceAll("[private]","[hidden]"),"mine");
  if (turn.voice) {
    const label=node("small","Voice message");
    label.prepend(icon("mic"));
    mine.prepend(label);
  }
  const byline=node("div",null,"byline");
  byline.append(icon("logo"),node("span","DeskMate"),node("small",time(turn.at)));
  const audio=button("",()=>listen(turn.answer,audio,label,status),"listen");
  const label=(text,symbol)=>audio.replaceChildren(icon(symbol),node("span",text));
  label("Listen","volume");
  byline.append(audio);
  item.append(mine,byline,node("p",turn.answer,"answer"));
  if (turn.ticket_draft) {
    const draft=turn.ticket_draft;
    const box=node("div",null,"draft");
    const actions=node("div");
    const match=draft.duplicate_of;
    if (match) {
      const warning=node("aside",null,"duplicate");
      warning.append(node("strong","Similar open ticket · "+match.id),node("p",match.summary),
        node("small","Opened "+date(match.created_at)+" at "+time(match.created_at)));
      box.append(warning);
    }
    actions.append(button(match ? "Create another anyway" : "Confirm",()=>ticket("confirm",draft),match ? "outline" : "primary"),
      button(match ? "Keep existing ticket" : "Cancel",()=>ticket("cancel",draft),match ? "primary" : ""));
    box.append(node("strong",draft.summary),node("small",draft.category+" · Confirm by "+time(draft.expires_at)),actions);
    item.append(box);
  }
  for (const source of turn.sources) item.append(policyEvidence(source));
  const r=turn.record;
  if (r) item.append(evidence("calendar","Your leave record · "+r.remaining+" days left",
    r.granted+" days granted, "+r.used+" used.","Record last updated "+date(r.updated_at)));
  const reads=turn.tool_calls;
  const outcome={answered:"Answered",partial:"Partly answered",refused:"Request declined",unknown:"Information not found",unavailable:"Service unavailable"};
  item.append(evidence(null,"Agent details",outcome[turn.status]+" · "+(turn.elapsed_ms/1000).toFixed(2)+" s · "+reads+" employee lookup"+(reads===1?"":"s")));
  return item;
}

function tickets() {
  const list=$("ticketList");
  list.replaceChildren(node("h1","My tickets"));
  list.append(node("p", history.tickets.length ? "Your confirmed mock support requests." : "You haven’t opened any support tickets yet."));
  for (const t of history.tickets) {
    const receipt=node("article",null,"receipt");
    receipt.append(node("span",t.status,"pill"),node("strong",t.summary),node("small",t.id+" · "+t.category+" · "+date(t.created_at)+" at "+time(t.created_at)));
    list.append(receipt);
  }
  list.append(button("Start a new chat",()=>show("new"),"outline"));
}

function show(target, id=null) {
  stopSpeech();
  menu(false);
  mode=target;
  selected=id;
  const chat=history.conversations.find(c=>c.id===id);
  $("heading").textContent=chat?.title || (mode==="tickets" ? "Support" : "Employee helpdesk");
  $("tickets").removeAttribute("aria-current");
  if (mode==="tickets") $("tickets").setAttribute("aria-current","page");
  $("welcome").hidden=mode!=="new";
  $("thread").hidden=mode!=="chat";
  $("ticketList").hidden=mode!=="tickets";
  $("bottom").hidden=mode==="tickets";
  $("question").value="";
  $("thread").replaceChildren(...(chat?.turns || []).map(renderTurn));
  if (mode==="tickets") tickets();
  recent();
  setPhase("idle");
  const scroll=matchMedia("(max-height:330px)").matches ? $("desk") : $("content");
  scroll.scrollTop=chat ? scroll.scrollHeight : 0;
}

$("new").onclick=()=>show("new");
$("tickets").onclick=()=>show("tickets");
for (const el of document.querySelectorAll("[data-prompt]")) el.onclick=()=>{
  $("question").value=el.dataset.prompt;
  $("question").focus();
};

async function refresh(id, spoken=false) {
  history=await request("history");
  show("chat",id);
  const last=$("thread").lastElementChild;
  if (last) {
    $("announcement").textContent="New reply from DeskMate.";
    if (spoken) last.querySelector(".listen").click();
  }
}

async function ticket(action,draft) {
  if (phase!=="idle") return;
  const view=profile.view;
  stopSpeech();
  setPhase("saving","Updating your ticket…");
  try {
    const body={token:draft.token};
    if (action==="confirm" && draft.duplicate_of) body.acknowledge=draft.duplicate_of.id;
    await request("tickets/"+action,body);
    await refresh(selected);
  } catch(e) {
    if (e.status===409 && profile?.view===view) {
      try { await refresh(selected); }
      catch (failure) { e=failure; }
    }
    if (profile?.view===view) setPhase("idle",e.message);
  }
}

async function ask(clip) {
  if (!profile) return;
  const view=profile.view;
  const question=$("question").value.trim();
  if (!clip && (!question || phase!=="idle")) return;
  stopSpeech();
  setPhase("asking",clip ? "Transcribing and checking…" : "Checking your question…");
  try {
    const data=clip ? new FormData() : {question};
    if (clip) data.append("audio",clip,"clip.webm");
    const reply=await request(clip ? "voice" : "ask",data,selected);
    await refresh(reply.conversation_id,!!clip);
  } catch(e) { if (profile?.view===view) setPhase("idle",e.message); }
}
$("compose").onsubmit = e => {
  e.preventDefault();
  if (["recording","paused","limit"].includes(phase)) finishVoice();
  else ask();
};
$("question").onkeydown = e => {
  if (e.key==="Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    $("compose").requestSubmit();
  }
};
const listening = () => setPhase("recording","Listening. Five seconds of silence pauses recording. Enter sends.");
$("resume").onclick = () => {
  if (resumeVoice()) listening();
};
document.addEventListener("keydown", event => {
  if (event.key !== "Enter" || event.isComposing || event.shiftKey ||
      !["recording","paused","limit"].includes(phase) ||
      event.target.closest("button, input, textarea, a")) return;
  event.preventDefault();
  if (!event.repeat) finishVoice();
});
$("speak").onclick = () => {
  stopSpeech();
  setPhase("waiting","Waiting for microphone access…");
  startVoice(
    listening,
    limit => limit
      ? setPhase("limit","Two-minute limit reached. Send or cancel this recording.")
      : setPhase("paused","Paused after 5 seconds of silence. Resume, send or cancel."),
    clip=>ask(clip),
    ()=>setPhase("idle","Microphone unavailable. Allow access in Chrome or Edge, or type instead.")
  );
};
$("discard").onclick = () => {
  cancelVoice();
  setPhase("idle","Recording cancelled.");
};
signIn("session");
