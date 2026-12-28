import os
import json
import secrets
import time
import sqlite3
import hmac
import io
import base64
import re
import threading
from xml.sax.saxutils import escape
from html import escape as html_escape
from urllib.request import Request as UrlRequest, urlopen
from urllib.error import HTTPError, URLError
from flask import Flask, request, session, jsonify, Response, send_file, copy_current_request_context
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
    verification = os.environ.get("GOOGLE_SITE_VERIFICATION", "").strip()
    tag = ('<meta name="google-site-verification" content="' + html_escape(verification, quote=True) + '">'
           if verification else "")
    return Response(core.HTML.replace("__SEARCH_CONSOLE_META__", tag),
                    mimetype="text/html", headers={"Cache-Control":"no-store"})


@app.get("/robots.txt")
def robots():
    origin = os.environ.get("PUBLIC_ORIGIN", "").rstrip("/")
    body = "User-agent: *\nAllow: /$\nDisallow: /thread\nDisallow: /threads\nDisallow: /asset/\n"
    if origin.startswith("https://"):
        body += "Sitemap: " + origin + "/sitemap.xml\n"
    return Response(body, mimetype="text/plain")


@app.get("/sitemap.xml")
def sitemap():
    origin = os.environ.get("PUBLIC_ORIGIN", "").rstrip("/")
    if not origin.startswith("https://"):
        return Response("Public HTTPS origin is not configured.", status=503)
    body = ('<?xml version="1.0" encoding="UTF-8"?>'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>'
            + escape(origin + "/") + '</loc></url></urlset>')
    return Response(body, mimetype="application/xml")


@app.get("/me")
def me():
    if not session.get("uid"):
        return jsonify(error="Please log in."), 401
    return jsonify(username=session["name"])


def gemini_request(url, payload, revision=None):
    headers = {"Content-Type":"application/json", "x-goog-api-key":core.API_KEY}
    if revision:
        headers["Api-Revision"] = revision
    req = UrlRequest(url, data=json.dumps(payload).encode(), headers=headers, method="POST")
    with urlopen(req, timeout=150) as response:
        return json.load(response)


def save_asset(name, mime, binary):
    aid = secrets.token_urlsafe(24)
    with core.db() as c:
        c.execute("INSERT INTO assets(id,user_id,name,mime,data,created) VALUES (?,?,?,?,?,?)",
                  (aid,session["uid"],name,mime,base64.b64encode(binary).decode(),time.time()))
    return jsonify(id=aid, name=name, mime=mime, url="/asset/" + aid)


@app.get("/assets")
def list_assets():
    if not session.get("uid"):
        return jsonify(error="Please log in."), 401
    with core.db() as c:
        rows = c.execute("SELECT id,name,mime FROM assets WHERE user_id=? ORDER BY created DESC LIMIT 30",
                         (session["uid"],))
        return jsonify(assets=[dict(r) for r in rows])


@app.get("/capabilities")
def capabilities():
    if not session.get("uid"):
        return jsonify(error="Please log in."), 401
    return jsonify(paidImages=os.environ.get("ENABLE_PAID_IMAGES") == "1", paidVideo=os.environ.get("ENABLE_PAID_VIDEO") == "1")


def vector_poster(prompt):
    model = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
    instruction = (
        "Design a simple vector poster based on this request. Return JSON with "
        'title (short), subtitle (short), motif (one of abstract, landscape, technology, nature), '
        'and colors (array of three hex colors like "#123456"). Request: ' + prompt
    )
    result = gemini_request(
        "https://generativelanguage.googleapis.com/v1beta/models/" + model + ":generateContent",
        {"contents":[{"role":"user","parts":[{"text":instruction}]}],
         "generationConfig":{"responseMimeType":"application/json"}})
    parts = result["candidates"][0]["content"]["parts"]
    design = json.loads("".join(p["text"] for p in parts if "text" in p and not p.get("thought")))
    colors = design.get("colors", [])
    if not isinstance(colors, list) or len(colors) < 3 or not all(
        isinstance(c,str) and re.fullmatch(r"#[0-9a-fA-F]{6}",c) for c in colors[:3]
    ):
        colors = ["#16213e","#7662df","#58c7d9"]
    bg, mid, accent = colors[:3]
    title = escape(str(design.get("title","Creative poster"))[:45])
    subtitle = escape(str(design.get("subtitle",""))[:80])
    motif = design.get("motif")
    if motif == "landscape":
        art = f'<circle cx="760" cy="180" r="80" fill="{accent}"/><path d="M0 460 L230 160 480 440 680 220 1024 470 V640 H0Z" fill="{mid}"/>'
    elif motif == "nature":
        art = "".join(f'<ellipse cx="{520+i*47}" cy="{220+(i%2)*45}" rx="30" ry="125" transform="rotate({-35+i*9} {520+i*47} {220+(i%2)*45})" fill="{accent}" opacity=".75"/>' for i in range(7))
    elif motif == "technology":
        art = "".join(f'<rect x="{520+i*55}" y="{100+(i%3)*45}" width="36" height="240" rx="18" fill="{accent}" opacity=".75"/>' for i in range(7))
    else:
        art = "".join(f'<circle cx="{570+i*55}" cy="{210+(i%2)*80}" r="{105-i*7}" fill="{accent}" opacity=".65"/>' for i in range(6))
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="640" viewBox="0 0 1024 640">'
           f'<rect width="1024" height="640" fill="{bg}"/><circle cx="850" cy="80" r="260" fill="{mid}" opacity=".35"/>'
           f'{art}<rect x="0" y="455" width="1024" height="185" fill="{bg}" opacity=".94"/>'
           f'<text x="55" y="530" fill="white" font-family="sans-serif" font-weight="bold" font-size="36">{title}</text>'
           f'<text x="55" y="578" fill="{accent}" font-family="sans-serif" font-size="20">{subtitle}</text></svg>')
    return save_asset("Seyon-Poster.svg", "image/svg+xml", svg.encode())


@app.get("/asset/<aid>")
def get_asset(aid):
    if not session.get("uid"):
        return jsonify(error="Please log in."), 401
    with core.db() as c:
        row = c.execute("SELECT * FROM assets WHERE id=? AND user_id=?", (aid,session["uid"])).fetchone()
    if not row:
        return jsonify(error="File not found."), 404
    return send_file(io.BytesIO(base64.b64decode(row["data"])), mimetype=row["mime"],
                     as_attachment=request.args.get("download") == "1", download_name=row["name"])


def reference_part(value):
    if not value:
        return None
    if not isinstance(value, dict) or value.get("mime_type") not in ("image/png", "image/jpeg", "image/webp"):
        raise ValueError("Unsupported reference image.")
    data = value.get("data", "")
    if not isinstance(data, str) or len(data) > 7_000_000:
        raise ValueError("Reference image is too large.")
    base64.b64decode(data, validate=True)
    return {"type":"image", "mime_type":value["mime_type"], "data":data}


video_jobs = {}
video_lock = threading.Lock()


@app.post("/tools/video")
def create_video():
    if not session.get("uid"):
        return jsonify(error="Please log in."), 401
    if os.environ.get("ENABLE_PAID_VIDEO") != "1":
        return jsonify(error="Video generation is disabled by the owner."), 403
    data = request.get_json()
    prompt = str(data.get("prompt", "")).strip()
    if not 0 < len(prompt) <= 4000:
        return jsonify(error="Enter a prompt up to 4000 characters."), 400
    try:
        reference = reference_part(data.get("reference"))
    except (ValueError, TypeError):
        return jsonify(error="Invalid reference image."), 400
    uid = session["uid"]
    job_id = secrets.token_urlsafe(24)
    with video_lock:
        if any(j["uid"] == uid and j["status"] == "pending" for j in video_jobs.values()):
            return jsonify(error="A video is already generating."), 409
        if len(video_jobs) >= 100:
            for key in list(video_jobs):
                if video_jobs[key]["status"] != "pending":
                    del video_jobs[key]
                    break
        video_jobs[job_id] = {"uid":uid, "status":"pending"}

    @copy_current_request_context
    def generate():
        try:
            parts = [{"type":"text", "text":prompt + "\nUse ambient sound effects only. Do not add music."}]
            if reference:
                parts.append(reference)
            result = gemini_request(
                "https://generativelanguage.googleapis.com/v1beta/interactions",
                {"model":os.environ.get("GEMINI_VIDEO_MODEL", "gemini-omni-1.2-flash"), "input":parts},
                "2026-05-20")
            for step in reversed(result.get("steps", [])):
                if step.get("type") != "model_output":
                    continue
                for item in reversed(step.get("content", [])):
                    if item.get("type") == "video" and item.get("data"):
                        asset = save_asset("Seyon-Video.mp4", "video/mp4", base64.b64decode(item["data"]))
                        with video_lock:
                            video_jobs[job_id].update(status="done", asset=asset.get_json())
                        return
            raise ValueError("No video returned.")
        except HTTPError as error:
            message = f"Video API HTTP {error.code}. Check model access and billing."
        except (URLError, TimeoutError, ValueError, KeyError):
            message = "Video generation failed. Check model access and quota."
        except Exception:
            app.logger.exception("Video generation failed")
            message = "Video generation failed."
        with video_lock:
            video_jobs[job_id].update(status="error", error=message)

    threading.Thread(target=generate, daemon=True).start()
    return jsonify(id=job_id, status="pending")


@app.get("/video-job/<job_id>")
def video_job(job_id):
    if not session.get("uid"):
        return jsonify(error="Please log in."), 401
    with video_lock:
        job = video_jobs.get(job_id)
        if not job or job["uid"] != session["uid"]:
            return jsonify(error="Job unavailable. Refresh your studio library."), 404
        return jsonify({k:v for k,v in job.items() if k != "uid"})


@app.post("/tools/image")
def create_image():
    if not session.get("uid"):
        return jsonify(error="Please log in."), 401
    data = request.get_json()
    prompt = str(data.get("prompt","")).strip()
    if not 0 < len(prompt) <= 4000:
        return jsonify(error="Enter a prompt up to 4000 characters."), 400
    try:
        if data.get("mode", "poster") != "photo":
            return vector_poster(prompt)
        if os.environ.get("ENABLE_PAID_IMAGES") != "1":
            return jsonify(error="Paid image generation is disabled by the owner."), 403
        model = os.environ.get("GEMINI_IMAGE_MODEL", "gemini-nano-banana-3")
        parts = [{"type":"text", "text":prompt}]
        reference = reference_part(data.get("reference"))
        if reference:
            parts.append(reference)
        result = gemini_request(
            "https://generativelanguage.googleapis.com/v1beta/interactions",
            {"model":model, "input":parts}, "2026-05-20")
        for step in reversed(result.get("steps", [])):
            if step.get("type") != "model_output":
                continue
            for item in reversed(step.get("content", [])):
                if item.get("type") == "image" and item.get("data"):
                    mime = item.get("mime_type", "image/png")
                    if mime not in ("image/png", "image/jpeg", "image/webp"):
                        continue
                    suffix = {"image/png":".png", "image/jpeg":".jpg", "image/webp":".webp"}[mime]
                    return save_asset("Seyon-Image" + suffix, mime, base64.b64decode(item["data"]))
        return jsonify(error="The image service returned no image."), 502
    except HTTPError as error:
        return jsonify(error=f"Image API HTTP {error.code}. Check model access and quota."), 502
    except (URLError, TimeoutError, ValueError, KeyError):
        return jsonify(error="Could not generate image."), 502


@app.post("/sheet/import")
def import_sheet():
    if not session.get("uid"):
        return jsonify(error="Please log in."), 401
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter
    try:
        encoded = request.get_json().get("data", "")
        binary = base64.b64decode(encoded, validate=True)
        if len(binary) > 5 * 1024 * 1024:
            return jsonify(error="File must be under 5 MB."), 400
        wb = load_workbook(io.BytesIO(binary), data_only=False)
        sheets = []
        try:
            for ws in wb.worksheets[:10]:
                rows, styles = [], {}
                for row in ws.iter_rows(min_row=1, max_row=200, min_col=1, max_col=26):
                    rows.append(["" if cell.value is None else str(cell.value) for cell in row])
                    for cell in row:
                        if not cell.has_style:
                            continue
                        style = {}
                        if cell.font.bold:
                            style["bold"] = True
                        if cell.fill.patternType == "solid" and cell.fill.fgColor.type == "rgb":
                            style["fill"] = "#" + str(cell.fill.fgColor.rgb)[-6:]
                        if cell.font.color and cell.font.color.type == "rgb":
                            style["color"] = "#" + str(cell.font.color.rgb)[-6:]
                        if any(getattr(cell.border, side) and getattr(cell.border, side).style
                               for side in ("left", "right", "top", "bottom")):
                            style["border"] = True
                        if style:
                            styles[cell.coordinate] = style
                while rows and not any(rows[-1]):
                    rows.pop()
                sheets.append({"name":ws.title, "rows":rows, "styles":styles})
        finally:
            wb.close()
        return jsonify(sheets=sheets)
    except Exception:
        return jsonify(error="Could not read this XLSX workbook."), 400


@app.post("/sheet/export")
def export_sheet():
    if not session.get("uid"):
        return jsonify(error="Please log in."), 401
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Border, Side
    from openpyxl.chart import BarChart, Reference
    from openpyxl.utils import get_column_letter
    try:
        data = request.get_json()
        sheets = data.get("sheets", [])
        if not isinstance(sheets, list) or not 1 <= len(sheets) <= 10:
            return jsonify(error="Invalid workbook."), 400
        wb = Workbook()
        wb.remove(wb.active)
        for item in sheets:
            title = "".join(" " if ch in "\\/?*[]:" else ch for ch in str(item.get("name", "Sheet")))[:31] or "Sheet"
            ws = wb.create_sheet(title)
            for ref, value in item.get("cells", {}).items():
                match = re.fullmatch(r"([A-Z])([0-9]{1,3})", ref)
                if not match:
                    continue
                col, row = ord(match[1]) - 64, int(match[2])
                if not 1 <= row <= 200 or not 1 <= col <= 26:
                    continue
                value = str(value)[:4000]
                if not value.startswith("="):
                    try:
                        value = float(value) if "." in value else int(value)
                    except ValueError:
                        pass
                ws.cell(row=row, column=col, value=value)
            for ref, style in item.get("styles", {}).items():
                if not re.fullmatch(r"[A-Z][0-9]{1,3}", ref):
                    continue
                cell = ws[ref]
                if cell.row > 200:
                    continue
                fill, color = style.get("fill", ""), style.get("color", "")
                if re.fullmatch(r"#[0-9a-fA-F]{6}", fill):
                    cell.fill = PatternFill("solid", fgColor=fill[1:])
                if style.get("bold") or re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                    cell.font = Font(bold=bool(style.get("bold")),
                                     color=color[1:] if re.fullmatch(r"#[0-9a-fA-F]{6}", color) else "202020")
                if style.get("border"):
                    side = Side(style="thin", color="87949C")
                    cell.border = Border(left=side, right=side, top=side, bottom=side)
            for bounds in item.get("charts", [])[:10]:
                if len(bounds) != 4 or not all(isinstance(v, int) for v in bounds):
                    continue
                r1, c1, r2, c2 = bounds
                if not (0 <= r1 < r2 < 200 and 0 <= c1 < c2 < 26):
                    continue
                chart = BarChart()
                chart.title = "Bar chart"
                chart.add_data(Reference(ws, min_col=c2+1, min_row=r1+1, max_row=r2+1), titles_from_data=True)
                chart.set_categories(Reference(ws, min_col=c1+1, min_row=r1+2, max_row=r2+1))
                ws.add_chart(chart, "D2")
        output = io.BytesIO()
        wb.save(output)
        output.seek(0)
        return send_file(output, as_attachment=True, download_name="Seyon-Workbook.xlsx",
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    except (ValueError, TypeError, KeyError):
        return jsonify(error="Could not export workbook."), 400


@app.post("/tools/ppt")
def create_ppt():
    if not session.get("uid"):
        return jsonify(error="Please log in."), 401
    data = request.get_json()
    topic = str(data.get("prompt","")).strip()
    try:
        count = int(data.get("count", 6))
    except (ValueError, TypeError):
        return jsonify(error="Invalid slide count."), 400
    if not 0 < len(topic) <= 4000 or not 3 <= count <= 12:
        return jsonify(error="Enter a topic and choose 3–12 slides."), 400
    try:
        from pptx import Presentation
        from pptx.util import Inches, Pt
        from pptx.dml.color import RGBColor
        model = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
        instruction = (
            f"Create a presentation with exactly {count} slides about: {topic}. "
            'Return JSON only in this shape: {"title":"Deck title","slides":'
            '[{"title":"Slide title","bullets":["Short point","Short point"]}]}. '
            "Use concise, accurate points in the language of the topic."
        )
        result = gemini_request(
            "https://generativelanguage.googleapis.com/v1beta/models/" + model + ":generateContent",
            {"contents":[{"role":"user","parts":[{"text":instruction}]}],
             "generationConfig":{"responseMimeType":"application/json"}})
        parts = result["candidates"][0]["content"]["parts"]
        deck = json.loads("".join(p["text"] for p in parts if "text" in p and not p.get("thought")))
        slides = deck["slides"]
        if not isinstance(slides, list) or not slides:
            raise ValueError("No slides returned.")
        prs = Presentation()
        prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
        for i, item in enumerate(slides[:12]):
            slide = prs.slides.add_slide(prs.slide_layouts[6])
            slide.background.fill.solid()
            slide.background.fill.fore_color.rgb = RGBColor(16, 24, 44)
            def box(x, y, w, h, text, size, color, bold=False):
                frame = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h)).text_frame
                frame.word_wrap = True
                p = frame.paragraphs[0]
                p.text = str(text)
                p.font.size = Pt(size)
                p.font.bold = bold
                p.font.color.rgb = RGBColor(*color)
            box(.6,.35,11,.35,str(deck.get("title","Presentation"))[:80],13,(155,170,215))
            box(.6,1,12,1.25,str(item.get("title","Slide"))[:100],32,(191,174,255),True)
            bullets = item.get("bullets", [])
            if not isinstance(bullets, list):
                bullets = [str(bullets)]
            for j, bullet in enumerate(bullets[:5]):
                box(.8,2.4+j*.8,11.6,.75,"•  " + str(bullet)[:200],21,(235,240,255))
            box(11.9,7,1,.3,str(i+1),12,(155,170,215))
        out = io.BytesIO()
        prs.save(out)
        out.seek(0)
        return save_asset("Seyon-Presentation.pptx",
                          "application/vnd.openxmlformats-officedocument.presentationml.presentation", out.getvalue())
    except HTTPError as error:
        return jsonify(error=f"Presentation API HTTP {error.code}. Check model access and quota."), 502
    except (URLError, TimeoutError, ValueError, KeyError, TypeError, IndexError):
        return jsonify(error="Could not create the presentation. Try a shorter topic."), 502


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
                for chunk in core.gemini_stream(rows, data.get("replyLanguage", "auto")):
                    answer += chunk
                    yield event({"text":chunk})
                if not answer:
                    raise ValueError("The AI service returned no text.")
                with core.db() as c:
                    c.execute("INSERT INTO messages(thread_id,role,content) VALUES (?,'assistant',?)", (tid,answer))
                yield event({"done":True})
            except Exception:
                yield event({"error":"AI request failed. Please try again later."})
        return Response(stream(), mimetype="application/x-ndjson", headers={"Cache-Control":"no-store", "X-Accel-Buffering":"no"})
    except (ValueError, KeyError, TypeError) as e:
        return jsonify(error=str(e)), 400
