import os
import json
import time
import threading
import urllib.request
import urllib.error
from datetime import datetime
from flask import Blueprint, request, jsonify

site_chat = Blueprint("site_chat", __name__)
_db = None
_rate_lock = threading.Lock()
_rate = {}

def configure_site_chat(db_factory):
    global _db
    _db = db_factory

def _fallback_reply(message, products):
    text = message.casefold()
    if any(x in text for x in ["parar", "cancelar", "não quero", "nao quero"]):
        return "Tudo bem! Não vou insistir. Se quiser voltar a conversar, é só mandar uma nova mensagem."
    if any(x in text for x in ["preço", "preco", "valor", "quanto custa"]):
        return "Os preços e condições podem mudar. Abra a página do treinamento que te interessa para conferir o valor atualizado antes de comprar."
    if any(x in text for x in ["garantia", "ganhar dinheiro", "renda", "vender", "vendas"]):
        return "Não existe garantia de renda ou vendas. Os resultados dependem de vários fatores, como prática, estratégia, tempo e demanda. Posso explicar os treinamentos sem prometer resultados."
    if any(x in text for x in ["tiktok", "shop", "afiliad"]):
        return "O TikTok Shop permite que criadores e afiliados divulguem produtos. Vale entender como funcionam a escolha dos produtos, os vídeos, os links e as comissões. Quer conhecer a página explicativa do treinamento?"
    if any(x in text for x in ["vídeo", "video", "3d", "inteligência artificial", "inteligencia artificial", "ia"]):
        return "Temos uma apresentação sobre criação de vídeos com IA e recursos 3D. Posso te mostrar a página do Código das Views para você avaliar o conteúdo."
    if any(x in text for x in ["curso", "treinamento", "opções", "opcoes", "produtos"]):
        names = ", ".join(p["name"] for p in products[:4]) or "os treinamentos em destaque no site"
        return "Posso te ajudar a conhecer as opções: " + names + ". Qual assunto você quer aprender primeiro?"
    return "Posso ajudar com dúvidas sobre os treinamentos, afiliados, TikTok Shop e criação de conteúdo. O que você gostaria de entender?"

def _ai_reply(message, history, products):
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        return _fallback_reply(message, products)
    catalog = []
    for p in products:
        catalog.append({
            "name": p["name"],
            "price": p["price"],
            "description": "Consulte a página do treinamento para detalhes e condições atualizadas."
        })
    prompt = (
        "Você é a assistente virtual da PHB IA, um site brasileiro que apresenta treinamentos digitais. "
        "Seja clara, natural, acolhedora e breve em português brasileiro. Primeiro responda à dúvida real; "
        "faça no máximo uma pergunta útil. Não prometa renda, vendas, emprego, viralização ou resultados. "
        "Não invente conteúdo, preço, bônus, garantia ou depoimentos. Os preços podem mudar: oriente a conferir "
        "a página/checkout. Não pressione, não crie urgência e não envie links de afiliado sem interesse explícito. "
        "Se perguntarem se é humana, diga que é uma assistente virtual. Se a pessoa pedir para parar, respeite. "
        "Quando recomendar um treinamento, identifique-o pelo nome e diga que o site pode receber comissão "
        "se a pessoa comprar por um link de afiliado. Catálogo disponível: " + json.dumps(catalog, ensure_ascii=False)
    )
    messages = [{"role": "system", "content": prompt}]
    for item in history[-8:]:
        if isinstance(item, dict) and item.get("role") in ("user", "assistant"):
            content = str(item.get("content", ""))[:1200]
            if content:
                messages.append({"role": item["role"], "content": content})
    messages.append({"role": "user", "content": message})
    body = {"model": os.environ.get("OPENAI_MODEL", "gpt-4.1-mini").strip(),
            "messages": messages, "temperature": 0.45, "max_tokens": 240}
    req = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
        method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8"))
        answer = data["choices"][0]["message"]["content"].strip()
        return answer[:1800] if answer else _fallback_reply(message, products)
    except Exception:
        return _fallback_reply(message, products)

@site_chat.post("/api/site-chat")
def site_chat_message():
    if _db is None:
        return jsonify({"error": "Chat temporariamente indisponível."}), 503
    payload = request.get_json(silent=True) or {}
    message = str(payload.get("message", "")).strip()
    if not message or len(message) > 1200:
        return jsonify({"error": "Escreva uma mensagem de até 1.200 caracteres."}), 400
    ip = request.remote_addr or "unknown"
    now = time.time()
    with _rate_lock:
        recent = [stamp for stamp in _rate.get(ip, []) if now - stamp < 600]
        if len(recent) >= 12:
            _rate[ip] = recent
            return jsonify({"error": "Você enviou várias mensagens em pouco tempo. Aguarde alguns minutos."}), 429
        recent.append(now)
        _rate[ip] = recent
    conn = _db()
    try:
        products = conn.execute("SELECT name, price, link FROM products ORDER BY id DESC LIMIT 8").fetchall()
        history = payload.get("history", [])
        if not isinstance(history, list):
            history = []
        answer = _ai_reply(message, history, products)
        conn.execute(
            "INSERT INTO conversations(channel,context,inbound,reply,created_at) VALUES(?,?,?,?,?)",
            ("Chat do site", "Atendimento iniciado pelo visitante", message[:1200], answer[:1800],
             datetime.now().isoformat(timespec="seconds"))
        )
        conn.commit()
        return jsonify({"reply": answer, "mode": "ia" if os.environ.get("OPENAI_API_KEY", "").strip() else "basico"})
    except Exception:
        conn.rollback()
        return jsonify({"error": "Não consegui responder agora. Tente novamente em instantes."}), 500
    finally:
        conn.close()
