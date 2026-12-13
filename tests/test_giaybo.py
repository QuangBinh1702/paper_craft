"""Way 2 of the guide, Giấy bồi vẽ tay: FLUX stills and Wan2.2 motion through ComfyUI.
No 12 GB GPU here, so ComfyUI is replaced by a stand-in that speaks the same HTTP API and checks what it is sent."""
import json, threading, time
import pytest
from server import core, pipeline
from helpers import MockServer, add_voice, clip, image, probe, wait_job

WORKFLOWS = ("flux_paper_t2i.json", "wan22_i2v.json")


class Comfy:
    """mode: ok | reject | error | empty | slow. drop_node / drop_model make this ComfyUI lack something."""
    def __init__(self, tmp, mode="ok", drop_node=None, drop_model=None, vram_gb=24, wait_polls=1):
        self.mode, self.wait, self.vram = mode, wait_polls, vram_gb
        self.prompts, self.uploads, self.polls = [], [], {}
        self.png = image(tmp / "comfy.png", "104x184").read_bytes()
        self.mp4 = clip(tmp / "comfy.mp4", 2.0, "90x160").read_bytes()
        info = {}
        for name in WORKFLOWS:
            wf = json.loads((core.WORKFLOWS / name).read_text(encoding="utf-8"))
            for k, node in wf.items():
                if k.startswith("_") or node["class_type"] == drop_node:
                    continue
                req = info.setdefault(node["class_type"], {"input": {"required": {}}})["input"]["required"]
                for key, v in node["inputs"].items():
                    if isinstance(v, str) and key.endswith("_name"):
                        have = req.setdefault(key, [[]])[0]
                        if v != drop_model and v not in have:
                            have.append(v)
        self.info = info

    def __call__(self, method, path, query, body, headers):
        J = "application/json"
        if path == "/system_stats":
            return 200, J, json.dumps({"devices": [{"name": "cuda:0 Stand-in RTX", "vram_total": self.vram * 2 ** 30}]}).encode()
        if path == "/object_info":
            return 200, J, json.dumps(self.info).encode()
        if path == "/upload/image":
            assert b"filename=" in body and len(body) > 200
            self.uploads.append(len(body))
            return 200, J, json.dumps({"name": f"up_{len(self.uploads)}.png", "subfolder": "", "type": "input"}).encode()
        if path == "/prompt":
            if self.mode == "reject":
                return 400, J, json.dumps({"error": {"message": "Prompt outputs failed validation"}}).encode()
            wf = json.loads(body)["prompt"]
            assert "%" not in json.dumps(wf), "a placeholder was left unfilled"
            self.prompts.append(wf)
            return 200, J, json.dumps({"prompt_id": f"id{len(self.prompts)}"}).encode()
        if path.startswith("/history/"):
            pid = path.rsplit("/", 1)[1]
            self.polls[pid] = self.polls.get(pid, 0) + 1
            if self.mode == "slow" or self.polls[pid] <= self.wait:
                return 200, J, b"{}"                                   # still in the queue
            if self.mode == "error":
                return 200, J, json.dumps({pid: {"status": {"status_str": "error", "completed": False,
                                                           "messages": [["execution_error", {"exception_message": "CUDA out of memory"}]]}}}).encode()
            if self.mode == "empty":
                return 200, J, json.dumps({pid: {"status": {"status_str": "success", "completed": True}, "outputs": {}}}).encode()
            video = any(n["class_type"] == "SaveVideo" for n in self.prompts[int(pid[2:]) - 1].values())
            out = {"15": {"images": [{"filename": f"{pid}.mp4", "subfolder": "xuonggiay", "type": "output"}], "animated": [True]}} if video \
                else {"11": {"images": [{"filename": f"{pid}.png", "subfolder": "xuonggiay", "type": "output"}]}}
            return 200, J, json.dumps({pid: {"status": {"status_str": "success", "completed": True}, "outputs": out}}).encode()
        if path == "/view":
            assert query["subfolder"] == "xuonggiay" and query["type"] == "output"
            return (200, "video/mp4", self.mp4) if query["filename"].endswith(".mp4") else (200, "image/png", self.png)
        return 404, "text/plain", b"?"


@pytest.fixture
def comfy(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "COMFY_POLL", 0.02)
    running = []

    def start(**kw):
        c = Comfy(tmp_path, **kw)
        srv = MockServer(c)
        core.save_settings({"comfy_url": srv.__enter__() + "/"})
        running.append(srv)
        return c
    yield start
    for srv in running:
        srv.__exit__()


def test_status_reports_the_gpu(comfy):
    comfy(vram_gb=24)
    st = pipeline.comfy_status()
    assert st["ok"] and st["vram_gb"] == 24.0 and st["enough"] is True and "RTX" in st["device"]
    comfy(vram_gb=8)
    assert pipeline.comfy_status()["enough"] is False, "8 GB is flagged as too little for FLUX + Wan2.2"


def test_status_when_comfyui_is_not_running():
    core.save_settings({"comfy_url": "http://127.0.0.1:9"})
    st = pipeline.comfy_status()
    assert st["ok"] is False and st["error"]


@pytest.mark.parametrize("fmt,size", [("reel", (832, 1472)), ("1080p", (1472, 832)), ("square", (1152, 1152))])
def test_images_one_per_scene_with_a_fixed_seed(comfy, make_project, job, fmt, size):
    c = comfy()
    p = make_project(fmt=fmt, narrs=("Một.", "Hai.", "Ba."), seed=4242)
    core.update_project(p["id"], lambda pp: pp["scenes"][2].update(image_prompt=""))
    pipeline.job_comfy_images(job, p["id"])
    got = core.load_project(p["id"])
    d = core.pdir(p["id"])
    assert all((d / s["image"]).read_bytes() == c.png for s in got["scenes"]) and len(c.prompts) == 3
    assert [wf["5"]["inputs"]["text"] for wf in c.prompts] == ["paper cutout style, scene 1", "paper cutout style, scene 2",
                                                               "paper cutout style, cảnh số 3"], "no prompt: the LoRA trigger + what the scene shows"
    assert {wf["9"]["inputs"]["seed"] for wf in c.prompts} == {4242}, "one seed for the whole film keeps the character consistent"
    assert {(wf["8"]["inputs"]["width"], wf["8"]["inputs"]["height"]) for wf in c.prompts} == {size}
    assert [wf["11"]["inputs"]["filename_prefix"] for wf in c.prompts] == [f"xuonggiay/{p['id']}_s0{i}" for i in (1, 2, 3)]


def test_redrawing_one_scene_leaves_the_others_and_drops_its_old_clip(comfy, make_project, job):
    c = comfy()
    p = make_project(narrs=("Một.", "Hai."))
    core.update_project(p["id"], lambda pp: [s.update(image="images/old.png", clip="clips/old.mp4") for s in pp["scenes"]])
    pipeline.job_comfy_images(job, p["id"], only=["s02"])
    a, b = core.load_project(p["id"])["scenes"]
    assert len(c.prompts) == 1 and a["image"] == "images/old.png" and a["clip"] == "clips/old.mp4"
    assert b["image"].startswith("images/s02_") and b["clip"] is None, "a new picture needs new motion"


def test_motion_uploads_each_still_and_saves_each_clip(comfy, make_project, job):
    c = comfy()
    p = make_project(fmt="reel", narrs=("Một.", "Hai.", "Ba."), seed=7)
    d = core.pdir(p["id"])

    def imgs(pp):
        for s in pp["scenes"][:2]:
            image(d / "images" / f"{s['id']}.png")
            s["image"] = f"images/{s['id']}.png"
        pp["scenes"][1]["motion_prompt"] = ""
    core.update_project(p["id"], imgs)
    pipeline.job_comfy_videos(job, p["id"])
    got = core.load_project(p["id"])["scenes"]
    assert len(c.uploads) == 2 and len(c.prompts) == 2, "only scenes that have a picture"
    assert [wf["5"]["inputs"]["image"] for wf in c.prompts] == ["up_1.png", "up_2.png"]
    assert [wf["6"]["inputs"]["text"] for wf in c.prompts] == ["slow pan", "lia chậm"], "falls back to the scene's own motion note"
    assert (c.prompts[0]["8"]["inputs"]["width"], c.prompts[0]["8"]["inputs"]["height"]) == (720, 1280)
    assert c.prompts[0]["11"]["inputs"]["noise_seed"] == 7 and c.prompts[0]["12"]["inputs"]["noise_seed"] == 7
    assert all((d / s["clip"]).read_bytes() == c.mp4 and s["clip"].endswith(".mp4") for s in got[:2]) and not got[2].get("clip")


def test_motion_needs_pictures(comfy, make_project, job):
    comfy()
    with pytest.raises(RuntimeError, match="Chưa có ảnh"):
        pipeline.job_comfy_videos(job, make_project()["id"])


@pytest.mark.parametrize("kw,msg", [
    (dict(drop_node="FluxGuidance"), "thiếu node «FluxGuidance»"),
    (dict(drop_model="paper-cutout-style.safetensors"), "chưa có file mô hình «paper-cutout-style.safetensors»"),
    (dict(drop_model="flux1-dev.safetensors"), "flux1-dev.safetensors"),
    (dict(mode="reject"), "từ chối workflow"),
    (dict(mode="error"), "CUDA out of memory"),
    (dict(mode="empty"), "không trả về file"),
])
def test_what_comfyui_lacks_is_named_in_plain_words(comfy, make_project, job, kw, msg):
    c = comfy(**kw)
    p = make_project()
    with pytest.raises(RuntimeError, match=msg):
        pipeline.job_comfy_images(job, p["id"])
    assert not core.load_project(p["id"])["scenes"][0].get("image")
    if "drop_node" in kw or "drop_model" in kw:
        assert not c.prompts, "nothing is queued when a part is missing: no long wait for a cryptic failure"


def test_model_lists_in_the_newer_comfyui_format(comfy, make_project, job):
    c = comfy()
    for node in c.info.values():
        req = node["input"]["required"]
        for k in list(req):
            req[k] = ["COMBO", {"options": req[k][0]}]
    p = make_project()
    pipeline.job_comfy_images(job, p["id"])                     # everything present: runs
    assert len(c.prompts) == 2
    c.info["LoraLoaderModelOnly"]["input"]["required"]["lora_name"] = ["COMBO", {"options": ["khac.safetensors"]}]
    with pytest.raises(RuntimeError, match="paper-cutout-style.safetensors"):
        pipeline.job_comfy_images(job, p["id"])


def test_missing_wan_model_is_caught_before_upload_work_is_wasted(comfy, make_project, job):
    c = comfy(drop_model="wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors")
    p = make_project()
    d = core.pdir(p["id"])
    core.update_project(p["id"], lambda pp: [(image(d / "images" / f"{s['id']}.png"), s.update(image=f"images/{s['id']}.png")) for s in pp["scenes"]])
    with pytest.raises(RuntimeError, match="wan2.2_i2v_low_noise"):
        pipeline.job_comfy_videos(job, p["id"])
    assert not c.prompts


def test_comfyui_down(make_project, job):
    core.save_settings({"comfy_url": "http://127.0.0.1:9"})
    p = make_project()
    with pytest.raises(RuntimeError, match="Không kết nối được ComfyUI tại http://127.0.0.1:9"):
        pipeline.job_comfy_images(job, p["id"])
    with pytest.raises(RuntimeError, match="Không kết nối được ComfyUI"):
        pipeline.job_comfy_videos(job, p["id"])


def test_stop_while_comfyui_is_working(comfy, make_project, job):
    c = comfy(mode="slow")
    p = make_project()

    def press_stop():                       # once ComfyUI has been asked twice how it is doing
        while sum(c.polls.values()) < 2:
            time.sleep(0.01)
        job.cancelled = True
    threading.Thread(target=press_stop, daemon=True).start()
    t0 = time.time()
    with pytest.raises(core.Cancelled):
        pipeline.job_comfy_images(job, p["id"])
    assert time.time() - t0 < 15 and len(c.prompts) == 1 and sum(c.polls.values()) >= 2


def test_whole_way_two_through_the_api(comfy, client, make_project, monkeypatch):
    """Script -> voice -> FLUX stills -> Wan2.2 clips -> film with subtitles, driven the way the page drives it."""
    c = comfy(wait_polls=2)
    p = make_project(fmt="reel", narrs=("Chú thỏ giấy bước ra khỏi hang. Trời đã sáng.", "Rồi chú gặp một con rùa."))
    pid = p["id"]
    add_voice(p, {"s01": 3.0, "s02": 1.5})
    for path, body in (("comfy/images", {}), ("comfy/videos", {}), ("assemble", dict(subtitles=True, sub_size="small"))):
        j = wait_job(client.post(f"/api/projects/{pid}/{path}", json=body).json()["id"], 240)
        assert j.status == "done", (path, j.error, j.log[-3:])
    got = client.get(f"/api/projects/{pid}").json()
    f, d = got["final"], core.pdir(pid)
    assert len(c.prompts) == 4 and len(c.uploads) == 2
    assert f["sub"] and f["clean"] and f["sub_size"] == "small" and f["dur"] == pytest.approx(3.0 + 1.5 + 2 * 0.85 + pipeline.END_HOLD, abs=0.05)
    m = probe(d / f["sub"])
    assert (m["w"], m["h"]) == (1080, 1920) and m["dur"] == pytest.approx(f["dur"], abs=0.12), "2 s AI clips were stretched to the narration"
    assert client.get(f"/p/{pid}/{f['srt']}").status_code == 200 and client.get(f"/p/{pid}/{f['clean']}").status_code == 200
    row = next(x for x in client.get("/api/projects").json()["projects"] if x["id"] == pid)
    assert row["final"] is True and row["dur"] == f["dur"] and row["thumb"].startswith(f"/p/{pid}/out/poster.jpg")


def test_no_gpu_route_through_the_api(client, make_project, tmp_path):
    """The same way without ComfyUI: upload your own stills, let the paper camera move them."""
    core.save_settings({"comfy_url": "http://127.0.0.1:9"})
    p = make_project(fmt="square", narrs=("Một cảnh.", "Hai cảnh."))
    pid = p["id"]
    add_voice(p)
    j = wait_job(client.post(f"/api/projects/{pid}/comfy/images", json={}).json()["id"])
    assert j.status == "error" and "Không kết nối được ComfyUI" in j.error
    png = image(tmp_path / "mine.png", "640x480").read_bytes()
    for sid in ("s01", "s02"):
        assert client.post(f"/api/projects/{pid}/scenes/{sid}/image", files=dict(file=("mine.png", png, "image/png"))).status_code == 200
    for path, body in (("comfy/videos", dict(mode="kenburns")), ("assemble", dict(subtitles=False))):
        j = wait_job(client.post(f"/api/projects/{pid}/{path}", json=body).json()["id"], 240)
        assert j.status == "done", (path, j.error)
    f = client.get(f"/api/projects/{pid}").json()["final"]
    m = probe(core.pdir(pid) / f["file"])
    assert (m["w"], m["h"]) == (1080, 1080) and f["subtitles"] is False and f["sub"] is None
