import os
import sqlite3
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, flash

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
app.secret_key = os.environ.get("SECRET_KEY", "troque-esta-chave-em-producao")
DB_PATH = os.environ.get("DB_PATH", "phb_ia.db")
DEFAULT_LINK = "https://pay.cakto.com.br/zd459qr_795852?affiliate=YuR7Ab9M"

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
    p = conn.execute("SELECT COUNT(*) n FROM products").fetchone()["n"]
    c = conn.execute("SELECT COUNT(*) n FROM content").fetchone()["n"]
    conn.close()
    return {"clicks": m["clicks"], "sales": m["sales"], "commission": m["commission"], "products": p, "contents": c}

def make_copy(style, audience, product, link):
    disclosure = "Publicidade: posso receber uma comissão se você adquirir o treinamento pelo meu link."
    options = {
        "curiosidade": f"Você já ouviu falar em TikTok Shop, mas sabe como funciona para quem quer trabalhar com afiliados? O treinamento {product} apresenta o caminho e os conceitos para começar a entender esse mercado. Confira os detalhes: {link}\n\n{disclosure}",
        "direto": f"Quer aprender como funciona o trabalho de afiliado no TikTok Shop? Conheça o treinamento {product}, veja o conteúdo e avalie se faz sentido para você: {link}\n\n{disclosure}",
        "educativo": f"Antes de começar como afiliado, vale entender como funcionam os produtos, os vídeos, os links e as comissões no TikTok Shop. O treinamento {product} é uma opção para estudar esse processo. Veja a proposta completa: {link}\n\n{disclosure}",
        "conversa": f"Uma dúvida que muita gente tem: dá para trabalhar divulgando produtos pelo TikTok Shop? Existe um modelo de afiliados, mas é importante aprender como funciona e entender que resultado não é garantido. Se quiser conhecer um treinamento sobre isso: {link}\n\n{disclosure}",
        "beneficios": f"Se você está pesquisando sobre afiliados, um bom começo é entender as etapas: escolher produtos, produzir conteúdo e acompanhar resultados. O treinamento {product} aborda esse universo. Confira o que está incluído antes de decidir: {link}\n\n{disclosure}"
    }
    return options.get(style, options["direto"])

@app.route("/")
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
            body = make_copy(style, audience, product["name"], product["link"])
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
    conn.close()
    return render_template("results.html", metrics=rows, stats=totals())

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

@app.route("/health")
def health():
    return {"status": "ok", "app": "PHB IA"}

@app.route("/about")
def about():
    return render_template("about.html")

init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)), debug=False)
