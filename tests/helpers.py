"""Synthetic media and small probes for the tests."""
import json, subprocess, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from server import core, pipeline


def ff(*args):
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-600:]


def wav(path, dur, freq=330):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    ff("-f", "lavfi", "-i", f"sine=frequency={freq}:duration={dur}", "-ar", 48000, "-ac", 1, path)
    return path


def image(path, size="416x736"):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    ff("-f", "lavfi", "-i", f"testsrc2=size={size}:rate=1", "-frames:v", 1, path)
    return path


def clip(path, dur, size="270x480", audio=False, fps=30):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    args = ["-f", "lavfi", "-i", f"testsrc2=size={size}:rate={fps}:duration={dur}"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=880:duration={dur}", "-c:a", "aac", "-shortest"]
    ff(*args, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", path)
    return path


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,width,height,r_frame_rate,nb_frames:format=duration",
                        "-of", "json", str(path)], capture_output=True, text=True)
    j = json.loads(r.stdout)
    v = next((s for s in j["streams"] if s["codec_type"] == "video"), {})
    a = next((s for s in j["streams"] if s["codec_type"] == "audio"), None)
    num, den = (v.get("r_frame_rate") or "0/1").split("/")
    return dict(w=v.get("width"), h=v.get("height"), vcodec=v.get("codec_name"), acodec=a and a["codec_name"],
                fps=round(int(num) / int(den), 2), frames=int(v.get("nb_frames") or 0), dur=float(j["format"]["duration"]))


def loudness(path):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(path), "-af", "ebur128", "-f", "null", "-"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    tail = r.stderr[r.stderr.rfind("Integrated loudness"):]
    return float(tail.split("I:")[1].split("LUFS")[0])


def gray(path, t, crop):
    """One frame region as raw gray bytes: crop = 'w:h:x:y'."""
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(path), "-frames:v", "1", "-vf", f"crop={crop}",
                        "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True)
    return r.stdout


def differ(a, b):
    """Mean absolute difference between two equally sized gray buffers."""
    assert len(a) == len(b) and a
    return sum(abs(x - y) for x, y in zip(a[::7], b[::7])) / len(a[::7])


def add_voice(p, durs=None, cues=True):
    """Give every narrated scene a recording (a tone) and sentence cues, as the voice job would."""
    d = core.pdir(p["id"])

    def apply(pp):
        for i, s in enumerate(pp["scenes"]):
            if not (s.get("narration") or "").strip():
                continue
            dur = (durs or {}).get(s["id"], 1.6)
            f = wav(d / "audio" / f"{s['id']}_1.wav", dur, 300 + 40 * i)
            sents = [x for x in s["narration"].replace("!", ".").split(". ") if x]
            step = dur / len(sents)
            cs = [dict(text=t if t.endswith(".") else t + ".", start=round(k * step, 3), end=round((k + 1) * step - 0.1, 3))
                  for k, t in enumerate(sents)] if cues else []
            s["audio"] = dict(file=f"audio/{s['id']}_1.wav", dur=dur, text=s["narration"], voice="", cues=cs)
    return core.update_project(p["id"], apply)


def add_clips(p, dur=2.5, size="270x480", audio=None):
    """Give every scene a picture clip; audio = set of scene ids whose clip carries sound."""
    d = core.pdir(p["id"])

    def apply(pp):
        for s in pp["scenes"]:
            clip(d / "clips" / f"{s['id']}.mp4", dur, size, audio=bool(audio and s["id"] in audio))
            s["clip"] = f"clips/{s['id']}.mp4"
    return core.update_project(p["id"], apply)


def wait_job(jid, timeout=180):
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = core.JOBS[jid]
        if j.status not in ("queued", "running"):
            return j
        time.sleep(0.05)
    raise AssertionError("job did not finish: " + core.JOBS[jid].message)


class MockServer:
    """A throwaway HTTP server on a free port. handle(method, path, query, body, headers) -> (status, content type, bytes)."""
    def __init__(self, handle):
        outer = self

        class H(BaseHTTPRequestHandler):
            def _do(self):
                u = urlsplit(self.path)
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                try:
                    status, ctype, data = handle(self.command, u.path, {k: v[0] for k, v in parse_qs(u.query).items()}, body, self.headers)
                except Exception as e:   # a bug in the stand-in must fail the test loudly
                    outer.errors.append(repr(e))
                    status, ctype, data = 500, "text/plain", repr(e).encode()
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            do_GET = do_POST = _do

            def log_message(self, *a):
                pass
        self.errors = []
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def __enter__(self):
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self.url

    def __exit__(self, *a):
        self.httpd.shutdown()
        self.httpd.server_close()
        assert not self.errors, self.errors
