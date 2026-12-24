import os
import sqlite3
import hashlib
import hmac
import time
import json
import urllib.request
import urllib.error
from urllib.parse import quote_plus
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, flash, session

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()

class HybridRow(dict):
    def __init__(self, names, values):
        super().__init__(zip(names, values))
        self._values = values

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)

def hybrid_row(cursor, values):
    return HybridRow([column.name for column in cursor.description], values)

class PostgresConnection:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, sql, params=()):
        return self.connection.execute(sql.replace("?", "%s"), params)

    def executescript(self, script):
        script = script.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY")
        for statement in script.split(";"):
            if statement.strip():
                self.connection.execute(statement)

    def commit(self):
        self.connection.commit()

    def close(self):
        self.connection.close()

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY")
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=os.environ.get("RENDER") == "true")
DB_PATH = os.environ.get("DB_PATH", "phb_ia.db")
DEFAULT_LINK = ""

def db():
    if DATABASE_URL:
        import psycopg
        url = DATABASE_URL.replace("postgres://", "postgresql://", 1)
        connection = psycopg.connect(url, row_factory=hybrid_row)
        return PostgresConnection(connection)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = db()
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS products (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        price REAL DEFAULT 0,
        commission REAL DEFAULT 0,
        link TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS content (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        body TEXT NOT NULL,
        channel TEXT DEFAULT 'Não definido',
        status TEXT DEFAULT 'Rascunho',
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS metrics (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        clicks INTEGER DEFAULT 0,
        sales INTEGER DEFAULT 0,
        commission REAL DEFAULT 0,
        note TEXT DEFAULT '',
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS cakto_orders (
        order_id TEXT PRIMARY KEY,
        event TEXT NOT NULL,
        status TEXT NOT NULL,
        amount REAL DEFAULT 0,
        commission REAL DEFAULT 0,
        product_name TEXT DEFAULT '',
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS communities (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        platform TEXT DEFAULT '',
        topic TEXT DEFAULT '',
        rules TEXT DEFAULT '',
        risk TEXT DEFAULT 'Pendente',
        decision TEXT DEFAULT 'Aguardando revisão',
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS opportunity_assessments (
        opportunity_id INTEGER PRIMARY KEY,
        relevance INTEGER NOT NULL DEFAULT 0,
        questions INTEGER NOT NULL DEFAULT 0,
        activity INTEGER NOT NULL DEFAULT 0,
        promotion_allowed TEXT NOT NULL DEFAULT 'incerto',
        risk_signal TEXT NOT NULL DEFAULT 'nenhum',
        score INTEGER NOT NULL DEFAULT 0,
        recommendation TEXT NOT NULL DEFAULT 'Pendente',
        rationale TEXT DEFAULT '',
        assessed_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS research_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        topic TEXT NOT NULL,
        result_count INTEGER DEFAULT 0,
        status TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS prospects (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        platform TEXT DEFAULT '',
        url TEXT NOT NULL UNIQUE,
        snippet TEXT DEFAULT '',
        intent TEXT DEFAULT '',
        score INTEGER DEFAULT 0,
        status TEXT DEFAULT 'Para revisar',
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS conversations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        channel TEXT DEFAULT '',
        context TEXT DEFAULT '',
        inbound TEXT NOT NULL,
        reply TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS telegram_destinations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id TEXT NOT NULL UNIQUE,
        label TEXT NOT NULL,
        consent_note TEXT NOT NULL,
        active INTEGER DEFAULT 1,
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS telegram_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        destination_id INTEGER NOT NULL,
        message TEXT NOT NULL,
        status TEXT NOT NULL,
        telegram_message_id TEXT DEFAULT '',
        error TEXT DEFAULT '',
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS meta_message_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        channel TEXT NOT NULL,
        recipient_id TEXT NOT NULL,
        message TEXT NOT NULL,
        status TEXT NOT NULL,
        response_note TEXT DEFAULT '',
        created_at TEXT NOT NULL
    );
        CREATE TABLE IF NOT EXISTS meta_inbound (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        message_id TEXT NOT NULL UNIQUE,
        channel TEXT NOT NULL,
        sender_id TEXT NOT NULL,
        message TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'Recebida',
        reply TEXT DEFAULT '',
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS meta_optouts (
        channel TEXT NOT NULL,
        sender_id TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY(channel, sender_id)
    );
    CREATE TABLE IF NOT EXISTS opportunities (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        platform TEXT DEFAULT '',
        url TEXT NOT NULL,
        note TEXT DEFAULT '',
        status TEXT DEFAULT 'Para avaliar',
        created_at TEXT NOT NULL
    );
    """)
    count = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
    if count == 0:
        conn.execute(
            "INSERT INTO products(name, price, commission, link, created_at) VALUES(?,?,?,?,?)",
            ("Curso TikTok Shop", 264.00, 60.0, DEFAULT_LINK, datetime.now().isoformat(timespec="seconds"))
        )
    conn.commit()
    conn.close()

def totals():
    conn = db()
    m = conn.execute("SELECT COALESCE(SUM(clicks),0) clicks, COALESCE(SUM(sales),0) sales, COALESCE(SUM(commission),0) commission FROM metrics").fetchone()
    cakto = conn.execute("SELECT COALESCE(SUM(CASE WHEN status='paid' THEN 1 ELSE 0 END),0) sales, COALESCE(SUM(CASE WHEN status='paid' THEN commission ELSE 0 END),0) commission FROM cakto_orders").fetchone()
    p = conn.execute("SELECT COUNT(*) n FROM products").fetchone()["n"]
    c = conn.execute("SELECT COUNT(*) n FROM content").fetchone()["n"]
    conn.close()
    return {"clicks": m["clicks"], "sales": m["sales"] + cakto["sales"], "commission": m["commission"] + cakto["commission"], "products": p, "contents": c}

def make_copy(style, audience, product, link, channel=""):
    """
    Gera rascunhos de aquisição orgânica: gancho, valor prático e CTA para a página
    informativa da PHB IA. Nunca publica automaticamente nem expõe checkout bruto.
    """
    name = (product or "treinamento").strip()
    audience = (audience or "pessoas começando no marketing digital").strip()
    channel_text = (channel or "").lower()
    product_text = name.lower()
    if "tiktok" in product_text:
        slug = "tiktok-shop"
    elif "view" in product_text:
        slug = "codigo-das-views"
    elif "primeira" in product_text or "venda" in product_text:
        slug = "primeira-venda"
    else:
        slug = "primeira-venda"
    base_url = os.environ.get("PHB_PUBLIC_URL", "https://phb-ia.onrender.com").rstrip("/")
    landing = base_url + "/treinamento/" + slug

    if any(word in channel_text for word in ("reels", "tiktok", "shorts", "vídeo", "video")):
        return (
            "ROTEIRO CURTO (20–30s)\\n"
            "Gancho: Você está tentando aprender sobre " + name + " e não sabe por onde começar?\\n"
            "Cena 1: Antes de escolher qualquer treinamento, entenda o que você quer aprender.\\n"
            "Cena 2: Compare conteúdo, preço, suporte, requisitos e política de reembolso.\\n"
            "Cena 3: Desconfie de promessas de dinheiro fácil; resultado não é garantido.\\n"
            "Fechamento: Organizei uma apresentação independente para você pesquisar com calma. Link na bio.\\n\\n"
            "LEGENDA\\n"
            "Para " + audience + ": informação antes da compra. Conheça a apresentação de " + name +
            " na PHB IA: " + landing + "\\n"
            "Divulgação: a PHB IA pode receber comissão se houver compra elegível pelo link da página.\\n"
            "#marketingdigital #afiliados #aprendizado"
        )
    if any(word in channel_text for word in ("facebook", "grupo", "comunidade", "reddit")):
        return (
            "POST DE CONVERSA (publique somente se as regras permitirem divulgação)\\n"
            "Uma dúvida comum de quem está começando: como avaliar um treinamento sem cair em promessa exagerada?\\n\\n"
            "Eu começaria por cinco pontos: conteúdo programático, preço total, suporte, requisitos e reembolso. "
            "Também vale conferir se o assunto combina com seu momento e sua rotina.\\n\\n"
            "Preparei uma apresentação independente sobre " + name +
            " com pontos para conferir antes de decidir: " + landing + "\\n"
            "Transparência: esse é um link de afiliado; a PHB IA pode receber comissão por compra elegível. "
            "Se o grupo não permitir links ou divulgação, não publique este CTA."
        )
    return (
        "LEGENDA / POST\\n"
        "Gancho: Quer entender melhor " + name + " antes de tomar uma decisão?\\n\\n"
        "Não comece pela promessa. Comece pelas perguntas certas: o que está incluído, quanto custa, "
        "que suporte existe, quais são os requisitos e como funciona o reembolso?\\n\\n"
        "Preparei uma apresentação independente para " + audience +
        " consultar essas informações com calma: " + landing + "\\n\\n"
        "A PHB IA pode receber comissão por compras elegíveis realizadas pelo link da página. "
        "Não há promessa de renda, vendas ou resultados.\\n"
        "#marketingdigital #afiliados #conteudodigital"
    )

@app.before_request
def require_login():
    if request.endpoint in ("health", "public_home", "training_page", "about", "login", "logout", "static", "meta_webhook", "site_chat.site_chat_message"):
        return None
    username = os.environ.get("PHB_USERNAME", "").strip()
    password = os.environ.get("PHB_PASSWORD", "")
    if not username or not password or not app.secret_key:
        return render_template("login.html", setup_required=True), 503
    if not session.get("phb_authenticated"):
        return redirect(url_for("login", next=request.path))
    return None


@app.route("/login", methods=["GET", "POST"])
def login():
    username = os.environ.get("PHB_USERNAME", "").strip()
    password = os.environ.get("PHB_PASSWORD", "")
    setup_required = not username or not password or not app.secret_key
    if request.method == "POST" and not setup_required:
        supplied_user = request.form.get("username", "")
        supplied_password = request.form.get("password", "")
        if hmac.compare_digest(supplied_user, username) and hmac.compare_digest(supplied_password, password):
            session.clear()
            session["phb_authenticated"] = True
            destination = request.args.get("next", "")
            if not destination.startswith("/") or destination.startswith("//"):
                destination = url_for("index")
            return redirect(destination)
        flash("Usuário ou senha incorretos.", "error")
    return render_template("login.html", setup_required=setup_required)


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/")
def public_home():
    return render_template("public.html")


@app.route("/treinamento/<slug>")
def training_page(slug):
    if slug == "codigo-das-views":
        return render_template("codigo_das_views.html")
    if slug == "tiktok-shop":
        return render_template("tiktok_shop.html")
    if slug == "primeira-venda":
        return render_template("primeira_venda.html")
    return "Página não encontrada", 404


@app.route("/dashboard")
def index():
    conn = db()
    products = conn.execute("SELECT * FROM products ORDER BY id DESC").fetchall()
    contents = conn.execute("SELECT * FROM content ORDER BY id DESC LIMIT 5").fetchall()
    communities = conn.execute("SELECT * FROM communities ORDER BY id DESC LIMIT 5").fetchall()
    conn.close()
    return render_template("index.html", stats=totals(), products=products, contents=contents, communities=communities)

@app.route("/products", methods=["GET", "POST"])
def products():
    conn = db()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        link = request.form.get("link", "").strip()
        try:
            price = float(request.form.get("price", "0").replace(",", "."))
            commission = float(request.form.get("commission", "0").replace(",", "."))
        except ValueError:
            flash("Preço e comissão precisam ser números.", "error")
            conn.close()
            return redirect(url_for("products"))
        if not name or not link.startswith(("https://", "http://")):
            flash("Informe o nome e um link válido começando com http:// ou https://.", "error")
        else:
            conn.execute("INSERT INTO products(name,price,commission,link,created_at) VALUES(?,?,?,?,?)",
                         (name, price, commission, link, datetime.now().isoformat(timespec="seconds")))
            conn.commit()
            flash("Produto cadastrado.", "success")
        conn.close()
        return redirect(url_for("products"))
    rows = conn.execute("SELECT * FROM products ORDER BY id DESC").fetchall()
    conn.close()
    return render_template("products.html", products=rows)

@app.route("/content", methods=["GET", "POST"])
def content():
    conn = db()
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        product_id = request.form.get("product_id")
        style = request.form.get("style", "direto")
        audience = request.form.get("audience", "Pessoas interessadas em aprender sobre afiliados")
        channel = request.form.get("channel", "Não definido")
        product = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        if not product or not title:
            flash("Escolha um produto e dê um título ao conteúdo.", "error")
        else:
            body = make_copy(style, audience, product["name"], product["link"], channel)
            conn.execute("INSERT INTO content(title,body,channel,status,created_at) VALUES(?,?,?,?,?)",
                         (title, body, channel, "Rascunho", datetime.now().isoformat(timespec="seconds")))
            conn.commit()
            flash("Rascunho criado. Revise antes de publicar.", "success")
        conn.close()
        return redirect(url_for("content"))
    products = conn.execute("SELECT * FROM products ORDER BY id DESC").fetchall()
    contents = conn.execute("SELECT * FROM content ORDER BY id DESC").fetchall()
    conn.close()
    return render_template("content.html", products=products, contents=contents)

@app.route("/content/<int:item_id>/status", methods=["POST"])
def content_status(item_id):
    status = request.form.get("status", "Rascunho")
    if status not in ["Rascunho", "Aprovado manualmente", "Publicado manualmente", "Arquivado"]:
        status = "Rascunho"
    conn = db()
    conn.execute("UPDATE content SET status=? WHERE id=?", (status, item_id))
    conn.commit()
    conn.close()
    flash("Status atualizado.", "success")
    return redirect(url_for("content"))

@app.route("/results", methods=["GET", "POST"])
def results():
    conn = db()
    if request.method == "POST":
        try:
            clicks = max(0, int(request.form.get("clicks", 0)))
            sales = max(0, int(request.form.get("sales", 0)))
            commission = max(0, float(request.form.get("commission", 0).replace(",", ".")))
        except ValueError:
            flash("Use números válidos para registrar os resultados.", "error")
            conn.close()
            return redirect(url_for("results"))
        note = request.form.get("note", "").strip()
        conn.execute("INSERT INTO metrics(clicks,sales,commission,note,created_at) VALUES(?,?,?,?,?)",
                     (clicks, sales, commission, note, datetime.now().isoformat(timespec="seconds")))
        conn.commit()
        flash("Resultado registrado.", "success")
        conn.close()
        return redirect(url_for("results"))
    rows = conn.execute("SELECT * FROM metrics ORDER BY id DESC").fetchall()
    cakto_rows = conn.execute("SELECT * FROM cakto_orders ORDER BY created_at DESC LIMIT 20").fetchall()
    conn.close()
    return render_template("results.html", metrics=rows, cakto_orders=cakto_rows, stats=totals())


def _classify_public_result(title, snippet):
    text = (str(title) + " " + str(snippet)).lower()
    risk_terms = ["golpe", "fraude", "pirâmide", "renda garantida", "dinheiro fácil", "esquema ilegal"]
    if any(term in text for term in risk_terms):
        return "Sinal de risco — revisar", 0
    intent_terms = ["como começar", "como funciona", "dúvida", "alguém sabe", "vale a pena",
                    "afiliado", "afiliados", "tiktok shop", "comissão", "curso", "não sei"]
    questions = ["como ", "alguém", "dúvida", "vale a pena", "?", "não sei"]
    score = sum(1 for term in intent_terms if term in text)
    if any(term in text for term in questions):
        score += 2
    if score >= 5:
        label = "Intenção de aprendizado provável"
    elif score >= 2:
        label = "Interesse relacionado"
    else:
        label = "Relevância baixa"
    return label, min(score, 10)


def _tavily_search(query):
    api_key = os.environ.get("TAVILY_API_KEY", "").strip()
    payload = {
        "query": query,
        "topic": "general",
        "search_depth": "basic",
        "max_results": 8,
        "include_answer": False,
        "include_raw_content": False
    }
    if api_key:
        payload["api_key"] = api_key
    req = urllib.request.Request(
        "https://api.tavily.com/search",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=25) as response:
        data = json.loads(response.read().decode("utf-8"))
    return data.get("results", [])


def _adaptive_reply(context, inbound):
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("Falta configurar OPENAI_API_KEY para ativar a análise conversacional.")
    model = os.environ.get("OPENAI_MODEL", "gpt-4.1-mini").strip()
    prompt = (
        "Você é o assistente de relacionamento da PHB IA, que divulga como afiliado um treinamento "
        "sobre TikTok Shop. Responda em português brasileiro, com naturalidade e sem pressão. "
        "Entenda a intenção, responda primeiro à dúvida concreta, faça no máximo uma pergunta útil "
        "e adapte a linguagem ao nível de conhecimento da pessoa. Não prometa renda, vendas ou resultados; "
        "não invente detalhes do curso; não use falsa urgência, depoimentos ou escassez. "
        "Não apresente o link nem o curso se a pessoa não demonstrar interesse ou se não for pertinente. "
        "Se houver interesse explícito, você pode sugerir que ela veja os detalhes do treinamento, "
        "avisando que o remetente pode receber comissão pelo link. Se a pessoa recusar ou pedir para parar, "
        "encerre com respeito. Gere somente a resposta sugerida, sem análise interna."
    )
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": "Contexto opcional: " + (context or "Sem contexto adicional.") +
             "\nMensagem recebida: " + inbound}
        ],
        "temperature": 0.5,
        "max_tokens": 260
    }
    req = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + api_key},
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=30) as response:
        data = json.loads(response.read().decode("utf-8"))
    return data["choices"][0]["message"]["content"].strip()


@app.route("/prospecting")
def prospecting():
    conn = db()
    rows = conn.execute("SELECT * FROM prospects ORDER BY id DESC LIMIT 40").fetchall()
    runs = conn.execute("SELECT * FROM research_runs ORDER BY id DESC LIMIT 10").fetchall()
    conversations = conn.execute("SELECT * FROM conversations ORDER BY id DESC LIMIT 10").fetchall()
    counts = {
        "prospects": conn.execute("SELECT COUNT(*) n FROM prospects").fetchone()["n"],
        "high_intent": conn.execute("SELECT COUNT(*) n FROM prospects WHERE score >= 5 AND status != 'Descartado'").fetchone()["n"],
        "conversations": conn.execute("SELECT COUNT(*) n FROM conversations").fetchone()["n"]
    }
    conn.close()
    return render_template(
        "prospecting.html", prospects=rows, runs=runs, conversations=conversations, counts=counts,
        search_ready=True,
        search_mode=("Chave própria" if os.environ.get("TAVILY_API_KEY", "").strip() else "Busca compartilhada"),
        ai_ready=bool(os.environ.get("OPENAI_API_KEY", "").strip())
    )


@app.route("/prospecting/search", methods=["POST"])
def prospecting_search():
    topic = request.form.get("topic", "TikTok Shop afiliados para iniciantes").strip()[:180]
    if not topic:
        flash("Informe um tema para pesquisar.", "error")
        return redirect(url_for("prospecting"))
    # Pesquisa apenas resultados publicamente indexados. Reddit foi removido
    # deste fluxo comercial até existir autorização expressa da plataforma.
    queries = [
        'site:facebook.com/groups "' + topic + '" (dúvida OR como começar OR afiliado)',
        'site:facebook.com "' + topic + '" (grupo OR comunidade OR afiliados) Brasil',
        'site:youtube.com "' + topic + '" (como funciona OR iniciantes OR dúvidas)',
        'site:instagram.com "' + topic + '" (TikTok Shop OR afiliados OR loja)',
        '"' + topic + '" (comunidade OR dúvidas OR afiliados) Brasil'
    ]
    conn = db()
    added = 0
    try:
        for query in queries:
            for item in _tavily_search(query):
                title = str(item.get("title") or "Discussão pública")[:240]
                url = str(item.get("url") or "").strip()
                snippet = str(item.get("content") or "")[:1200]
                if not url.startswith("https://"):
                    continue
                host = url.split("/")[2].lower() if len(url.split("/")) > 2 else "Web"
                platform = "Reddit" if "reddit.com" in host else ("YouTube" if "youtube.com" in host else ("Facebook" if "facebook.com" in host else "Web"))
                intent, score = _classify_public_result(title, snippet)
                conn.execute(
                    """INSERT INTO prospects(title,platform,url,snippet,intent,score,status,created_at)
                    VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(url) DO NOTHING""",
                    (title, platform, url, snippet, intent, score, "Para revisar",
                     datetime.now().isoformat(timespec="seconds"))
                )
                added += 1
        # Prepara um rascunho educativo local para revisão; nunca publica nem envia
        # mensagens para terceiros automaticamente.
        product = conn.execute("SELECT * FROM products ORDER BY id DESC LIMIT 1").fetchone()
        draft_title = "Conteúdo educativo: " + topic[:130]
        if product:
            exists = conn.execute("SELECT 1 FROM content WHERE title=? AND created_at LIKE ?",
                                  (draft_title, datetime.now().date().isoformat() + "%")).fetchone()
            if not exists:
                draft_body = make_copy("educativo", "Pessoas pesquisando sobre " + topic,
                                       product["name"], product["link"])
                conn.execute(
                    "INSERT INTO content(title,body,channel,status,created_at) VALUES(?,?,?,?,?)",
                    (draft_title, draft_body, "A definir", "Rascunho", datetime.now().isoformat(timespec="seconds"))
                )
        conn.execute(
            "INSERT INTO research_runs(topic,result_count,status,created_at) VALUES(?,?,?,?)",
            (topic, added, "Concluída" if added else "Sem resultados novos", datetime.now().isoformat(timespec="seconds"))
        )
        conn.commit()
        flash(f"Rodada concluída: {added} resultados processados e um rascunho educativo preparado para revisão. Nada foi publicado ou enviado.", "success")
    except Exception as exc:
        conn.execute(
            "INSERT INTO research_runs(topic,result_count,status,created_at) VALUES(?,?,?,?)",
            (topic, added, "Falhou: " + str(exc)[:180], datetime.now().isoformat(timespec="seconds"))
        )
        conn.commit()
        flash("A pesquisa não foi concluída: " + str(exc), "error")
    conn.close()
    return redirect(url_for("prospecting"))


@app.route("/prospecting/reply", methods=["POST"])
def prospecting_reply():
    inbound = request.form.get("inbound", "").strip()[:3000]
    context = request.form.get("context", "").strip()[:1000]
    channel = request.form.get("channel", "Conversa autorizada").strip()[:80]
    if not inbound:
        flash("Cole uma mensagem recebida para a IA analisar.", "error")
        return redirect(url_for("prospecting"))
    try:
        reply = _adaptive_reply(context, inbound)
        conn = db()
        conn.execute(
            "INSERT INTO conversations(channel,context,inbound,reply,created_at) VALUES(?,?,?,?,?)",
            (channel, context, inbound, reply, datetime.now().isoformat(timespec="seconds"))
        )
        conn.commit()
        conn.close()
        flash("Resposta sugerida pela IA e salva no histórico. Ela não foi enviada.", "success")
    except Exception as exc:
        flash("Não foi possível gerar a resposta: " + str(exc), "error")
    return redirect(url_for("prospecting"))


@app.route("/prospects/<int:item_id>/status", methods=["POST"])
def prospect_status(item_id):
    status = request.form.get("status", "Para revisar")
    if status not in ["Para revisar", "Interessado", "Descartado", "Conversa iniciada"]:
        status = "Para revisar"
    conn = db()
    conn.execute("UPDATE prospects SET status=? WHERE id=?", (status, item_id))
    conn.commit()
    conn.close()
    flash("Status atualizado.", "success")
    return redirect(url_for("prospecting"))



def _telegram_api(method, payload=None):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("Configure TELEGRAM_BOT_TOKEN nas variáveis privadas do Render.")
    req = urllib.request.Request(
        "https://api.telegram.org/bot" + token + "/" + method,
        data=json.dumps(payload or {}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError("Telegram recusou a operação: " + detail)
    if not data.get("ok"):
        raise RuntimeError("Telegram API: " + str(data.get("description", "erro desconhecido")))
    return data.get("result", {})


@app.route("/telegram", methods=["GET", "POST"])
def telegram():
    if request.method == "POST":
        action = request.form.get("action", "")
        conn = db()
        try:
            if action == "add":
                chat_id = request.form.get("chat_id", "").strip()
                label = request.form.get("label", "").strip()[:100]
                consent_note = request.form.get("consent_note", "").strip()[:500]
                if not chat_id or len(chat_id) > 80 or not label or not consent_note or request.form.get("consent") != "yes":
                    raise RuntimeError("Informe chat ID, identificação, como a pessoa autorizou o contato e confirme a autorização.")
                conn.execute(
                    "INSERT INTO telegram_destinations(chat_id,label,consent_note,active,created_at) VALUES(?,?,?,?,?)",
                    (chat_id, label, consent_note, 1, datetime.now().isoformat(timespec="seconds"))
                )
                conn.commit()
                flash("Destino autorizado registrado. O bot só consegue enviar se a pessoa iniciou o bot ou se ele foi adicionado ao grupo.", "success")
            elif action == "send":
                destination_id = int(request.form.get("destination_id", "0"))
                message = request.form.get("message", "").strip()
                if request.form.get("approve") != "yes":
                    raise RuntimeError("Marque a aprovação manual antes de enviar.")
                if not message or len(message) > 4000:
                    raise RuntimeError("A mensagem precisa ter entre 1 e 4.000 caracteres.")
                dest = conn.execute("SELECT * FROM telegram_destinations WHERE id=? AND active=1", (destination_id,)).fetchone()
                if not dest:
                    raise RuntimeError("Destino não encontrado ou desativado.")
                result = _telegram_api("sendMessage", {"chat_id": dest["chat_id"], "text": message, "disable_web_page_preview": False})
                conn.execute(
                    "INSERT INTO telegram_messages(destination_id,message,status,telegram_message_id,error,created_at) VALUES(?,?,?,?,?,?)",
                    (destination_id, message, "Enviada", str(result.get("message_id", "")), "", datetime.now().isoformat(timespec="seconds"))
                )
                conn.commit()
                flash("Mensagem enviada para " + dest["label"] + ".", "success")
            elif action == "remove":
                destination_id = int(request.form.get("destination_id", "0"))
                conn.execute("UPDATE telegram_destinations SET active=0 WHERE id=?", (destination_id,))
                conn.commit()
                flash("Destino desativado; novos envios bloqueados.", "success")
            elif action == "test":
                bot = _telegram_api("getMe")
                flash("Conexão OK: @" + str(bot.get("username", "bot")) + ".", "success")
            else:
                raise RuntimeError("Ação não reconhecida.")
        except Exception as exc:
            conn.rollback()
            flash(str(exc)[:500], "error")
        finally:
            conn.close()
        return redirect(url_for("telegram"))
    conn = db()
    destinations = conn.execute("SELECT * FROM telegram_destinations WHERE active=1 ORDER BY id DESC").fetchall()
    history = conn.execute("""SELECT m.*, d.label FROM telegram_messages m
        LEFT JOIN telegram_destinations d ON d.id=m.destination_id ORDER BY m.id DESC LIMIT 15""").fetchall()
    conn.close()
    return render_template("telegram.html", destinations=destinations, history=history,
                           bot_configured=bool(os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()))


@app.route("/radar", methods=["GET", "POST"])
def radar():
    conn = db()
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        platform = request.form.get("platform", "").strip()
        url = request.form.get("url", "").strip()
        note = request.form.get("note", "").strip()
        if not title or not url.startswith(("https://", "http://")):
            flash("Informe um título e um endereço válido começando com http:// ou https://.", "error")
        else:
            conn.execute(
                "INSERT INTO opportunities(title,platform,url,note,status,created_at) VALUES(?,?,?,?,?,?)",
                (title, platform, url, note, "Para avaliar", datetime.now().isoformat(timespec="seconds"))
            )
            conn.commit()
            flash("Oportunidade salva no Radar.", "success")
        conn.close()
        return redirect(url_for("radar"))

    topic = request.args.get("topic", "TikTok Shop afiliados").strip()[:120]
    audience = request.args.get("audience", "pessoas interessadas em criar conteúdo e vender online").strip()[:120]
    phrase = f'"{topic}" {audience}'.strip()
    encoded = quote_plus(phrase)
    searches = [
        {"name": "Google", "url": "https://www.google.com/search?q=" + encoded, "description": "Páginas públicas, artigos e discussões"},
        {"name": "Reddit", "url": "https://www.reddit.com/search/?q=" + encoded, "description": "Discussões e dúvidas em comunidades"},
        {"name": "YouTube", "url": "https://www.youtube.com/results?search_query=" + encoded, "description": "Vídeos, comentários e temas recorrentes"},
        {"name": "TikTok", "url": "https://www.tiktok.com/search?q=" + encoded, "description": "Conteúdos públicos relacionados ao tema"}
    ]
    opportunities = conn.execute("""SELECT o.*, a.relevance, a.questions, a.activity,
        a.promotion_allowed, a.risk_signal, a.score, a.recommendation, a.rationale
        FROM opportunities o LEFT JOIN opportunity_assessments a ON a.opportunity_id=o.id
        ORDER BY o.id DESC LIMIT 50""").fetchall()
    conn.close()
    return render_template("radar.html", topic=topic, audience=audience, searches=searches, opportunities=opportunities)


@app.route("/opportunities/<int:item_id>/status", methods=["POST"])
def opportunity_status(item_id):
    status = request.form.get("status", "Para avaliar")
    allowed = ["Para avaliar", "Aprovada", "Descartada", "Já utilizada"]
    if status not in allowed:
        status = "Para avaliar"
    conn = db()
    conn.execute("UPDATE opportunities SET status=? WHERE id=?", (status, item_id))
    conn.commit()
    conn.close()
    flash("Status da oportunidade atualizado.", "success")
    return redirect(url_for("radar"))


@app.route("/opportunities/<int:item_id>/evaluate", methods=["POST"])
def evaluate_opportunity(item_id):
    def bounded_int(field, maximum):
        try:
            return max(0, min(maximum, int(request.form.get(field, "0"))))
        except (TypeError, ValueError):
            return 0

    relevance = bounded_int("relevance", 3)
    questions = bounded_int("questions", 3)
    activity = bounded_int("activity", 2)
    promotion_allowed = request.form.get("promotion_allowed", "incerto")
    risk_signal = request.form.get("risk_signal", "nenhum")
    if promotion_allowed not in ["sim", "nao", "incerto"]:
        promotion_allowed = "incerto"
    if risk_signal not in ["nenhum", "golpe", "odio_violencia", "ilegal_exploracao", "outro"]:
        risk_signal = "outro"

    score = relevance + questions + activity + (2 if promotion_allowed == "sim" else 0)
    if promotion_allowed != "sim" or risk_signal != "nenhum":
        recommendation = "Descartar / não divulgar"
        rationale = "Bloqueio: divulgação não confirmada como permitida ou sinal de risco identificado."
    elif score >= 8:
        recommendation = "Candidata à revisão humana"
        rationale = "Boa compatibilidade inicial. Revise as regras completas e aprove manualmente antes de qualquer participação."
    elif score >= 5:
        recommendation = "Observar / pesquisar mais"
        rationale = "Há sinais parciais de relevância; reúna mais contexto antes de decidir."
    else:
        recommendation = "Baixa prioridade"
        rationale = "Poucos sinais de compatibilidade neste momento."

    conn = db()
    exists = conn.execute("SELECT id FROM opportunities WHERE id=?", (item_id,)).fetchone()
    if not exists:
        conn.close()
        flash("Oportunidade não encontrada.", "error")
        return redirect(url_for("radar"))
    conn.execute(
        """INSERT INTO opportunity_assessments
        (opportunity_id,relevance,questions,activity,promotion_allowed,risk_signal,score,recommendation,rationale,assessed_at)
        VALUES(?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(opportunity_id) DO UPDATE SET
        relevance=excluded.relevance,questions=excluded.questions,activity=excluded.activity,
        promotion_allowed=excluded.promotion_allowed,risk_signal=excluded.risk_signal,
        score=excluded.score,recommendation=excluded.recommendation,
        rationale=excluded.rationale,assessed_at=excluded.assessed_at""",
        (item_id,relevance,questions,activity,promotion_allowed,risk_signal,score,recommendation,rationale,
         datetime.now().isoformat(timespec="seconds"))
    )
    conn.commit()
    conn.close()
    flash("Triagem salva. A recomendação não autoriza entrada nem publicação automática.", "success")
    return redirect(url_for("radar"))


@app.route("/communities", methods=["GET", "POST"])
def communities():
    conn = db()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        platform = request.form.get("platform", "").strip()
        topic = request.form.get("topic", "").strip()
        rules = request.form.get("rules", "").strip()
        risk = request.form.get("risk", "Pendente")
        if risk not in ["Baixo", "Médio", "Alto", "Pendente"]:
            risk = "Pendente"
        if name:
            decision = "Não entrar" if risk == "Alto" else ("Revisar regras" if risk in ["Médio", "Pendente"] else "Apta para avaliação manual")
            conn.execute("INSERT INTO communities(name,platform,topic,rules,risk,decision,created_at) VALUES(?,?,?,?,?,?,?)",
                         (name, platform, topic, rules, risk, decision, datetime.now().isoformat(timespec="seconds")))
            conn.commit()
            flash("Comunidade registrada para avaliação. Nenhuma entrada ou publicação foi feita.", "success")
        else:
            flash("Informe o nome da comunidade.", "error")
        conn.close()
        return redirect(url_for("communities"))
    rows = conn.execute("SELECT * FROM communities ORDER BY id DESC").fetchall()
    conn.close()
    return render_template("communities.html", communities=rows)


@app.route("/webhooks/cakto", methods=["POST"])
def cakto_webhook():
    webhook_secret = os.environ.get("CAKTO_WEBHOOK_SECRET", "").strip()
    if not webhook_secret:
        return {"error": "Webhook ainda não configurado no servidor."}, 503

    raw_body = request.get_data(cache=True)
    timestamp = request.headers.get("X-Cakto-Timestamp", "")
    signature = request.headers.get("X-Cakto-Signature", "")
    try:
        sent_at = int(timestamp)
    except (TypeError, ValueError):
        return {"error": "Timestamp inválido."}, 401

    if abs(time.time() - sent_at) > 300:
        return {"error": "Notificação expirada."}, 401

    expected = hmac.new(
        webhook_secret.encode("utf-8"),
        timestamp.encode("utf-8") + b"." + raw_body,
        hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(signature, "v1=" + expected):
        return {"error": "Assinatura inválida."}, 401

    payload = request.get_json(silent=True) or {}
    received_secret = str(payload.get("secret", ""))
    if not hmac.compare_digest(received_secret, webhook_secret):
        return {"error": "Chave secreta inválida."}, 401

    event = str(payload.get("event", ""))
    data = payload.get("data", [])
    orders = data if isinstance(data, list) else [data]
    conn = db()
    processed = 0
    try:
        for item in orders:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            order_id = str(item["id"])
            old = conn.execute("SELECT status, commission FROM cakto_orders WHERE order_id=?", (order_id,)).fetchone()
            old_commission = float(old["commission"] or 0) if old else 0.0
            old_status = old["status"] if old else ""
            if event == "purchase_approved":
                status = "paid"
            elif event == "refund":
                status = "refunded"
            elif event == "chargeback":
                status = "chargeback"
            else:
                continue

            try:
                amount = float(item.get("amount") or 0)
            except (TypeError, ValueError):
                amount = 0.0
            commission = 0.0
            for part in item.get("commissions") or []:
                if isinstance(part, dict) and "affiliate" in str(part.get("type", "")).lower():
                    try:
                        commission += float(part.get("totalAmount") or 0)
                    except (TypeError, ValueError):
                        pass
            if status != "paid":
                commission = 0.0
            elif commission == 0 and old_status == "paid":
                commission = old_commission

            product = item.get("product") or {}
            product_name = str(product.get("name") or "")
            conn.execute(
                """INSERT INTO cakto_orders(order_id,event,status,amount,commission,product_name,created_at)
                   VALUES(?,?,?,?,?,?,?)
                   ON CONFLICT(order_id) DO UPDATE SET
                   event=excluded.event,status=excluded.status,amount=excluded.amount,
                   commission=excluded.commission,product_name=excluded.product_name,created_at=excluded.created_at""",
                (order_id, event, status, amount, commission, product_name, datetime.now().isoformat(timespec="seconds"))
            )
            processed += 1
        conn.commit()
    except Exception:
        conn.close()
        app.logger.exception("Falha ao processar webhook Cakto")
        return {"error": "Falha interna ao processar notificação."}, 500
    conn.close()
    return {"status": "received", "processed": processed}, 200



def _meta_send(channel, recipient_id, message):
    version = os.environ.get("META_GRAPH_VERSION", "v27.0").strip()
    if channel == "messenger":
        token = os.environ.get("META_PAGE_ACCESS_TOKEN", "").strip()
        sender_id = os.environ.get("META_PAGE_ID", "").strip()
        if not token or not sender_id:
            raise RuntimeError("Configure META_PAGE_ACCESS_TOKEN e META_PAGE_ID no Render.")
        endpoint = f"https://graph.facebook.com/{version}/{sender_id}/messages"
        payload = {"recipient": {"id": recipient_id}, "messaging_type": "RESPONSE", "message": {"text": message}}
    elif channel == "instagram":
        token = os.environ.get("META_IG_ACCESS_TOKEN", "").strip()
        sender_id = os.environ.get("META_IG_USER_ID", "").strip()
        if not token or not sender_id:
            raise RuntimeError("Configure META_IG_ACCESS_TOKEN e META_IG_USER_ID no Render.")
        host = os.environ.get("META_IG_API_HOST", "graph.instagram.com").strip()
        endpoint = f"https://{host}/{version}/{sender_id}/messages"
        payload = {"recipient": {"id": recipient_id}, "message": {"text": message}}
    else:
        raise RuntimeError("Canal não suportado.")
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + token},
        method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError("A Meta recusou o envio: " + detail)
    return str(result.get("message_id") or result.get("recipient_id") or "Aceito pela API")


@app.route("/outreach", methods=["GET"])
def outreach():
    conn = db()
    history = conn.execute("SELECT * FROM meta_inbound ORDER BY id DESC LIMIT 30").fetchall()
    conn.close()
    messenger_ready = all(os.environ.get(key, "").strip() for key in ("META_PAGE_ACCESS_TOKEN", "META_PAGE_ID"))
    instagram_ready = all(os.environ.get(key, "").strip() for key in ("META_IG_ACCESS_TOKEN", "META_IG_USER_ID"))
    webhook_ready = all(os.environ.get(key, "").strip() for key in ("META_APP_SECRET", "META_WEBHOOK_VERIFY_TOKEN"))
    ai_ready = bool(os.environ.get("OPENAI_API_KEY", "").strip())
    auto_reply = os.environ.get("PHB_AUTO_REPLY", "false").lower() == "true"
    return render_template(
        "outreach.html", history=history,
        messenger_ready=messenger_ready, instagram_ready=instagram_ready,
        webhook_ready=webhook_ready, ai_ready=ai_ready, auto_reply=auto_reply
    )



@app.route("/webhooks/meta", methods=["GET", "POST"])
def meta_webhook():
    if request.method == "GET":
        mode = request.args.get("hub.mode", "")
        token = request.args.get("hub.verify_token", "")
        challenge = request.args.get("hub.challenge", "")
        expected = os.environ.get("META_WEBHOOK_VERIFY_TOKEN", "").strip()
        if mode == "subscribe" and expected and hmac.compare_digest(token, expected):
            return challenge, 200
        return "Verification failed", 403

    app_secret = os.environ.get("META_APP_SECRET", "").strip()
    signature = request.headers.get("X-Hub-Signature-256", "")
    raw = request.get_data(cache=True)
    if not app_secret or not signature.startswith("sha256="):
        return "Signature configuration missing", 403
    digest = hmac.new(app_secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, "sha256=" + digest):
        return "Invalid signature", 403

    payload = request.get_json(silent=True) or {}
    obj = payload.get("object", "")
    channel = "messenger" if obj == "page" else ("instagram" if obj == "instagram" else "")
    if not channel:
        return "EVENT_RECEIVED", 200

    processed = 0
    for entry in payload.get("entry", []):
        events = entry.get("messaging", []) if isinstance(entry, dict) else []
        for event in events:
            if not isinstance(event, dict):
                continue
            msg = event.get("message") or {}
            sender = (event.get("sender") or {}).get("id", "")
            message_id = msg.get("mid", "")
            text_in = msg.get("text", "").strip()
            if not sender or not message_id or not text_in or msg.get("is_echo"):
                continue

            conn = db()
            try:
                inserted_cursor = conn.execute(
                    "INSERT INTO meta_inbound(message_id,channel,sender_id,message,status,created_at) VALUES(?,?,?,?,?,?) ON CONFLICT(message_id) DO NOTHING",
                    (str(message_id), channel, str(sender), text_in[:4000], "Recebida", datetime.now().isoformat(timespec="seconds"))
                )
                # Ignore webhook retries already stored; this prevents duplicate replies.
                if inserted_cursor.rowcount == 0:
                    conn.close()
                    continue
                optout_words = {"parar", "pare", "cancelar", "sair", "stop", "não quero mensagens", "nao quero mensagens"}
                if text_in.casefold().strip(" .!?,") in optout_words:
                    conn.execute(
                        "INSERT INTO meta_optouts(channel,sender_id,created_at) VALUES(?,?,?) ON CONFLICT(channel,sender_id) DO NOTHING",
                        (channel, str(sender), datetime.now().isoformat(timespec="seconds"))
                    )
                    conn.execute("UPDATE meta_inbound SET status='Opt-out respeitado' WHERE message_id=?", (str(message_id),))
                    conn.commit()
                    conn.close()
                    processed += 1
                    continue
                opted_out = conn.execute("SELECT 1 FROM meta_optouts WHERE channel=? AND sender_id=?", (channel, str(sender))).fetchone()
                conn.commit()
                conn.close()
                if opted_out:
                    continue

                if os.environ.get("PHB_AUTO_REPLY", "false").lower() == "true":
                    try:
                        reply = _adaptive_reply("Canal: " + channel + ". A pessoa iniciou a conversa. Seja transparente que é uma assistente virtual da PHB IA. Se a pessoa não demonstrar interesse no curso, não envie link.", text_in)
                        reply = "Sou a assistente virtual da PHB IA. " + reply
                        _meta_send(channel, str(sender), reply[:1900])
                        conn = db()
                        conn.execute("UPDATE meta_inbound SET status='Resposta enviada pela API', reply=? WHERE message_id=?", (reply[:4000], str(message_id)))
                        conn.commit()
                        conn.close()
                    except Exception as exc:
                        app.logger.exception("Falha na resposta automática Meta")
                        conn = db()
                        conn.execute("UPDATE meta_inbound SET status='Falha na resposta', reply=? WHERE message_id=?", (str(exc)[:1000], str(message_id)))
                        conn.commit()
                        conn.close()
                processed += 1
            except Exception:
                conn.close()
                app.logger.exception("Falha ao registrar mensagem recebida da Meta")
    return {"status": "EVENT_RECEIVED", "processed": processed}, 200

@app.route("/health")
def health():
    return {"status": "ok", "app": "PHB IA"}

@app.route("/strategy")
def strategy():
    return render_template("strategy.html")


@app.route("/about")
def about():
    return render_template("about.html")

@app.route("/transparencia")
def transparency():
    return render_template("transparencia.html")

from site_chat import configure_site_chat, site_chat
configure_site_chat(db)
app.register_blueprint(site_chat)

init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)), debug=False)
