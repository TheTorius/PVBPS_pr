"use strict";

const el = id => document.getElementById(id);
let state = null;
let connected = false;
let sending = false;

function updateButton() {
  el("run").disabled = sending || !connected || !state?.online || state.phase === "running";
}

function showOutput(packet) {
  const screen = el("screen");
  const output = el("output");
  const follow = packet.reset || screen.scrollHeight - screen.scrollTop - screen.clientHeight < 30;
  if (packet.reset) {
    output.replaceChildren();
    el("trimmed").hidden = !packet.truncated;
    el("error").hidden = true;
  }
  for (const [stream, text] of packet.output) {
    const chunk = document.createElement("span");
    chunk.className = stream;
    chunk.textContent = text;
    output.append(chunk);
    if (output.childElementCount > 128) {
      output.firstElementChild.remove();
      el("trimmed").hidden = false;
    }
  }
  el("empty").hidden = output.hasChildNodes();
  el("empty").textContent = packet.phase === "idle" ? "Zde se zobrazí výstup spuštěné akce." :
    packet.phase === "running" ? "Čeká na výstup…" : "Skript neposlal žádný výstup.";
  if (follow) screen.scrollTop = screen.scrollHeight;
}

const events = new EventSource("/api/events");
events.onmessage = event => {
  const packet = JSON.parse(event.data);
  connected = true;
  if (JSON.stringify(state?.actions) !== JSON.stringify(packet.actions)) {
    el("actions").replaceChildren();
    for (const action of packet.actions) {
      const choice = document.createElement("button");
      choice.type = "button";
      choice.textContent = action;
      choice.onclick = () => { el("action").value = action; el("action").focus(); };
      el("actions").append(choice);
    }
    el("choices").hidden = !packet.actions.length;
  }
  state = packet;
  el("connection").textContent = packet.online ? "Klient připojen" : "Klient odpojen";
  el("connection").classList.toggle("online", packet.online);
  const phase = {idle: "Čeká na akci", running: "Běží", disconnected: "Spojení přerušeno", finished: "Kód " + packet.code};
  el("phase").textContent = [packet.action, phase[packet.phase]].filter(Boolean).join(" · ");
  showOutput(packet);
  updateButton();
};
events.onerror = () => {
  connected = false;
  el("connection").textContent = "Obnovování spojení…";
  el("connection").classList.remove("online");
  updateButton();
};

el("command").onsubmit = async event => {
  event.preventDefault();
  if (el("run").disabled) return;
  sending = true;
  updateButton();
  el("error").hidden = true;
  try {
    const entered = el("action").value;
    const action = state.actions.includes(entered) ? entered : entered.trim();
    const response = await fetch("/api/run", {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-Dashboard": "1"},
      body: JSON.stringify({action}),
    });
    if (!response.ok) {
      const detail = (await response.json()).detail;
      throw new Error(typeof detail === "string" ? detail : "Akci se nepodařilo odeslat.");
    }
  } catch (error) {
    el("error").textContent = error.message;
    el("error").hidden = false;
  } finally {
    sending = false;
    updateButton();
  }
};
