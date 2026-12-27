import os
import json
import secrets
import time
import sqlite3
import hmac
from flask import Flask, request, session, jsonify, Response, send_from_directory
if not os.environ.get("DATABASE_URL"):
    raise RuntimeError("Set DATABASE_URL to a persistent PostgreSQL connection string.")
import core

core.API_KEY = os.environ["GEMINI_API_KEY"]
app = Flask(__name__)
app.secret_key = os.environ["WORKSPACE_SECRET"]
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Strict",
    SESSION_COOKIE_SECURE=os.environ.get("LOCAL_HTTP") != "1",
    MAX_CONTENT_LENGTH=30 * 1024 * 1024
)


@app.before_request
def origin_check():
    if request.method == "POST":
        origin = request.headers.get("Origin")
        expected = os.environ.get("PUBLIC_ORIGIN", "http://127.0.0.1:8080").rstrip("/")
        if origin and origin != expected:
            return jsonify(error="Invalid origin."), 403
        if not request.is_json:
            return jsonify(error="JSON required."), 400


@app.get("/")
def home():
    return Response(core.HTML, mimetype="text/html", headers={"Cache-Control":"no-store"})


@app.get("/me")
def me():
    if not session.get("uid"):
        return jsonify(error="Please log in."), 401
    return jsonify(username=session["name"])


@app.post("/login")
@app.post("/register")
def auth():
    data = request.get_json()
    name = str(data.get("username","")).strip()
    password = str(data.get("password",""))
    if not 3 <= len(name) <= 50 or not 8 <= len(password) <= 128:
        return jsonify(error="Use 3–50 username and 8–128 password characters."), 400
    try:
        with core.db() as c:
            if request.path == "/register":
                salt = secrets.token_bytes(16)
                uid = c.execute("INSERT INTO users(username,salt,hash) VALUES (?,?,?)",
                                (name,salt,core.pw_hash(password,salt))).lastrowid
            else:
                user = c.execute("SELECT * FROM users WHERE username=?", (name,)).fetchone()
                if not user or not hmac.compare_digest(core.pw_hash(password,user["salt"]),user["hash"]):
                    return jsonify(error="Incorrect username or password."), 401
                uid = user["id"]
        session.clear()
        session["uid"], session["name"] = uid, name
        return jsonify(username=name)
    except sqlite3.IntegrityError:
        return jsonify(error="Username already exists."), 409


@app.route("/<path:route>", methods=["GET", "POST"])
def workspace(route):
    uid = session.get("uid")
    if not uid:
        return jsonify(error="Please log in."), 401
    data = request.get_json(silent=True) or {}
    try:
        with core.db() as c:
            if route == "threads" and request.method == "GET":
                rows = c.execute("SELECT id,title,updated FROM threads WHERE user_id=? ORDER BY updated DESC", (uid,))
                return jsonify(threads=[dict(r) for r in rows])
            if route == "thread" and request.method == "GET":
                tid = int(request.args["id"])
                if not c.execute("SELECT 1 FROM threads WHERE id=? AND user_id=?", (tid,uid)).fetchone():
                    return jsonify(error="Chat not found."), 404
                rows = c.execute("SELECT id,role,content,files FROM messages WHERE thread_id=? ORDER BY id", (tid,))
                messages = []
                for r in rows:
                    m = dict(r)
                    m["files"] = [{"name":f["name"]} for f in json.loads(m["files"])]
                    messages.append(m)
                return jsonify(messages=messages)
            if request.method != "POST":
                return jsonify(error="Not found."), 404
            if route == "logout":
                session.clear()
                return jsonify(ok=True)
            if route == "delete":
                c.execute("DELETE FROM threads WHERE id=? AND user_id=?", (int(data["id"]),uid))
                return jsonify(ok=True)
            if route == "password":
                old, new = str(data.get("old","")), str(data.get("new",""))
                if not 8 <= len(new) <= 128 or len(old)>128:
                    raise ValueError("Invalid password length.")
                user = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
                if not hmac.compare_digest(core.pw_hash(old,user["salt"]),user["hash"]):
                    raise ValueError("Current password is incorrect.")
                salt = secrets.token_bytes(16)
                c.execute("UPDATE users SET salt=?,hash=? WHERE id=?", (salt,core.pw_hash(new,salt),uid))
                return jsonify(ok=True)
            if route != "generate":
                return jsonify(error="Not found."), 404
            mode, tid = data.get("mode","send"), data.get("thread")
            prompt = str(data.get("prompt","")).strip()
            files = core.prepare_files(data.get("files",[]))
            if mode not in ("send","edit","regenerate") or (mode != "regenerate" and not 0 < len(prompt) <= 20000):
                raise ValueError("Invalid message.")
            if tid is None:
                if mode != "send":
                    raise ValueError("Chat required.")
                tid = c.execute("INSERT INTO threads(user_id,title,updated) VALUES (?,?,?)",
                                (uid,prompt[:45],time.time())).lastrowid
            elif not c.execute("SELECT 1 FROM threads WHERE id=? AND user_id=?", (tid,uid)).fetchone():
                raise ValueError("Chat not found.")
            if mode == "edit":
                mid = int(data["message"])
                if not c.execute("SELECT 1 FROM messages WHERE id=? AND thread_id=? AND role='user'", (mid,tid)).fetchone():
                    raise ValueError("Message not found.")
                c.execute("DELETE FROM messages WHERE thread_id=? AND id>?", (tid,mid))
                c.execute("UPDATE messages SET content=? WHERE id=?", (prompt,mid))
            elif mode == "regenerate":
                row = c.execute("SELECT * FROM messages WHERE thread_id=? ORDER BY id DESC LIMIT 1", (tid,)).fetchone()
                if row and row["role"] == "assistant":
                    c.execute("DELETE FROM messages WHERE id=?", (row["id"],))
            else:
                c.execute("INSERT INTO messages(thread_id,role,content,files) VALUES (?,'user',?,?)",
                          (tid,prompt,json.dumps(files)))
            c.execute("UPDATE threads SET updated=? WHERE id=?", (time.time(),tid))
            rows = [dict(r) for r in c.execute("SELECT * FROM messages WHERE thread_id=? ORDER BY id", (tid,))]
            if not rows or rows[-1]["role"] != "user":
                raise ValueError("No user message to generate from.")
        def stream():
            def event(obj):
                return json.dumps(obj, ensure_ascii=False) + "\n"
            yield event({"thread":tid})
            try:
                answer = ""
                for chunk in core.gemini_stream(rows):
                    answer += chunk
                    yield event({"text":chunk})
                if not answer:
                    raise ValueError("Gemini returned no text.")
                with core.db() as c:
                    c.execute("INSERT INTO messages(thread_id,role,content) VALUES (?,'assistant',?)", (tid,answer))
                yield event({"done":True})
            except Exception:
                yield event({"error":"Gemini request failed. Check server logs, model and quota."})
        return Response(stream(), mimetype="application/x-ndjson", headers={"Cache-Control":"no-store", "X-Accel-Buffering":"no"})
    except (ValueError, KeyError, TypeError) as e:
        return jsonify(error=str(e)), 400
