"""
server.py  –  YT Pipeline  |  Flask backend
Handles: OAuth, download queue, upload queue, SSE progress streaming
"""

import eventlet
eventlet.monkey_patch()          # must be first – patches socket/threading

import json, os, pickle, sys, time, threading, uuid, logging
from pathlib import Path
from queue import Queue, Empty
from datetime import datetime
from urllib.parse import urlencode
import secrets as _secrets

import requests as _requests
from flask import Flask, jsonify, render_template, request, Response, stream_with_context
from flask_cors import CORS

import yt_dlp
import google.oauth2.credentials
import googleapiclient.discovery
import googleapiclient.errors
from googleapiclient.http import MediaFileUpload

# ── Force oauthlib to allow http on localhost ────────────────────────────────
os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"
os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"]  = "1"

# ─── Paths & constants ────────────────────────────────────────────────────────
BASE_DIR     = Path(__file__).parent
DOWNLOAD_DIR = BASE_DIR / "downloads"
AUTH_DIR     = BASE_DIR / "auth"
SECRETS_FILE = AUTH_DIR / "client_secrets.json"
TOKEN_FILE   = AUTH_DIR / "token.pickle"
STATE_FILE   = AUTH_DIR / "oauth_state.txt"
LOG_FILE     = BASE_DIR / "logs" / "pipeline.log"

DOWNLOAD_DIR.mkdir(exist_ok=True)
AUTH_DIR.mkdir(exist_ok=True)
LOG_FILE.parent.mkdir(exist_ok=True)

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
]
API_SERVICE  = "youtube"
API_VERSION  = "v3"
REDIRECT_URI = "http://localhost:227/oauth2callback"

# ─── Logging ──────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    handlers=[logging.FileHandler(LOG_FILE), logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("yt_pipeline")

# ─── In-memory job store ──────────────────────────────────────────────────────
jobs: dict[str, dict] = {}
job_order: list[str] = []
event_listeners: list[Queue] = []

app = Flask(__name__, template_folder="templates", static_folder="static")
app.secret_key = os.urandom(24)
CORS(app)

# ─── SSE helpers ──────────────────────────────────────────────────────────────

def _push_event(data: dict) -> None:
    payload = json.dumps(data)
    dead = []
    for q in event_listeners:
        try:
            q.put_nowait(payload)
        except Exception:
            dead.append(q)
    for q in dead:
        try:
            event_listeners.remove(q)
        except ValueError:
            pass

def _job_event(job_id: str) -> None:
    if job_id in jobs:
        _push_event({"type": "job_update", "job": _safe_job(jobs[job_id])})

def _safe_job(j: dict) -> dict:
    return {k: v for k, v in j.items() if k != "_thread"}


# ─── OAuth helpers ────────────────────────────────────────────────────────────

def _get_client_creds():
    data = json.loads(SECRETS_FILE.read_text())
    return data.get("installed", data.get("web", {}))

def _load_credentials():
    if TOKEN_FILE.exists():
        with open(TOKEN_FILE, "rb") as f:
            creds = pickle.load(f)
        if creds and creds.valid:
            return creds
        if creds and creds.expired and creds.refresh_token:
            import google.auth.transport.requests
            creds.refresh(google.auth.transport.requests.Request())
            _save_credentials(creds)
            return creds
    return None

def _save_credentials(creds) -> None:
    with open(TOKEN_FILE, "wb") as f:
        pickle.dump(creds, f)
    log.info(f"Token saved to {TOKEN_FILE}")

def _build_youtube(creds):
    return googleapiclient.discovery.build(API_SERVICE, API_VERSION, credentials=creds)


# ─── Download worker ──────────────────────────────────────────────────────────

def _run_download(job_id: str) -> None:
    job = jobs[job_id]
    job["status"] = "downloading"
    job["progress"] = 0
    _job_event(job_id)

    out_tmpl = str(DOWNLOAD_DIR / f"{job_id}_%(title)s.%(ext)s")

    def _progress_hook(d):
        if d["status"] == "downloading":
            raw = d.get("_percent_str", "0%").strip().replace("%", "")
            try:
                pct = float(raw)
            except ValueError:
                pct = 0
            job["progress"] = round(pct, 1)
            job["speed"]    = d.get("_speed_str", "")
            job["eta"]      = d.get("_eta_str", "")
            _job_event(job_id)
        elif d["status"] == "finished":
            job["progress"] = 100
            _job_event(job_id)

    ydl_opts = {
        "format":              "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
        "outtmpl":             out_tmpl,
        "progress_hooks":      [_progress_hook],
        "merge_output_format": "mp4",
        "quiet":               True,
        "no_warnings":         True,
        "writeinfojson":       True,
        "writethumbnail":      True,
        "postprocessors": [{
            "key":    "FFmpegThumbnailsConvertor",
            "format": "jpg",
        }],
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info   = ydl.extract_info(job["url"], download=True)
            actual = ydl.prepare_filename(info)
            if not Path(actual).exists():
                actual = str(Path(actual).with_suffix(".mp4"))
            job["local_path"]     = actual
            job["original_title"] = info.get("title", "")
            job["duration"]       = info.get("duration", 0)
            job["original_desc"]  = info.get("description", "")
            thumb_candidates      = list(DOWNLOAD_DIR.glob(f"{job_id}_*.jpg"))
            job["local_thumb"]    = str(thumb_candidates[0]) if thumb_candidates else ""

        job["status"] = "downloaded"
        _job_event(job_id)
        log.info(f"[{job_id}] Downloaded → {job['local_path']}")
        _run_upload(job_id)

    except Exception as exc:
        job["status"]    = "error"
        job["error_msg"] = str(exc)
        _job_event(job_id)
        log.error(f"[{job_id}] Download error: {exc}")


# ─── Upload worker ────────────────────────────────────────────────────────────

def _run_upload(job_id: str) -> None:
    job   = jobs[job_id]
    creds = _load_credentials()
    if not creds:
        job["status"]    = "error"
        job["error_msg"] = "Not authenticated. Connect your YouTube account first."
        _job_event(job_id)
        return

    job["status"]   = "uploading"
    job["progress"] = 0
    _job_event(job_id)

    title   = job.get("title_override") or job.get("original_title", "Untitled")
    desc    = job.get("description")    or job.get("original_desc", "")
    tags    = [t.strip() for t in job.get("tags", "").split(",") if t.strip()]
    privacy = job.get("privacy", "private")

    duration = job.get("duration", 999)
    if duration and duration <= 60:
        if "#Shorts" not in title:
            title += "  #Shorts"
        if "#Shorts" not in tags:
            tags.append("#Shorts")

    body = {
        "snippet": {
            "title":       title[:100],
            "description": desc[:5000],
            "tags":        tags[:500],
            "categoryId":  job.get("category_id", "22"),
        },
        "status": {
            "privacyStatus":           privacy,
            "selfDeclaredMadeForKids": False,
        },
    }

    local_path = job.get("local_path", "")
    if not local_path or not Path(local_path).exists():
        job["status"]    = "error"
        job["error_msg"] = f"Video file not found: {local_path}"
        _job_event(job_id)
        return

    media   = MediaFileUpload(local_path, mimetype="video/mp4", resumable=True, chunksize=8*1024*1024)
    youtube = _build_youtube(creds)

    for attempt in range(1, 4):
        try:
            req  = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
            resp = None
            while resp is None:
                status, resp = req.next_chunk()
                if status:
                    job["progress"] = int(status.progress() * 100)
                    _job_event(job_id)

            video_id           = resp["id"]
            job["yt_video_id"] = video_id
            job["yt_url"]      = f"https://youtube.com/watch?v={video_id}"

            local_thumb = job.get("local_thumb", "")
            if local_thumb and Path(local_thumb).exists():
                try:
                    youtube.thumbnails().set(
                        videoId=video_id,
                        media_body=MediaFileUpload(local_thumb, mimetype="image/jpeg"),
                    ).execute()
                except Exception as te:
                    log.warning(f"[{job_id}] Thumbnail skipped: {te}")

            job["status"]   = "done"
            job["progress"] = 100
            _job_event(job_id)
            log.info(f"[{job_id}] Uploaded → https://youtube.com/watch?v={video_id}")

            try:
                Path(local_path).unlink(missing_ok=True)
                if local_thumb:
                    Path(local_thumb).unlink(missing_ok=True)
                for f in DOWNLOAD_DIR.glob(f"{job_id}_*.info.json"):
                    f.unlink(missing_ok=True)
            except Exception:
                pass
            return

        except googleapiclient.errors.HttpError as e:
            log.warning(f"[{job_id}] Upload attempt {attempt} failed: {e}")
            if attempt < 3:
                time.sleep(5 * attempt)
            else:
                job["status"]    = "error"
                job["error_msg"] = f"Upload failed after 3 attempts: {e}"
                _job_event(job_id)


# ─── Routes ───────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/status")
def api_status():
    creds       = _load_credentials()
    has_secrets = SECRETS_FILE.exists()
    return jsonify({
        "authenticated": creds is not None,
        "has_secrets":   has_secrets,
        "jobs":          [_safe_job(jobs[jid]) for jid in job_order],
    })


# ─── Auth routes (manual OAuth — no PKCE) ────────────────────────────────────

@app.route("/api/auth/start")
def auth_start():
    if not SECRETS_FILE.exists():
        return jsonify({"error": "client_secrets.json not found in auth/ folder"}), 400

    c     = _get_client_creds()
    state = _secrets.token_urlsafe(32)
    STATE_FILE.write_text(state)

    auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id":     c["client_id"],
        "redirect_uri":  REDIRECT_URI,
        "response_type": "code",
        "scope":         " ".join(SCOPES),
        "access_type":   "offline",
        "prompt":        "consent",
        "state":         state,
    })
    log.info("OAuth started (no PKCE).")
    return jsonify({"auth_url": auth_url})


@app.route("/oauth2callback")
def oauth2callback():
    if not SECRETS_FILE.exists():
        return "<h2>client_secrets.json missing</h2>", 400

    error = request.args.get("error")
    if error:
        log.error(f"Google OAuth error: {error}")
        return f"<h2 style='color:red'>Google returned error: {error}</h2>", 400

    code = request.args.get("code")
    if not code:
        return "<h2 style='color:red'>No code received from Google.</h2>", 400

    log.info(f"OAuth callback received, code={code[:10]}...")

    try:
        c = _get_client_creds()
        token_resp = _requests.post("https://oauth2.googleapis.com/token", data={
            "code":          code,
            "client_id":     c["client_id"],
            "client_secret": c["client_secret"],
            "redirect_uri":  REDIRECT_URI,
            "grant_type":    "authorization_code",
        })
        token_data = token_resp.json()
        if "error" in token_data:
            raise Exception(token_data)

        creds = google.oauth2.credentials.Credentials(
            token=token_data["access_token"],
            refresh_token=token_data.get("refresh_token"),
            token_uri="https://oauth2.googleapis.com/token",
            client_id=c["client_id"],
            client_secret=c["client_secret"],
            scopes=SCOPES,
        )
        _save_credentials(creds)
        _push_event({"type": "auth_success"})
        STATE_FILE.unlink(missing_ok=True)
        log.info("OAuth complete — token saved.")
    except Exception as e:
        log.error(f"Token exchange failed: {e}")
        return f"<h2 style='color:red'>Token exchange failed:<br>{e}</h2>", 500

    return """<!DOCTYPE html>
<html><body style="font-family:monospace;background:#060608;color:#00e87a;
display:flex;align-items:center;justify-content:center;height:100vh;margin:0;flex-direction:column;gap:20px;">
<div style="font-size:5rem;animation:pop .4s ease">✓</div>
<div style="font-size:1.5rem;font-weight:700">YouTube Connected!</div>
<div style="color:#5a5f78;font-size:.9rem">You can close this tab — go back to the app.</div>
<style>@keyframes pop{from{transform:scale(0)}to{transform:scale(1)}}</style>
<script>
  if (window.opener) {
    try { window.opener.postMessage('auth_success', 'http://localhost:227'); } catch(e){}
  }
  setTimeout(() => { try { window.close(); } catch(e){} }, 2500);
</script>
</body></html>"""


@app.route("/api/auth/revoke", methods=["POST"])
def auth_revoke():
    TOKEN_FILE.unlink(missing_ok=True)
    return jsonify({"ok": True})


# ─── Job routes ───────────────────────────────────────────────────────────────

@app.route("/api/jobs", methods=["POST"])
def add_jobs():
    data    = request.get_json(force=True)
    urls    = data.get("urls", [])
    results = []

    for url in urls:
        url = url.strip()
        if not url:
            continue
        jid = uuid.uuid4().hex[:10]
        job = {
            "id":             jid,
            "url":            url,
            "title_override": data.get("title", ""),
            "description":    data.get("description", ""),
            "tags":           data.get("tags", ""),
            "privacy":        data.get("privacy", "private"),
            "category_id":    data.get("category_id", "22"),
            "status":         "queued",
            "progress":       0,
            "speed":          "",
            "eta":            "",
            "error_msg":      "",
            "local_path":     "",
            "local_thumb":    "",
            "yt_video_id":    "",
            "yt_url":         "",
            "original_title": "",
            "duration":       0,
            "created_at":     datetime.utcnow().isoformat(),
        }
        jobs[jid] = job
        job_order.append(jid)
        results.append(jid)
        _job_event(jid)

        t = threading.Thread(target=_run_download, args=(jid,), daemon=True)
        t.start()

    return jsonify({"queued": results})


@app.route("/api/jobs/<job_id>", methods=["DELETE"])
def delete_job(job_id):
    if job_id in jobs:
        lp = jobs[job_id].get("local_path", "")
        if lp:
            Path(lp).unlink(missing_ok=True)
        jobs.pop(job_id, None)
        try:
            job_order.remove(job_id)
        except ValueError:
            pass
        _push_event({"type": "job_deleted", "job_id": job_id})
    return jsonify({"ok": True})


@app.route("/api/jobs/clear", methods=["POST"])
def clear_done_jobs():
    done_ids = [jid for jid in job_order if jobs.get(jid, {}).get("status") in ("done", "error")]
    for jid in done_ids:
        jobs.pop(jid, None)
        job_order.remove(jid)
    _push_event({"type": "jobs_cleared", "cleared": done_ids})
    return jsonify({"cleared": len(done_ids)})


# ─── SSE ──────────────────────────────────────────────────────────────────────

@app.route("/api/events")
def sse_stream():
    q: Queue = Queue(maxsize=200)
    event_listeners.append(q)

    def generate():
        try:
            snapshot = json.dumps({
                "type": "snapshot",
                "jobs": [_safe_job(jobs[jid]) for jid in job_order],
            })
            yield f"data: {snapshot}\n\n"
            while True:
                try:
                    payload = q.get(timeout=25)
                    yield f"data: {payload}\n\n"
                except Empty:
                    yield ": keepalive\n\n"
        except GeneratorExit:
            pass
        finally:
            try:
                event_listeners.remove(q)
            except ValueError:
                pass

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ─── Entry point ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("\n  🚀  YT Pipeline  →  http://localhost:227\n")
    app.run(host="0.0.0.0", port=227, debug=False)
