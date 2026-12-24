(() => {
  const panel = document.getElementById("phb-chat-panel");
  const launch = document.getElementById("phb-chat-launch");
  const close = document.getElementById("phb-chat-close");
  const form = document.getElementById("phb-chat-form");
  const input = document.getElementById("phb-chat-input");
  const send = document.getElementById("phb-chat-send");
  const messages = document.getElementById("phb-chat-messages");
  if (!panel || !launch || !form) return;
  let history = [];
  const addMessage = (text, who, extra = "") => {
    const node = document.createElement("div");
    node.className = "phb-chat-msg " + who + (extra ? " " + extra : "");
    node.textContent = text;
    messages.appendChild(node);
    messages.scrollTop = messages.scrollHeight;
    return node;
  };
  const toggle = (open) => {
    panel.hidden = !open;
    launch.hidden = open;
    if (open) input.focus();
  };
  launch.addEventListener("click", () => toggle(true));
  close.addEventListener("click", () => toggle(false));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const message = input.value.trim();
    if (!message || send.disabled) return;
    addMessage(message, "user");
    input.value = "";
    send.disabled = true;
    send.textContent = "…";
    const waiting = addMessage("Estou pensando…", "bot");
    try {
      const response = await fetch("/api/site-chat", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({message, history})
      });
      const data = await response.json();
      waiting.remove();
      if (!response.ok) throw new Error(data.error || "Não foi possível responder.");
      addMessage(data.reply, "bot");
      history.push({role: "user", content: message}, {role: "assistant", content: data.reply});
      history = history.slice(-12);
    } catch (error) {
      waiting.remove();
      addMessage(error.message || "Falha de conexão. Tente novamente.", "bot", "error");
    } finally {
      send.disabled = false;
      send.textContent = "Enviar";
      input.focus();
    }
  });
})();