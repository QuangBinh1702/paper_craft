"""Core plumbing: paths, settings, project store, background jobs."""
import json, os, re, shutil, subprocess, sys, threading, time, traceback, uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("XUONGGIAY_DATA") or ROOT / "data")   # the tests point this at a scratch folder inside ROOT
PROJECTS = DATA / "projects"
WEB = ROOT / "web"
FONTS = WEB / "fonts"
SKILL = ROOT / ".claude" / "skills" / "papercraft"
WORKFLOWS = ROOT / "workflows"
PY = sys.executable
for d in (DATA, PROJECTS):
    d.mkdir(parents=True, exist_ok=True)

FORMATS = {"reel": (1080, 1920, "Dọc 9:16"), "1080p": (1920, 1080, "Ngang 16:9"), "square": (1080, 1080, "Vuông 1:1")}

DEFAULT_SETTINGS = {
    "director": "claude",            # claude | api | manual
    "claude_model": "sonnet",        # model alias for script / ideas
    "claude_build_model": "",        # model for the papercraft build ("" = CLI default)
    "api_base": "https://api.groq.com/openai/v1",
    "api_key": "",
    "api_model": "",
    "comfy_url": "http://127.0.0.1:8188",
    "lora_trigger": "paper cutout style",
    "youtube_key": "",
    "trend_geo": "VN",
}
_lock = threading.RLock()


def now():
    return int(time.time())


def read_json(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def get_settings():
    s = dict(DEFAULT_SETTINGS)
    s.update(read_json(DATA / "settings.json", {}) or {})
    return s


def save_settings(patch):
    with _lock:
        s = get_settings()
        for k, v in patch.items():
            if k in DEFAULT_SETTINGS and isinstance(v, str):
                s[k] = v.strip()
        write_json(DATA / "settings.json", s)
        return s


def public_settings():
    s = get_settings()
    for k in ("api_key", "youtube_key"):
        s[k + "_set"] = bool(s[k])
        s[k] = ""
    return s


# ---------------------------------------------------------------- projects
def pdir(pid):
    if not re.fullmatch(r"p_[a-z0-9]{8}", pid or ""):
        raise KeyError(pid)
    return PROJECTS / pid


def load_project(pid):
    p = read_json(pdir(pid) / "project.json")
    if p is None:
        raise KeyError(pid)
    return p


def save_project(p):
    with _lock:
        p["updated"] = now()
        write_json(pdir(p["id"]) / "project.json", p)
    return p


def update_project(pid, fn):
    """Read-modify-write under the lock, so jobs and the UI never clobber each other."""
    with _lock:
        p = load_project(pid)
        fn(p)
        return save_project(p)


def new_project(title, style, fmt, idea):
    pid = "p_" + uuid.uuid4().hex[:8]
    p = dict(id=pid, title=title or "Phim chưa đặt tên", style=style if style in ("papercraft", "giaybo") else "papercraft",
             format=fmt if fmt in FORMATS else "reel", idea=idea or "", duration=60, tone="sausac", voice="", created=now(),
             script=None, scenes=[], paper={}, final=None, music=None, seed=int(time.time()) % 100000)
    pdir(pid).mkdir(parents=True)
    return save_project(p)


def list_projects():
    out = []
    for d in PROJECTS.iterdir():
        p = read_json(d / "project.json")
        if p and re.fullmatch(r"p_[a-z0-9]{8}", str(p.get("id", ""))):
            out.append({k: p.get(k) for k in ("id", "title", "style", "format", "created", "updated", "idea")} |
                       {"scenes": len(p.get("scenes") or []), "final": bool(p.get("final")), "dur": (p.get("final") or {}).get("dur"),
                        "thumb": project_thumb(p)})
    return sorted(out, key=lambda x: -(x.get("updated") or 0))


def project_thumb(p):
    d = pdir(p["id"])
    for rel in ("out/poster.jpg", "paper/frames/poster.png"):
        if (d / rel).exists():
            return f"/p/{p['id']}/{rel}?v={int((d / rel).stat().st_mtime)}"
    for s in p.get("scenes") or []:
        if s.get("image") and (d / s["image"]).is_file():
            return f"/p/{p['id']}/{s['image']}"
    return None


# ---------------------------------------------------------------- processes
def which(name):
    return shutil.which(name)


def proc_env(extra=None):
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PATH"] = str(Path(PY).parent) + os.pathsep + env.get("PATH", "")   # the venv's python first
    for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT"):
        env.pop(k, None)   # a nested Claude Code must not think it runs inside another session
    if extra:
        env.update(extra)
    return env


def kill_tree(proc):
    if proc and proc.poll() is None:
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
            else:
                proc.kill()
        except Exception:
            pass


def ffprobe_duration(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


# ---------------------------------------------------------------- jobs
class Cancelled(Exception):
    pass


class Job:
    def __init__(self, pid, kind, label):
        self.id = "j_" + uuid.uuid4().hex[:10]
        self.project, self.kind, self.label = pid, kind, label
        self.status, self.progress, self.message = "queued", 0.0, ""
        self.log, self.error = [], None
        self.started, self.ended = now(), None
        self.proc, self.cancelled = None, False
        self.stage, self.span = None, None     # a job that runs other steps in turn: which one, and its share of the bar

    # --- used by job bodies
    def say(self, msg, progress=None):
        msg = str(msg).rstrip()
        if msg:
            self.message = msg[:300]
            self.log.append(f"{time.strftime('%H:%M:%S')}  {msg}")
            if len(self.log) > 4000:
                del self.log[:1000]
        if progress is not None:
            progress = max(0.0, min(1.0, progress))
            if self.span:
                progress = self.span[0] + (self.span[1] - self.span[0]) * progress
            self.progress = max(0.0, min(1.0, progress))
        self.check()

    def check(self):
        if self.cancelled:
            raise Cancelled()

    def run(self, cmd, cwd=None, env=None, stdin_text=None, on_line=None, timeout=None):
        """Run a child process, streaming its output into the job log. Returns (exit code, all output)."""
        self.check()
        self.proc = subprocess.Popen([str(c) for c in cmd], cwd=str(cwd) if cwd else None, env=env or proc_env(),
                                     stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                     errors="replace", bufsize=1)
        if self.cancelled:      # "Dừng" arrived while the child was starting: cancel() saw no process to stop
            kill_tree(self.proc)
        if stdin_text is not None:
            def feed():
                try:
                    self.proc.stdin.write(stdin_text); self.proc.stdin.close()
                except Exception:
                    pass
            threading.Thread(target=feed, daemon=True).start()
        t0, out = time.time(), []
        for line in self.proc.stdout:
            line = line.rstrip("\r\n")
            out.append(line)
            if on_line:
                try:
                    on_line(line)
                except Cancelled:
                    raise
                except Exception:
                    pass
            elif line.strip():
                self.say(line)
            if self.cancelled or (timeout and time.time() - t0 > timeout):
                kill_tree(self.proc)
                if self.cancelled:
                    raise Cancelled()
                raise RuntimeError(f"Quá thời gian chờ ({int(timeout)} giây)")
        code = self.proc.wait()
        self.proc = None
        self.check()
        return code, "\n".join(out)

    def public(self, since=None):
        d = dict(id=self.id, project=self.project, kind=self.kind, label=self.label, status=self.status,
                 progress=round(self.progress, 3), message=self.message, error=self.error, started=self.started,
                 ended=self.ended, lines=len(self.log), stage=self.stage)
        if since is not None:
            d["log"] = self.log[since:]
        return d


JOBS = {}


def submit(pid, kind, label, fn):
    """Start fn(job) on its own thread; one running job per (project, kind)."""
    with _lock:
        for j in JOBS.values():
            if j.project != pid or j.status not in ("queued", "running"):
                continue
            if j.kind == kind:
                raise RuntimeError("Việc này đang chạy rồi, hãy đợi hoặc bấm Dừng.")
            if j.kind == "auto":
                raise RuntimeError("Đang làm tự động các bước, hãy đợi xong hoặc bấm Dừng.")
            if kind == "auto":
                raise RuntimeError(f"Dự án đang có việc khác chạy ({j.label}), hãy đợi xong hoặc bấm Dừng rồi bấm lại.")
        job = Job(pid, kind, label)
        JOBS[job.id] = job

    def body():
        job.status = "running"
        status, err = "done", None
        try:
            fn(job)
        except Cancelled:
            status, job.message = "cancelled", "Đã dừng"
        except Exception as e:
            status, err = "error", str(e) or type(e).__name__
            job.log.append(traceback.format_exc())
        finally:
            kill_tree(job.proc)
            job.ended = now()
            try:
                logs = pdir(pid) / "logs"
                logs.mkdir(exist_ok=True)
                (logs / f"{kind}-{job.id}.log").write_text("\n".join(job.log), encoding="utf-8")
            except Exception:
                pass
            if status == "done":
                job.progress = 1.0
            job.error = err
            job.status = status      # last: whoever sees the job finished also sees its full log and saved results

    threading.Thread(target=body, daemon=True).start()
    return job


def cancel(jid):
    job = JOBS.get(jid)
    if job and job.status in ("queued", "running"):
        job.cancelled = True
        kill_tree(job.proc)
    return job
