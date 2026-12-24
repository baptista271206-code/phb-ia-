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
  let greeted = false;

  const addMessage = (text, who, extra = "") => {
    const node = document.createElement("div");
    node.className = "phb-chat-msg " + who + (extra ? " " + extra : "");
    node.textContent = text;
    messages.appendChild(node);
    messages.scrollTop = messages.scrollHeight;
    return node;
  };

  const addQuickReplies = () => {
    if (greeted) return;
    greeted = true;
    const wrap = document.createElement("div");
    wrap.className = "phb-chat-quick";
    [
      ["Quero aprender sobre afiliados", "Quero entender como funciona trabalhar com afiliados."],
      ["Quero criar vídeos com IA", "Quero aprender a criar vídeos com inteligência artificial e 3D."],
      ["Ainda estou explorando", "Ainda não sei qual caminho combina comigo."]
    ].forEach(([label, value]) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "phb-chat-quick-btn";
      button.textContent = label;
      button.addEventListener("click", () => {
        input.value = value;
        form.requestSubmit();
        wrap.remove();
      });
      wrap.appendChild(button);
    });
    messages.appendChild(wrap);
  };

  const toggle = (open) => {
    panel.hidden = !open;
    launch.hidden = open;
    if (open) {
      input.focus();
      addQuickReplies();
    }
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
    const waiting = addMessage("Rosa tá pensando…", "bot");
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
