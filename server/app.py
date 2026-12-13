"""Xưởng Giấy: a local studio that turns an idea into a paper-animation short, the way the guide describes.

    .venv\\Scripts\\python -m uvicorn server.app:app --port 8765
"""
import re, shutil, time
from pathlib import Path
from fastapi import FastAPI, HTTPException, UploadFile, File, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import core, director, pipeline, trends
from .core import JOBS, pdir, load_project, save_project, update_project

app = FastAPI(title="Xưởng Giấy")


@app.middleware("http")
async def fresh_ui(request: Request, call_next):
    """The interface and each project's live preview are edited in place, so the browser must revalidate them every time."""
    r = await call_next(request)
    path = request.url.path
    if not path.startswith("/api/") and (path.endswith((".js", ".css", ".html", "/")) or "/paper/" in path):
        r.headers["Cache-Control"] = "no-cache"
    return r


@app.exception_handler(KeyError)
async def not_found(request: Request, exc: KeyError):
    return JSONResponse({"detail": "Không tìm thấy."}, status_code=404)


@app.exception_handler(RuntimeError)
async def runtime_error(request: Request, exc: RuntimeError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(ValueError)
async def value_error(request: Request, exc: ValueError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


# ---------------------------------------------------------------- environment, settings
@app.get("/api/status")
async def api_status():
    return await run_in_threadpool(pipeline.status)


@app.get("/api/options")
def api_options():
    return {"tones": [dict(id=k, name=v[0], hint=v[1]) for k, v in director.TONES.items()],
            "durations": [30, 60, 90, 120, 180], "sub_sizes": list(pipeline.SUB_SIZES)}


@app.get("/api/settings")
def api_settings():
    return core.public_settings()


@app.put("/api/settings")
async def api_settings_put(req: Request):
    body = await req.json()
    patch = {k: v for k, v in body.items() if not (k in ("api_key", "youtube_key") and v == "")}   # empty = keep the saved key
    for k in ("api_key", "youtube_key"):
        if body.get(k + "_clear"):
            patch[k] = ""
    core.save_settings(patch)
    return core.public_settings()


@app.get("/api/models")
async def api_models():
    return {"models": await run_in_threadpool(director.list_models)}


# ---------------------------------------------------------------- trends and ideas
@app.get("/api/trends")
async def api_trends(source: str = "google", geo: str = "VN"):
    try:
        return await run_in_threadpool(trends.fetch, source, geo)
    except RuntimeError:
        raise
    except KeyError:
        raise
    except Exception as e:
        raise HTTPException(502, f"Nguồn xu hướng tạm thời không phản hồi ({type(e).__name__}).")


@app.get("/api/trends/sources")
def api_trend_sources():
    return {"sources": [dict(id=k, name=v[0], hint=v[1]) for k, v in trends.SOURCES.items()],
            "geos": [dict(id=k, name=v) for k, v in trends.GEOS.items()]}


@app.post("/api/ideas")
async def api_ideas(req: Request):
    b = await req.json()
    return await run_in_threadpool(director.ideas, b.get("topic", ""), b.get("style", "papercraft"), b.get("note", ""),
                                   b.get("duration", 60), b.get("tone", "sausac"))


# ---------------------------------------------------------------- projects
def view(p):
    """The project as the UI needs it: with scene timing and cache-busted media links."""
    p = dict(p)
    tm = {t["id"]: t for t in pipeline.timing(p)}
    for s in p["scenes"]:
        s["t"] = tm.get(s["id"])
    p["total"] = round(sum(t["dur"] for t in tm.values()), 2)
    p["paper_ready"] = (pdir(p["id"]) / "paper" / "scene.js").exists()
    _, n, words = director.plan(p.get("duration", 60))
    p["plan"] = dict(scenes=n, words=words, have=sum(len((s.get("narration") or "").split()) for s in p["scenes"]))
    sc = p.get("script") or {}
    p["hooks"] = [director.lint_hook(h) for h in sc.get("hooks") or []]
    p["post"] = director.lint_title(sc.get("post_title") or "", sc.get("post_thumb") or "", director.cast_names(sc))
    p["base"] = f"/p/{p['id']}/"
    p["sync"] = pipeline.sync(p)
    return p


@app.get("/api/projects")
def api_projects():
    return {"projects": core.list_projects()}


@app.post("/api/projects")
async def api_project_new(req: Request):
    b = await req.json()
    p = core.new_project(b.get("title", ""), b.get("style", "papercraft"), b.get("format", "reel"), b.get("idea", ""))
    if b.get("duration"):
        p["duration"] = max(15, min(240, int(b["duration"])))
    if b.get("tone") in director.TONES:
        p["tone"] = b["tone"]
    save_project(p)
    return view(p)


@app.get("/api/projects/{pid}")
def api_project(pid: str):
    return view(load_project(pid))


EDITABLE = {"title", "idea", "style", "format", "duration", "voice", "tone"}


@app.patch("/api/projects/{pid}")
async def api_project_patch(pid: str, req: Request):
    b = await req.json()

    def apply(p):
        for k in EDITABLE & b.keys():
            p[k] = b[k]
        if p["style"] not in ("papercraft", "giaybo"):
            p["style"] = "papercraft"
        if p["format"] not in core.FORMATS:
            p["format"] = "reel"
        try:
            p["duration"] = max(15, min(240, int(p.get("duration") or 60)))
        except (TypeError, ValueError):
            p["duration"] = 60
        if p.get("tone") not in director.TONES:
            p["tone"] = "sausac"
        if isinstance(b.get("script"), dict) and p.get("script") is not None:
            for k in ("title", "logline", "theme", "world", "caption", "post_title", "post_thumb"):
                if k in b["script"]:
                    p["script"][k] = str(b["script"][k])
            if "post_scene" in b["script"]:
                p["script"]["post_scene"] = b["script"]["post_scene"] if b["script"]["post_scene"] in {s["id"] for s in p["scenes"]} else None
            if isinstance(b["script"].get("characters"), list):
                p["script"]["characters"] = [dict(name=str(c.get("name", "")), look=str(c.get("look", ""))) for c in b["script"]["characters"]][:4]
        if isinstance(b.get("scenes"), list):
            old = {s["id"]: s for s in p["scenes"]}
            new = []
            for i, s in enumerate(b["scenes"][:director.MAX_SCENES]):
                cur = dict(old.get(s.get("id"), {}))
                for k in ("beat", "visual", "narration", "motion", "image_prompt", "motion_prompt"):
                    if k in s:
                        cur[k] = str(s[k])
                if cur.get("audio") and cur["audio"].get("text") != cur.get("narration"):
                    cur["audio"] = None   # the words changed: the old recording no longer matches
                cur["id"] = s.get("id") if s.get("id") in old else None
                new.append(cur)
            used = {s["id"] for s in new if s["id"]}
            n = 1
            for s in new:
                if not s["id"]:
                    while f"s{n:02d}" in used:
                        n += 1
                    s["id"] = f"s{n:02d}"
                    used.add(s["id"])
            p["scenes"] = new
    return view(update_project(pid, apply))


@app.delete("/api/projects/{pid}")
def api_project_delete(pid: str):
    d = pdir(pid)
    if any(j.project == pid and j.status == "running" for j in JOBS.values()):
        raise RuntimeError("Dự án đang có việc chạy, hãy dừng trước khi xoá.")
    if d.exists():
        shutil.rmtree(d)
    return {"ok": True}


@app.post("/api/projects/{pid}/script")
async def api_script(pid: str, req: Request):
    b = await req.json()
    p = load_project(pid)
    if core.get_settings()["director"] == "manual":
        raise RuntimeError("Đang ở chế độ tự viết. Chọn đạo diễn Claude Code hoặc API miễn phí trong Cài đặt, hoặc thêm cảnh bằng tay.")
    busy_auto(pid)
    script, scenes = await run_in_threadpool(director.write_script, p, b.get("note", ""))
    return view(pipeline.store_script(pid, script, scenes))


@app.post("/api/projects/{pid}/package")
async def api_package(pid: str):
    """The posting pack: the director proposes title + thumbnail pairs, the linter ranks them, the best one is filled in."""
    p = load_project(pid)
    if core.get_settings()["director"] == "manual":
        raise RuntimeError("Đang ở chế độ tự viết: hãy tự gõ tiêu đề, bộ soát bên dưới vẫn chấm giúp bạn.")
    rows = await run_in_threadpool(director.package, p)

    def apply(pp):
        pp["script"] = pp.get("script") or dict(title=pp["title"], logline="", world="", palette=[], characters=[], caption="")
        pp["script"].update(post_title=rows[0]["title"], post_thumb=rows[0]["thumb"], post_scene=rows[0]["scene"],
                            post_options=[dict(title=r["title"], thumb=r["thumb"], scene=r["scene"], score=r["score"]) for r in rows])
    return view(update_project(pid, apply))


@app.post("/api/projects/{pid}/script/blank")
def api_script_blank(pid: str):
    def apply(p):
        p["script"] = p.get("script") or dict(title=p["title"], logline="", world="", palette=[], characters=[], caption="")
        if not p["scenes"]:
            p["scenes"] = [dict(id=f"s{i:02d}", visual="", narration="", motion="") for i in (1, 2, 3)]
    return view(update_project(pid, apply))


# ---------------------------------------------------------------- jobs
def start(pid, kind, label, fn):
    load_project(pid)
    return core.submit(pid, kind, label, fn).public()


def busy_auto(pid):
    if any(j.project == pid and j.kind == "auto" and j.status in ("queued", "running") for j in JOBS.values()):
        raise RuntimeError("Đang làm tự động các bước, hãy đợi xong hoặc bấm Dừng.")


@app.post("/api/projects/{pid}/auto")
async def api_auto(pid: str, req: Request):
    """Every step that is missing or out of date, in order, up to the finished film."""
    b = await req.json()
    size = b.get("sub_size") if b.get("sub_size") in pipeline.SUB_SIZES else None
    return start(pid, "auto", "Làm tự động", lambda j: pipeline.job_auto(j, pid, b.get("subtitles"), size))


@app.get("/api/voices")
def api_voices():
    prev = core.DATA / "voice_previews"
    have = {f.stem for f in prev.glob("*.wav")} if prev.exists() else set()
    return {"voices": [v | {"preview": f"/data-audio/{re.sub(r'[^\w]+', '_', v['id'])}.wav" if re.sub(r'[^\w]+', '_', v['id']) in have else None}
                       for v in pipeline.voices()]}


@app.post("/api/voices/preview")
async def api_voice_preview(req: Request):
    voice = (await req.json()).get("voice", "")
    return core.submit("_voices", "preview:" + voice, f"Nghe thử giọng {voice}", lambda j: pipeline.job_voice_preview(j, voice)).public()


@app.get("/data-audio/{name}")
def data_audio(name: str):
    f = core.DATA / "voice_previews" / Path(name).name
    if not f.exists():
        raise KeyError(name)
    return FileResponse(f)


@app.post("/api/projects/{pid}/voice")
async def api_voice(pid: str, req: Request):
    only = (await req.json()).get("scenes")
    return start(pid, "voice", "Lồng tiếng", lambda j: pipeline.job_voice(j, pid, only))


@app.post("/api/projects/{pid}/paper/build")
async def api_paper_build(pid: str, req: Request):
    note = (await req.json()).get("note", "")
    return start(pid, "build", "Dựng cảnh giấy", lambda j: pipeline.job_paper_build(j, pid, note))


@app.post("/api/projects/{pid}/paper/reset")
def api_paper_reset(pid: str):
    if any(j.project == pid and j.kind in ("build", "render", "auto") and j.status == "running" for j in JOBS.values()):
        raise RuntimeError("Đạo diễn đang làm việc, hãy bấm Dừng trước.")
    d = pdir(pid) / "paper"
    for name in ("scene.js", "frames"):
        f = d / name
        if f.is_dir():
            shutil.rmtree(f)
        elif f.exists():
            f.unlink()

    def apply(p):
        p["paper"] = {}
        for s in p["scenes"]:
            if (s.get("clip") or "").startswith("paper/"):
                s["clip"] = None
    return view(update_project(pid, apply))


@app.post("/api/projects/{pid}/paper/render")
def api_paper_render(pid: str):
    return start(pid, "render", "Render cảnh giấy", lambda j: pipeline.job_paper_render(j, pid))


@app.post("/api/projects/{pid}/comfy/images")
async def api_comfy_images(pid: str, req: Request):
    only = (await req.json()).get("scenes")
    return start(pid, "images", "Vẽ ảnh giấy bồi", lambda j: pipeline.job_comfy_images(j, pid, only))


@app.post("/api/projects/{pid}/comfy/videos")
async def api_comfy_videos(pid: str, req: Request):
    b = await req.json()
    fn = pipeline.job_kenburns if b.get("mode") == "kenburns" else pipeline.job_comfy_videos
    return start(pid, "motion", "Làm chuyển động", lambda j: fn(j, pid, b.get("scenes")))


@app.post("/api/projects/{pid}/assemble")
async def api_assemble(pid: str, req: Request):
    b = await req.json()
    size = b.get("sub_size") if b.get("sub_size") in pipeline.SUB_SIZES else "medium"
    return start(pid, "assemble", "Ghép phim", lambda j: pipeline.job_assemble(j, pid, b.get("subtitles", True), size))


async def save_upload(file: UploadFile, dest: Path, exts):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in exts:
        raise RuntimeError("Định dạng không hỗ trợ: " + (ext or "?"))
    dest = dest.with_suffix(ext)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "wb") as f:
        while chunk := await file.read(1 << 20):
            f.write(chunk)
    return dest


@app.post("/api/projects/{pid}/scenes/{sid}/image")
async def api_scene_image(pid: str, sid: str, file: UploadFile = File(...)):
    p = load_project(pid)
    if sid not in {s["id"] for s in p["scenes"]}:
        raise KeyError(sid)
    f = await save_upload(file, pdir(pid) / "images" / f"{sid}_up_{int(time.time())}", {".png", ".jpg", ".jpeg", ".webp"})
    return view(update_project(pid, lambda pp: [s.update(image=pipeline.rel(pid, f), image_src=None, clip=None, clip_src=None) for s in pp["scenes"] if s["id"] == sid]))


@app.post("/api/projects/{pid}/music")
async def api_music(pid: str, file: UploadFile = File(...)):
    load_project(pid)
    f = await save_upload(file, pdir(pid) / "audio" / "music", {".mp3", ".wav", ".m4a", ".ogg", ".flac"})
    return view(update_project(pid, lambda pp: pp.update(music=pipeline.rel(pid, f))))


@app.delete("/api/projects/{pid}/music")
def api_music_delete(pid: str):
    return view(update_project(pid, lambda pp: pp.update(music=None)))


@app.get("/api/jobs")
def api_jobs(project: str = ""):
    js = [j.public() for j in JOBS.values() if not project or j.project == project]
    return {"jobs": sorted(js, key=lambda j: -j["started"])[:30]}


@app.get("/api/jobs/{jid}")
def api_job(jid: str, since: int = 0):
    if jid not in JOBS:
        raise KeyError(jid)
    return JOBS[jid].public(since)


@app.post("/api/jobs/{jid}/cancel")
def api_job_cancel(jid: str):
    j = core.cancel(jid)
    if not j:
        raise KeyError(jid)
    return j.public()


# ---------------------------------------------------------------- files
@app.get("/p/{pid}/{path:path}")
def project_file(pid: str, path: str):
    root = pdir(pid).resolve()
    f = (root / path).resolve()
    if root not in f.parents or not f.is_file():
        raise KeyError(path)
    headers = {"Cache-Control": "no-cache"} if f.suffix in (".js", ".html", ".json") else {}
    return FileResponse(f, headers=headers)


app.mount("/", StaticFiles(directory=core.WEB, html=True), name="web")
