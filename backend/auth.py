"""Local accounts with a signed Flask session, valid for this server run."""
import secrets
from time import monotonic
from threading import Lock
from datetime import timedelta
from flask import abort, flash, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash
from .adapters.repository import transaction


def create_user(username, password):
    username = username.strip()
    if not 1 <= len(username) <= 80 or not 12 <= len(password) <= 256:
        raise ValueError("Use a username of 1–80 characters and a password of 12–256 characters.")
    with transaction(write=True) as db:
        if db.get('users', username=username):
            raise ValueError("This username is already in use.")
        db.insert('users', username=username, password_hash=generate_password_hash(password))


def configure_auth(app):
    app.config.update(SECRET_KEY=secrets.token_bytes(32), SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SAMESITE="Strict", PERMANENT_SESSION_LIFETIME=timedelta(hours=8))

    # Limit repeated password guesses for this local server process.
    attempts = {}
    attempts_lock = Lock()
    dummy_hash = generate_password_hash(secrets.token_urlsafe(32))

    def form_token():
        if "auth_token" not in session:
            session["auth_token"] = secrets.token_urlsafe(32)
        return session["auth_token"]

    def valid_form():
        expected = session.get("auth_token", "")
        return bool(expected) and secrets.compare_digest(expected.encode(), request.form.get("auth_token", "").encode())

    @app.context_processor
    def auth_context():
        return {"auth_token": form_token}

    @app.before_request
    def require_login():
        if request.method not in ("GET","HEAD","OPTIONS"):
            origin = request.headers.get("Origin")
            if origin and origin != request.host_url.rstrip("/"):
                abort(403)
        if request.endpoint in ("login","signup") or request.path == "/css/style.css":
            return None
        if session.get("user_id") is not None:
            return None
        if request.path.startswith("/api/"):
            return jsonify(error="Sign in to EnviroWatch."), 401
        return redirect(url_for("login"))

    @app.after_request
    def private_response(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.route("/login", methods=["GET","POST"])
    def login():
        if session.get("user_id") is not None:
            return redirect(url_for("index"))
        with transaction() as db:
            username = request.form.get("username","").strip()
            account = db.get('users', username=username) if username else None
        error = None
        status = 200
        username = request.form.get("username", "").strip()[:80]
        if request.method == "POST":
            client = request.remote_addr or "local"
            password = request.form.get("password", "")
            if not valid_form():
                error, status = "Your form expired. Please try again.", 400
            else:
                with attempts_lock:
                    now = monotonic()
                    for key in list(attempts):
                        if attempts[key][1] <= now:
                            del attempts[key]
                    count, expires = attempts.get(client, (0, now + 60))
                    if count >= 8:
                        error, status = "Too many attempts. Please try again in a minute.", 429
                    else:
                        attempts[client] = (count + 1, expires)
                if error is None:
                    valid = len(password) <= 256 and check_password_hash(
                        account["password_hash"] if account else dummy_hash, password)
                    if account and valid:
                        with attempts_lock:
                            attempts.pop(client, None)
                        session.clear()
                        session["user_id"] = account["id"]
                        session.permanent = True
                        return redirect(url_for("index"), code=303)
                    error, status = "Invalid username or password.", 401
        return render_template("login.html", error=error, username=username), status

    @app.route("/create-account", methods=["GET","POST"])
    def signup():
        if session.get("user_id") is not None:
            return redirect(url_for("index"))
        error = None
        if request.method == "POST":
            password = request.form.get("password", "")
            if not valid_form():
                error = "Your form expired. Please try again."
            elif password != request.form.get("confirm", ""):
                error = "Passwords did not match."
            else:
                try:
                    create_user(request.form.get("username", ""), password)
                except ValueError as exc:
                    error = str(exc)
                else:
                    flash("Account created. Sign in with your new credentials.", "success")
                    return redirect(url_for("login"), code=303)
        return render_template("login.html", signup=True, error=error, username=request.form.get("username", "").strip()[:80]), 400 if error else 200

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"), code=303)
