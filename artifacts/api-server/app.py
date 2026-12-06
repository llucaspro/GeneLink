import os
import sys
import logging

sys.path.insert(0, os.path.dirname(__file__))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
_log = logging.getLogger("genelink")

_IS_PRODUCTION = bool(os.environ.get("RENDER") or os.environ.get("PRODUCTION") or os.environ.get("VERCEL"))

# Fail loudly if SESSION_SECRET is missing or is the insecure default
_SECRET = os.environ.get("SESSION_SECRET", "")
if not _SECRET or _SECRET in ("genelink-dev-secret-2024", "genelink-dev-secret"):
    if _IS_PRODUCTION:
        raise RuntimeError(
            "[GeneLink] SESSION_SECRET must be set to a strong random value in production."
        )
    _SECRET = "dev-only-insecure-secret-do-not-use-in-prod"


class PrefixMiddleware:
    def __init__(self, wsgi_app, prefix="/gl"):
        self.app = wsgi_app
        self.prefix = prefix

    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO", "")
        if path == self.prefix or path.startswith(self.prefix + "/"):
            environ["PATH_INFO"] = path[len(self.prefix):] or "/"
            environ["SCRIPT_NAME"] = environ.get("SCRIPT_NAME", "") + self.prefix
        return self.app(environ, start_response)


from flask import Flask, render_template, jsonify, request, make_response

from security.middleware import (
    apply_security_headers,
    build_cors_headers,
    safe_error,
    MAX_REQUEST_BYTES,
    get_remote_ip,
)
from db.init_db import init_db
from db.connection import get_connection
from routes.security import limiter
from routes.auth import auth_bp, token_required, page_login_required
from routes.genes import genes_bp
from routes.forum import forum_bp
from routes.institutions import institutions_bp
from routes.channels import channels_bp
from routes.admin import admin_bp
from routes.inst_auth import inst_auth_bp
from routes.partnerships import partnerships_bp
from routes.preprints import preprints_bp
from routes.dm import dm_bp

app = Flask(__name__, template_folder="templates", static_folder="static")
app.secret_key = _SECRET
app.config["DEBUG"] = False
app.config["PROPAGATE_EXCEPTIONS"] = False
app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES

# ── Rate Limiter ─────────────────────────────────────────────────────────────
# Reuse the same Limiter instance imported by the route blueprints. This ensures
# decorators declared in routes.auth / routes.inst_auth are attached to Flask.
limiter.init_app(app)

# ── Blueprints ───────────────────────────────────────────────────────────────

app.register_blueprint(auth_bp, url_prefix="/api")
app.register_blueprint(genes_bp, url_prefix="/api")
app.register_blueprint(forum_bp, url_prefix="/api")
app.register_blueprint(institutions_bp, url_prefix="/api")
app.register_blueprint(channels_bp, url_prefix="/api")
app.register_blueprint(admin_bp, url_prefix="/api")
app.register_blueprint(inst_auth_bp, url_prefix="/api")
app.register_blueprint(partnerships_bp, url_prefix="/api")
app.register_blueprint(preprints_bp, url_prefix="/api")
app.register_blueprint(dm_bp, url_prefix="/api")

app.wsgi_app = PrefixMiddleware(app.wsgi_app, prefix="/gl")

# ── CORS Preflight ────────────────────────────────────────────────────────────

@app.before_request
def handle_options():
    if request.method == "OPTIONS":
        resp = app.make_default_options_response()
        return build_cors_headers(request.headers.get("Origin", ""), resp)


# ── Security Hooks ────────────────────────────────────────────────────────────

@app.before_request
def enforce_https_and_size():
    if _IS_PRODUCTION:
        proto = request.headers.get("X-Forwarded-Proto", "https")
        if proto == "http":
            from flask import redirect
            return redirect(request.url.replace("http://", "https://", 1), code=301)

    # Block oversized request bodies early
    content_length = request.content_length
    if content_length and content_length > MAX_REQUEST_BYTES:
        return jsonify({"error": "Request body too large"}), 413


@app.after_request
def add_security_and_cors(response):
    response = apply_security_headers(response)
    response = build_cors_headers(request.headers.get("Origin", ""), response)
    return response


# ── Global Error Handlers ─────────────────────────────────────────────────────

@app.errorhandler(400)
def bad_request(e):
    return jsonify({"error": "Bad request"}), 400


@app.errorhandler(401)
def unauthorized(e):
    return jsonify({"error": "Unauthorized"}), 401


@app.errorhandler(403)
def forbidden(e):
    return jsonify({"error": "Forbidden"}), 403


@app.errorhandler(404)
def not_found(e):
    return jsonify({"error": "Not found"}), 404


@app.errorhandler(405)
def method_not_allowed(e):
    return jsonify({"error": "Method not allowed"}), 405


@app.errorhandler(413)
def payload_too_large(e):
    return jsonify({"error": "Request body too large"}), 413


@app.errorhandler(429)
def rate_limited(e):
    return jsonify({"error": "Too many requests. Please slow down."}), 429


@app.errorhandler(500)
def internal_error(e):
    _log.error("Unhandled 500: %s", e)
    return jsonify({"error": "An internal error occurred"}), 500


# ── Frontend Page Routes ──────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/login")
def login_page():
    clear_storage = request.args.get("clear") == "1"
    resp = make_response(render_template("login.html", clear_storage=clear_storage))
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
    return resp


@app.route("/reset-password")
def reset_password_page():
    resp = make_response(render_template("reset_password.html"))
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


@app.route("/dashboard")
@page_login_required
def dashboard():
    return render_template("dashboard.html")


@app.route("/search")
@page_login_required
def search():
    return render_template("search.html")


@app.route("/profile")
@page_login_required
def profile():
    return render_template("profile.html")


@app.route("/forum")
@page_login_required
def forum():
    return render_template("forum.html")


@app.route("/forum/<int:post_id>")
@page_login_required
def forum_post(post_id):
    return render_template("forum_post.html")


@app.route("/chat")
@page_login_required
def chat():
    return render_template("chat.html")


@app.route("/institucional")
@page_login_required
def institucional():
    return render_template("institucional.html")


@app.route("/instituicao/<int:inst_id>")
@page_login_required
def instituicao(inst_id):
    return render_template("instituicao.html")


@app.route("/canais")
@page_login_required
def canais():
    return render_template("canais.html")


@app.route("/canal/<int:channel_id>")
@page_login_required
def canal(channel_id):
    return render_template("canal.html")


@app.route("/recursos")
@page_login_required
def recursos():
    return render_template("recursos.html")


@app.route("/admin")
@page_login_required
def admin_panel():
    return render_template("admin.html")


@app.route("/inst-dashboard")
def inst_dashboard():
    return render_template("inst_dashboard.html")


@app.route("/inst-candidates")
def inst_candidates():
    return render_template("inst_candidates.html")


@app.route("/parcerias")
def parcerias():
    return render_template("parcerias.html")


@app.route("/preprints")
@page_login_required
def preprints():
    return render_template("preprints.html")


@app.route("/preprints/criar")
@page_login_required
def preprint_criar():
    return render_template("preprint_criar.html")


@app.route("/preprint/<int:preprint_id>")
@page_login_required
def preprint_view(preprint_id):
    return render_template("preprint.html")


@app.route("/dm")
@page_login_required
def dm():
    return render_template("dm.html")


@app.route("/user-search")
@page_login_required
def user_search():
    return render_template("user_search.html")


@app.route("/user/<username>")
@page_login_required
def user_public(username):
    return render_template("user_public.html")


# ── Chat REST API ─────────────────────────────────────────────────────────────

@app.route("/api/chat/messages", methods=["GET"])
@token_required
@limiter.limit("60 per minute")
def chat_get_messages():
    after_id = request.args.get("after", 0, type=int)
    limit = min(request.args.get("limit", 50, type=int), 100)
    try:
        conn = get_connection()
        cur = conn.cursor()
        if after_id:
            cur.execute(
                """SELECT cm.id, cm.message, cm.created_at, cm.username,
                          u.avatar_initials
                   FROM chat_messages cm
                   LEFT JOIN users u ON u.id = cm.user_id
                   WHERE cm.id > %s
                   ORDER BY cm.id ASC LIMIT %s""",
                (after_id, limit),
            )
        else:
            cur.execute(
                """SELECT cm.id, cm.message, cm.created_at, cm.username,
                          u.avatar_initials
                   FROM chat_messages cm
                   LEFT JOIN users u ON u.id = cm.user_id
                   ORDER BY cm.id DESC LIMIT %s""",
                (limit,),
            )
        rows = cur.fetchall()
        cur.close()
        conn.close()
        messages = [dict(r) for r in rows]
        if not after_id:
            messages = list(reversed(messages))
        for m in messages:
            if m.get("created_at"):
                m["created_at"] = str(m["created_at"])
        return jsonify({"messages": messages})
    except Exception:
        return jsonify({"error": "Could not load messages"}), 500


@app.route("/api/chat/messages", methods=["POST"])
@token_required
@limiter.limit("20 per minute")
def chat_send_message():
    data = request.get_json(silent=True) or {}
    message = (data.get("message") or "").strip()
    if not message:
        return jsonify({"error": "Message cannot be empty"}), 400
    if len(message) > 2000:
        return jsonify({"error": "Message too long (max 2000 characters)"}), 400
    try:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute("SELECT username, avatar_initials FROM users WHERE id=%s", (request.user_id,))
        user = cur.fetchone()
        if not user:
            cur.close(); conn.close()
            return jsonify({"error": "User not found"}), 404
        cur.execute(
            "INSERT INTO chat_messages (user_id, username, message) VALUES (%s, %s, %s) RETURNING id, created_at",
            (request.user_id, user["username"], message),
        )
        row = cur.fetchone()
        conn.commit()
        cur.close()
        conn.close()
        return jsonify({
            "id": row["id"],
            "username": user["username"],
            "avatar_initials": user["avatar_initials"],
            "message": message,
            "created_at": str(row["created_at"]),
        }), 201
    except Exception:
        return jsonify({"error": "Could not send message"}), 500


# ── Firebase Config (rate-limited, no auth required by design) ───────────────

@app.route("/api/firebase-config")
@limiter.limit("30 per minute")
def firebase_config():
    api_key = os.environ.get("FIREBASE_API_KEY", "")
    project_id = os.environ.get("FIREBASE_PROJECT_ID", "")
    if not api_key or not project_id:
        return jsonify({"error": "Firebase not configured"}), 404
    return jsonify({
        "apiKey": api_key,
        "authDomain": os.environ.get("FIREBASE_AUTH_DOMAIN", ""),
        "projectId": project_id,
        "storageBucket": os.environ.get("FIREBASE_STORAGE_BUCKET", ""),
        "messagingSenderId": os.environ.get("FIREBASE_MESSAGING_SENDER_ID", ""),
        "appId": os.environ.get("FIREBASE_APP_ID", ""),
        "measurementId": os.environ.get("FIREBASE_MEASUREMENT_ID", ""),
    })


# ── Firebase Auth ─────────────────────────────────────────────────────────────

@app.route("/api/firebase-auth", methods=["POST"])
@limiter.limit("10 per minute")
def firebase_auth_route():
    import jwt as pyjwt
    import bcrypt
    import datetime

    data = request.get_json(silent=True) or {}
    id_token = data.get("id_token", "")
    display_name = data.get("display_name", "")

    if not id_token:
        return jsonify({"error": "ID token required"}), 400

    # Never trust identity claims supplied by the browser. A Firebase ID token
    # must be verified cryptographically by the Admin SDK before issuing a
    # GeneLink session or looking up an account.
    project_id = os.environ.get("FIREBASE_PROJECT_ID", "").strip()
    private_key = os.environ.get("FIREBASE_PRIVATE_KEY", "").strip().replace("\\n", "\n")
    client_email = os.environ.get("FIREBASE_CLIENT_EMAIL", "").strip()

    if not project_id or not private_key or not client_email:
        _log.error("firebase-auth: Firebase Admin credentials are not configured")
        return jsonify({"error": "Autenticação temporariamente indisponível."}), 503

    try:
        import firebase_admin
        from firebase_admin import auth as fb_auth, credentials as fb_creds

        if not firebase_admin._apps:
            cred = fb_creds.Certificate({
                "type": "service_account",
                "project_id": project_id,
                "private_key_id": os.environ.get("FIREBASE_PRIVATE_KEY_ID", ""),
                "private_key": private_key,
                "client_email": client_email,
                "client_id": os.environ.get("FIREBASE_CLIENT_ID", ""),
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
            })
            firebase_admin.initialize_app(cred)

        decoded = fb_auth.verify_id_token(id_token, check_revoked=True)
    except Exception as exc:
        _log.warning("firebase-auth: token verification failed (%s)", type(exc).__name__)
        return jsonify({"error": "Token Firebase inválido ou expirado."}), 401

    uid = decoded.get("uid", "")
    email = (decoded.get("email") or "").strip().lower()
    name = (decoded.get("name") or display_name or "").strip()

    if not uid or not email:
        return jsonify({"error": "A conta Firebase não possui uma identidade válida."}), 401
    # ── Step 2: Find or create the matching GeneLink account ──────────────────
    conn = None
    cur = None
    try:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute("SELECT * FROM users WHERE email = %s", (email,))
        user = cur.fetchone()

        if not user:
            username_base = email.split("@")[0].replace(".", "").replace("+", "").lower()[:20]
            username = username_base
            suffix = 1
            while True:
                cur.execute("SELECT id FROM users WHERE username = %s", (username,))
                if not cur.fetchone():
                    break
                username = f"{username_base}{suffix}"
                suffix += 1

            full_name = name or username
            avatar_initials = (
                "".join(p[0].upper() for p in full_name.split()[:2])
                or username[:2].upper()
            )
            dummy_hash = bcrypt.hashpw(os.urandom(32), bcrypt.gensalt()).decode()

            cur.execute(
                """INSERT INTO users (username, email, password_hash, full_name, avatar_initials)
                   VALUES (%s, %s, %s, %s, %s)
                   RETURNING id, username, email, full_name, avatar_initials,
                             institution, research_area, bio, is_verified, is_admin, created_at""",
                (username, email, dummy_hash, full_name, avatar_initials),
            )
            user = cur.fetchone()
            conn.commit()

        # Promote the configured admin e-mails. Only trust the e-mail when
        # Firebase reports it as verified, otherwise anyone could register the
        # admin address in Firebase and be promoted.
        from routes.auth import ADMIN_EMAILS
        if email in ADMIN_EMAILS and decoded.get("email_verified") and not user["is_admin"]:
            cur.execute("UPDATE users SET is_admin = TRUE WHERE id = %s", (user["id"],))
            conn.commit()
            user = dict(user)
            user["is_admin"] = True
    except Exception:
        _log.exception("firebase-auth: database error")
        if conn:
            conn.close()
        return jsonify({"error": "Erro ao autenticar. Tente novamente."}), 500
    finally:
        if cur:
            cur.close()
        if conn:
            conn.close()

    user_dict = dict(user)
    token = pyjwt.encode(
        {
            "user_id": user_dict["id"],
            "exp": datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=7),
        },
        _SECRET,
        algorithm="HS256",
    )
    if isinstance(token, bytes):
        token = token.decode("utf-8")
    user_dict["created_at"] = str(user_dict.get("created_at", ""))
    for key in ("is_verified", "is_admin"):
        if key in user_dict and isinstance(user_dict[key], int):
            user_dict[key] = bool(user_dict[key])

    from routes.auth import SESSION_COOKIE, COOKIE_MAX_AGE
    resp = make_response(jsonify({"token": token, "user": user_dict}))
    resp.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        samesite="Lax",
        secure=_IS_PRODUCTION,
    )
    return resp


# ── Health Check ──────────────────────────────────────────────────────────────

@app.route("/api/healthz")
def healthz():
    return jsonify({
        "status": "ok",
        "service": "GeneLink API",
        "database": "connected" if DB_AVAILABLE else "unavailable",
    })


# ── DB Init / serverless readiness ────────────────────────────────────────────

DB_AVAILABLE = False
if os.environ.get("VERCEL"):
    database_url = os.environ.get("DATABASE_URL", "").strip()
    if not database_url.startswith(("postgres://", "postgresql://")):
        raise RuntimeError("Vercel deployment requires a persistent PostgreSQL DATABASE_URL.")
    try:
        _conn = get_connection()
        _cur = _conn.cursor()
        _cur.execute("SELECT to_regclass('public.users') AS users_table")
        _row = _cur.fetchone()
        DB_AVAILABLE = _row is not None
        _schema_missing = bool(_row) and _row.get("users_table") is None
        _cur.close()
        _conn.close()
        # Empty database (e.g. a freshly provisioned Neon DB): create the schema
        # once. init_db() is idempotent (CREATE TABLE IF NOT EXISTS), so a
        # concurrent cold start is harmless. Existing databases are not touched.
        if _schema_missing:
            _log.info("Empty database detected, creating schema")
            DB_AVAILABLE = bool(init_db())
    except Exception as _db_err:
        _log.error("Database connectivity check failed: %s", _db_err)
else:
    try:
        DB_AVAILABLE = bool(init_db())
    except Exception as _db_err:
        _log.error("Startup DB error (non-fatal): %s", _db_err)

# ── Entrypoint ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    _log.info("Starting GeneLink on port %d", port)
    try:
        from waitress import serve
        _log.info("Using waitress (production server)")
        serve(app, host="0.0.0.0", port=port, threads=4)
    except ImportError:
        app.run(host="0.0.0.0", port=port, debug=False)
