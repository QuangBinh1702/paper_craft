"""The four steps stay in step. Every output remembers what it was made from, so an edit to the script, the voice or
the pictures marks exactly the later steps that need redoing; one automatic run then redoes only those, in order.
The real builder, voice and edit are replaced by stand-ins that record what they were asked to do."""
import shutil, threading, time
import pytest
from server import core, director, pipeline
from helpers import add_voice, add_clips, wait_job, ff


def built(make_project, n=3, **kw):
    """A papercraft film whose every step is done and up to date."""
    p = make_project(style="papercraft", narrs=tuple(f"Lời kể của cảnh số {i}." for i in range(1, n + 1)), **kw)
    p = add_voice(p)
    d = pipeline.scaffold_paper(p["id"])
    (d / "scene.js").write_text("// cảnh giấy\n", encoding="utf-8")
    p = add_clips(p)
    tm = pipeline.timing(p)
    root = core.pdir(p["id"])                       # real files where the page will look for them
    (d / "frames").mkdir(exist_ok=True)
    (root / "out").mkdir(exist_ok=True)
    for s in p["scenes"]:
        shutil.copy2(root / s["clip"], d / "frames" / f"{s['id']}.mp4")
    shutil.copy2(root / p["scenes"][0]["clip"], root / "out" / "final.mp4")
    ff("-i", root / "out" / "final.mp4", "-frames:v", "1", root / "out" / "poster.jpg")

    def apply(pp):
        pp["paper"] = dict(session="phien", built=1, report="Xong.", timing=tm, rtiming=tm, rendered=2, pending=[],
                           src={s["id"]: pipeline.scene_src(s) for s in pp["scenes"]}, world=pipeline.world_src(pp))
        for s in pp["scenes"]:
            s["clip"], s["clip_v"] = f"paper/frames/{s['id']}.mp4", 2
        pp["final"] = dict(file="out/final.mp4", at=3, subtitles=True, sub_size="large", src=pipeline.edit_src(pp))
    return core.update_project(p["id"], apply)


def edit(pid, fn):
    return core.update_project(pid, fn)


def test_a_finished_film_has_nothing_left_to_do(make_project):
    s = pipeline.sync(built(make_project))
    assert s["steps"] == dict(script="ok", voice="ok", visual="ok", edit="ok")
    assert s["plan"] == [] and s["todo"] == []


def test_an_edited_scene_marks_the_picture_and_the_film_out_of_date(make_project):
    p = built(make_project)
    p = edit(p["id"], lambda pp: pp["scenes"][1].update(visual="Thỏ đứng trên đồi, gió thổi tung khăn đỏ."))
    s = pipeline.sync(p)
    assert s["visual"]["changed"] == ["s02"] and s["visual"]["update"]
    assert s["steps"]["visual"] == "stale" and s["steps"]["edit"] == "stale" and s["steps"]["voice"] == "ok"
    assert s["plan"] == ["build", "render", "assemble"]
    assert "Cập nhật cảnh giấy theo kịch bản mới (1 cảnh)" in s["todo"]
    note = pipeline.sync_note(p)
    assert "s02 (cảnh 2" in note and "gió thổi tung khăn đỏ" in note and "s01" not in note


def test_a_new_voice_marks_every_reading_and_its_timing(make_project):
    p = built(make_project)
    p = edit(p["id"], lambda pp: pp.update(voice="Mai Anh"))
    s = pipeline.sync(p)
    assert s["voice"]["stale"] == ["s01", "s02", "s03"] and s["steps"]["voice"] == "stale"
    assert s["plan"][0] == "voice" and s["plan"][-1] == "assemble"


def test_a_longer_reading_moves_the_cuts_and_the_director_is_told(make_project):
    p = built(make_project)
    p = edit(p["id"], lambda pp: pp["scenes"][0]["audio"].update(dur=3.4))
    s = pipeline.sync(p)
    assert s["visual"]["moved"] == ["s01", "s02", "s03"], "every later shot starts later"
    note = pipeline.sync_note(p)
    assert "Thời lượng đã đổi" in note and "(trước:" in note


def test_added_and_removed_scenes_are_named(make_project):
    p = built(make_project)
    p = edit(p["id"], lambda pp: pp.update(scenes=[pp["scenes"][0], pp["scenes"][2],
                                                   dict(id="s04", visual="Cảnh mới: hai bạn ngủ.", narration="", motion="đứng yên")]))
    s = pipeline.sync(p)
    assert s["visual"]["added"] == ["s04"] and s["visual"]["removed"] == ["s02"]
    note = pipeline.sync_note(p)
    assert "Cảnh MỚI" in note and "Đã xoá khỏi kịch bản: s02" in note and "Danh sách shot bây giờ" in note


def test_new_clips_make_the_film_out_of_date(make_project):
    p = built(make_project)
    p = edit(p["id"], lambda pp: pp["scenes"][2].update(clip_v=9))
    s = pipeline.sync(p)
    assert s["steps"]["edit"] == "stale" and s["plan"] == ["assemble"] and s["todo"] == ["Ghép lại phim"]


def test_giaybo_redraws_only_what_its_prompt_no_longer_matches(make_project):
    p = make_project(style="giaybo")
    p = add_voice(p)

    def drawn(pp):
        for s in pp["scenes"]:
            s.update(image=f"images/{s['id']}.png", image_src=pipeline._h(pipeline.image_prompt(s)),
                     clip=f"clips/{s['id']}.mp4", clip_src=f"images/{s['id']}.png", clip_v=1)
        pp["final"] = dict(file="out/f.mp4", at=2, src=pipeline.edit_src(pp))
    p = edit(p["id"], drawn)
    assert pipeline.sync(p)["plan"] == []
    p = edit(p["id"], lambda pp: pp["scenes"][0].update(image_prompt="paper cutout, a rabbit at dawn"))
    s = pipeline.sync(p)
    assert s["visual"]["images"] == ["s01"] and s["visual"]["clips"] == ["s01"] and s["plan"] == ["images", "motion", "assemble"]


class Line:
    """Stands in for the four steps: records which ran, in order, and leaves the project as the real step would."""
    def __init__(self, monkeypatch):
        self.ran = []
        self.prompts = []
        monkeypatch.setattr(pipeline, "job_voice", self.voice)
        monkeypatch.setattr(pipeline, "job_paper_render", self.render)
        monkeypatch.setattr(pipeline, "job_assemble", self.assemble)
        monkeypatch.setattr(director, "run_builder", self.builder)

    def voice(self, job, pid, only=None):
        self.ran.append(("voice", sorted(only or [])))
        p = core.load_project(pid)
        add_voice(dict(id=pid, scenes=[s for s in p["scenes"] if s["id"] in (only or [])]), durs={i: 2.2 for i in only or []})
        core.update_project(pid, lambda pp: [s["audio"].update(voice=pp.get("voice") or "") for s in pp["scenes"] if s.get("audio")])
        job.say("voice", 1.0)

    def builder(self, job, p, prompt, resume=None, span=(0.03, 0.95)):
        self.ran.append(("build", resume))
        self.prompts.append(prompt)
        (core.pdir(p["id"]) / "paper" / "scene.js").write_text("// cảnh giấy mới\n", encoding="utf-8")
        return "Đã cập nhật.", resume or "phien"

    def render(self, job, pid):
        self.ran.append(("render",))
        tm = pipeline.timing(core.load_project(pid))
        core.update_project(pid, lambda pp: ([s.update(clip=f"paper/frames/{s['id']}.mp4", clip_v=int(time.time()) + 50) for s in pp["scenes"]],
                                             pp["paper"].update(rendered=5, rtiming=tm)))

    def assemble(self, job, pid, subtitles=True, sub_size="medium"):
        self.ran.append(("assemble", subtitles, sub_size))
        core.update_project(pid, lambda pp: pp.update(final=dict(file="out/f2.mp4", at=int(time.time()) + 100, subtitles=subtitles,
                                                                 sub_size=sub_size, src=pipeline.edit_src(pp))))


def test_one_click_redoes_only_what_an_edit_made_stale_in_order(make_project, job, monkeypatch):
    line = Line(monkeypatch)
    p = built(make_project)
    edit(p["id"], lambda pp: pp["scenes"][1].update(visual="Thỏ đứng trên đồi, gió thổi tung khăn đỏ."))
    pipeline.job_auto(job, p["id"])
    assert line.ran == [("build", "phien"), ("render",), ("assemble", True, "large")], "no voice: nothing it reads changed"
    assert "gió thổi tung khăn đỏ" in line.prompts[0] and "Kịch bản đã được sửa" in line.prompts[0]
    assert pipeline.sync(core.load_project(p["id"]))["plan"] == [], "after the run every step matches again"
    assert job.progress == 1.0


def test_one_click_from_a_new_voice_goes_all_the_way(make_project, job, monkeypatch):
    line = Line(monkeypatch)
    p = built(make_project)
    edit(p["id"], lambda pp: pp.update(voice="Mai Anh"))
    pipeline.job_auto(job, p["id"])
    assert [r[0] for r in line.ran] == ["voice", "build", "render", "assemble"], "the new readings are longer: the cuts move"
    assert line.ran[0] == ("voice", ["s01", "s02", "s03"])
    assert "Thời lượng đã đổi" in line.prompts[0]
    assert pipeline.sync(core.load_project(p["id"]))["plan"] == []


def test_one_click_on_a_finished_film_does_nothing(make_project, job, monkeypatch):
    line = Line(monkeypatch)
    pipeline.job_auto(job, built(make_project)["id"])
    assert line.ran == [] and "đã khớp" in job.message


def test_one_click_without_a_script_in_manual_mode_says_why(make_project, job, monkeypatch):
    Line(monkeypatch)
    p = make_project(style="papercraft")
    edit(p["id"], lambda pp: pp.update(scenes=[]))
    core.save_settings(dict(director="manual"))
    with pytest.raises(RuntimeError, match="tự viết"):
        pipeline.job_auto(job, p["id"])


def test_a_change_request_carries_the_script_edits_along(make_project, job, monkeypatch):
    line = Line(monkeypatch)
    p = built(make_project)
    edit(p["id"], lambda pp: pp["scenes"][2].update(motion="máy quay bay vòng quanh hai bạn"))
    pipeline.job_paper_build(job, p["id"], "cho thỏ to hơn")
    assert "cho thỏ to hơn" in line.prompts[0] and "máy quay bay vòng quanh hai bạn" in line.prompts[0]
    s = pipeline.sync(core.load_project(p["id"]))
    assert not s["visual"]["update"] and s["plan"] == ["render", "assemble"], "the build caught up; only render and edit remain"


def test_catching_up_with_nothing_changed_builds_nothing(make_project, job, monkeypatch):
    line = Line(monkeypatch)
    pipeline.job_paper_build(job, built(make_project)["id"], "")
    assert line.ran == [] and "khớp" in job.message


def test_the_automatic_run_and_single_steps_never_overlap(make_project):
    p = make_project()
    gate = threading.Event()
    a = core.submit(p["id"], "auto", "Làm tự động", lambda j: gate.wait(5))
    try:
        with pytest.raises(RuntimeError, match="tự động"):
            core.submit(p["id"], "voice", "Lồng tiếng", lambda j: None)
    finally:
        gate.set()
    wait_job(a.id)
    gate2 = threading.Event()
    v = core.submit(p["id"], "voice", "Lồng tiếng", lambda j: gate2.wait(5))
    try:
        with pytest.raises(RuntimeError, match="Lồng tiếng"):
            core.submit(p["id"], "auto", "Làm tự động", lambda j: None)
    finally:
        gate2.set()
    wait_job(v.id)


def test_the_project_view_carries_the_sync_and_the_run_starts(make_project, client, monkeypatch):
    line = Line(monkeypatch)
    p = built(make_project)
    edit(p["id"], lambda pp: pp["scenes"][0].update(clip_v=99))
    v = client.get(f"/api/projects/{p['id']}").json()
    assert v["sync"]["steps"]["edit"] == "stale" and v["sync"]["todo"] == ["Ghép lại phim"]
    r = client.post(f"/api/projects/{p['id']}/auto", json={"subtitles": False, "sub_size": "small"})
    assert r.status_code == 200 and r.json()["kind"] == "auto"
    j = wait_job(r.json()["id"])
    assert j.status == "done" and line.ran == [("assemble", False, "small")]
    assert client.get(f"/api/projects/{p['id']}").json()["sync"]["steps"]["edit"] == "ok"
