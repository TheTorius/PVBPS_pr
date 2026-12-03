"use strict";

(() => {
  const form = document.getElementById("reward-form");
  const select = document.getElementById("reward-player");
  const text = document.getElementById("reward-text");
  const button = document.getElementById("award");
  const status = document.getElementById("reward-status");
  const error = document.getElementById("reward-error");
  let players = [];
  let sending = false;
  let available = false;

  function showPlayer() {
    const player = players.find(item => item.name === select.value);
    button.disabled = !available || sending || !player || player.reward?.status === "pending";
    if (!available) {
      status.textContent = "Stav odměn se nepodařilo načíst.";
    } else if (player) {
      const delivery = {pending: "Čeká na uložení", saved: "Hra potvrdila uložení", failed: "Zápis souboru selhal"};
      const connection = player.online ? "Hra připojena." : "Hra odpojena.";
      status.textContent = player.reward
        ? connection + " " + delivery[player.reward.status] + " · " + player.reward.text
        : connection + " Zatím bez odměny.";
    } else {
      status.textContent = "Pro přidělování odměn nastav na serveru REWARD_TOKENS.";
    }
  }

  async function refresh() {
    try {
      const response = await fetch("/api/rewards", {cache: "no-store"});
      if (!response.ok) throw new Error();
      const next = await response.json();
      const names = next.map(item => item.name);
      if (JSON.stringify(names) !== JSON.stringify(players.map(item => item.name))) {
        const selected = select.value;
        select.replaceChildren(...names.map(name => new Option(name, name)));
        if (names.includes(selected)) select.value = selected;
      }
      players = next;
      form.hidden = !players.length;
      available = true;
    } catch {
      available = false;
    }
    showPlayer();
  }

  select.onchange = showPlayer;
  form.onsubmit = async event => {
    event.preventDefault();
    if (button.disabled) return;
    sending = true;
    error.hidden = true;
    showPlayer();
    try {
      const response = await fetch("/api/rewards", {
        method: "POST",
        headers: {"Content-Type": "application/json", "X-Dashboard": "1"},
        body: JSON.stringify({player: select.value, text: text.value}),
      });
      if (!response.ok) {
        const body = await response.json();
        throw new Error(typeof body.detail === "string" ? body.detail : "Odměnu se nepodařilo přidělit.");
      }
      text.value = "";
    } catch (err) {
      error.textContent = err.message;
      error.hidden = false;
    } finally {
      await refresh();
      sending = false;
      showPlayer();
    }
  };

  async function poll() {
    await refresh();
    window.setTimeout(poll, 3000);
  }
  poll();
})();
