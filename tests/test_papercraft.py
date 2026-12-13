"""Way 1 of the guide, Papercraft: Claude Code builds the paper world, capture.py renders it.
The build itself costs 15-40 minutes of Claude per pass, so here the builder is replaced by a stand-in and the
orchestration around it is what is tested: passes, resume, saved progress, change requests, render calls."""
import shutil
from pathlib import Path
import pytest
from server import core, director, pipeline
from helpers import clip, probe, add_voice


class Builder:
    """Stands in for director.run_builder: records each call, writes scene.js on the first one."""
    def __init__(self, fail_on=None, write=True):
        self.calls, self.fail_on, self.write = [], fail_on, write

    def __call__(self, job, p, prompt, resume=None, span=(0.03, 0.95)):
        self.calls.append(dict(prompt=prompt, resume=resume, span=span))
        if self.fail_on == len(self.calls):
            raise RuntimeError("Claude Code dừng giữa chừng: hết hạn mức")
        d = core.pdir(p["id"]) / "paper"
        if self.write:
            with open(d / "scene.js", "a", encoding="utf-8") as f:
                f.write(f"// pass {len(self.calls)}\n")
            (d / "frames").mkdir(exist_ok=True)
            (d / "frames" / "dbg_scratch.png").write_bytes(b"x")
            (d / "frames" / "a1.png").write_bytes(b"x")
            (d / "_patch2.py").write_text("x", encoding="utf-8")
            (d / "scene.pass1.bak.js").write_text("x", encoding="utf-8")
            (d / "frames" / "s01.png").write_bytes(b"x")
            (d / "frames" / "poster.png").write_bytes(b"x")
        return f"Báo cáo lần {len(self.calls)}", "phien-1"


@pytest.fixture
def builder(monkeypatch):
    def install(**kw):
        b = Builder(**kw)
        monkeypatch.setattr(director, "run_builder", b)
        return b
    return install


def paper_project(make_project, n, fmt="reel"):
    return make_project(style="papercraft", fmt=fmt, narrs=tuple(f"Lời kể của cảnh số {i}." for i in range(1, n + 1)))


def test_scaffold_copies_the_fixed_kit(make_project):
    p = paper_project(make_project, 2)
    d = pipeline.scaffold_paper(p["id"])
    assert (d / "harness.js").exists() and (d / "lib").is_dir() and (d / "three" / "three.module.js").exists()
    assert (d / "examples" / "countryside.js").exists(), "a scene that borrows from the skill's examples resolves them"
    html = (d / "index.html").read_text(encoding="utf-8")
    assert './scene.js' in html and '"papercraft/": "./"' in html and '"three": "./three/three.module.js"' in html
    (d / "lib" / "mine.txt").write_text("giữ", encoding="utf-8")
    pipeline.scaffold_paper(p["id"])
    assert (d / "lib" / "mine.txt").exists(), "a second scaffold does not wipe the project's kit"


def test_short_film_is_built_in_one_pass(make_project, job, builder):
    b = builder()
    p = paper_project(make_project, 3)
    pipeline.job_paper_build(job, p["id"], "tông màu hoàng hôn")
    got = core.load_project(p["id"])
    d = core.pdir(p["id"]) / "paper"
    brief = (d / "BRIEF.md").read_text(encoding="utf-8")
    assert len(b.calls) == 1 and b.calls[0]["resume"] is None and "BRIEF.md" in b.calls[0]["prompt"]
    assert "tông màu hoàng hôn" in brief and "passes" not in brief and "3 shots" in brief
    assert got["paper"]["session"] == "phien-1" and got["paper"]["pending"] == [] and got["paper"]["report"] == "Báo cáo lần 1"
    assert [t["id"] for t in got["paper"]["timing"]] == ["s01", "s02", "s03"]
    assert sorted(f.name for f in (d / "frames").iterdir()) == ["poster.png", "s01.png"], "scratch stills are cleaned up, the shots' own stay"
    assert sorted(f.name for f in d.iterdir() if f.is_file()) == ["BRIEF.md", "harness.js", "index.html", "scene.js"], "and the builder's patch scripts and backups"


@pytest.mark.parametrize("n,groups", [(7, [4, 3]), (10, [4, 3, 3]), (22, [4, 4, 4, 4, 3, 3])])
def test_long_film_is_built_in_passes_in_one_session(make_project, job, builder, n, groups):
    b = builder()
    p = paper_project(make_project, n)
    pipeline.job_paper_build(job, p["id"])
    got = core.load_project(p["id"])
    assert len(b.calls) == len(groups) and b.calls[0]["resume"] is None
    assert all(c["resume"] == "phien-1" for c in b.calls[1:]), "every later pass continues the first pass's session"
    brief = (core.pdir(p["id"]) / "paper" / "BRIEF.md").read_text(encoding="utf-8")
    assert f"built in {len(groups)} passes" in brief and f"- s{n:02d}:" in brief, "the first pass already knows every shot"
    first = 1
    for k, (c, size) in enumerate(zip(b.calls, groups), 1):
        if k > 1:
            assert f"Pass {k} of {len(groups)}" in c["prompt"] and f"s{first:02d}..s{first + size - 1:02d}" in c["prompt"]
        first += size
    spans = [c["span"] for c in b.calls]
    assert all(a[1] <= b_[0] + 1e-9 for a, b_ in zip(spans, spans[1:])) and spans[-1][1] <= 0.95 + 1e-9, "progress only moves forward"
    assert got["paper"]["pending"] == [] and got["paper"]["report"] == f"Báo cáo lần {len(groups)}"


def test_a_stopped_long_build_keeps_its_progress_and_continues(make_project, job, builder):
    b = builder(fail_on=2)
    p = paper_project(make_project, 10)
    with pytest.raises(RuntimeError, match="hết hạn mức"):
        pipeline.job_paper_build(job, p["id"])
    mid = core.load_project(p["id"])["paper"]
    assert mid["session"] == "phien-1" and mid["pending"] == [["s05", "s06", "s07"], ["s08", "s09", "s10"]] and mid["report"] == "Báo cáo lần 1"
    b2 = builder()
    pipeline.job_paper_build(core.Job(p["id"], "build", "b"), p["id"], "")          # "Dựng tiếp các cảnh còn lại"
    assert len(b2.calls) == 2 and all(c["resume"] == "phien-1" for c in b2.calls), "no fresh start: only the two missing passes"
    assert "Pass 2 of 3" in b2.calls[0]["prompt"] and "Pass 3 of 3" in b2.calls[1]["prompt"]
    assert core.load_project(p["id"])["paper"]["pending"] == []


def test_change_request_resumes_the_session_and_retires_old_clips(make_project, job, builder):
    b = builder()
    p = paper_project(make_project, 3)
    pipeline.job_paper_build(job, p["id"])
    core.update_project(p["id"], lambda pp: (pp["scenes"][0].update(clip="paper/frames/s01.mp4"), pp["scenes"][1].update(clip="clips/mine.mp4"),
                                             pp["paper"].update(rendered=123)))
    pipeline.job_paper_build(job, p["id"], "cho thỏ to hơn")
    got = core.load_project(p["id"])
    assert len(b.calls) == 2 and b.calls[1]["resume"] == "phien-1" and "cho thỏ to hơn" in b.calls[1]["prompt"]
    assert got["scenes"][0]["clip"] is None and got["scenes"][1]["clip"] == "clips/mine.mp4", "paper clips are stale after a change; others stay"
    assert got["paper"]["rendered"] is None and got["paper"]["report"] == "Báo cáo lần 2"


def test_change_request_on_a_half_built_film_also_finishes_it(make_project, job, builder):
    builder(fail_on=2)
    p = paper_project(make_project, 7)
    with pytest.raises(RuntimeError):
        pipeline.job_paper_build(job, p["id"])
    b = builder()
    pipeline.job_paper_build(job, p["id"], "trời tối hơn")
    assert len(b.calls) == 2 and "trời tối hơn" in b.calls[0]["prompt"] and "Pass 2 of 2" in b.calls[1]["prompt"]
    assert core.load_project(p["id"])["paper"]["pending"] == []


def test_rebuild_after_reset_starts_fresh(make_project, job, builder, client):
    b = builder()
    p = paper_project(make_project, 3)
    pipeline.job_paper_build(job, p["id"])
    client.post(f"/api/projects/{p['id']}/paper/reset")
    pipeline.job_paper_build(job, p["id"], "làm lại từ đầu")
    assert b.calls[1]["resume"] is None and "BRIEF.md" in b.calls[1]["prompt"], "a note after a reset is a new brief, not a revision"


def test_builder_that_writes_nothing_is_an_error(make_project, job, builder):
    builder(write=False)
    p = paper_project(make_project, 3)
    with pytest.raises(RuntimeError, match="chưa viết scene.js"):
        pipeline.job_paper_build(job, p["id"])
    assert not core.load_project(p["id"])["paper"].get("session")


def test_build_needs_a_script(make_project, job, builder):
    builder()
    with pytest.raises(RuntimeError, match="Chưa có kịch bản"):
        pipeline.job_paper_build(job, make_project(style="papercraft", narrs=())["id"])


# ---- render: what capture.py is asked for
class Capture:
    def __init__(self, tmp, produce=("with_audio",)):
        self.cmds, self.produce = [], produce
        self.clip = clip(tmp / "shot.mp4", 1.0, "108x192")

    def run(self, cmd, cwd=None, env=None, stdin_text=None, on_line=None, timeout=None):
        cmd = [str(c) for c in cmd]
        self.cmds.append(cmd)
        mode = "with_audio" if "--audio" in cmd else "silent"
        if mode in self.produce:
            frames = Path(cmd[2]) / "frames"
            frames.mkdir(exist_ok=True)
            for shot in [c for c in cmd if ":timeline=" in c]:
                shutil.copy2(self.clip, frames / f"{shot.split(':')[0]}.mp4")
                if on_line:
                    on_line(f"  {shot.split(':')[0]}  30 frames -> frames/{shot.split(':')[0]}.mp4")
        return (0 if mode in self.produce else 1), "page error: boom" if mode not in self.produce else "ok"


@pytest.mark.parametrize("fmt,size", [("reel", "1080x1920"), ("1080p", "1920x1080"), ("square", "1080x1080")])
def test_render_asks_for_each_shot_at_its_cut_times(make_project, job, tmp_path, monkeypatch, builder, fmt, size):
    builder()
    p = paper_project(make_project, 3, fmt)
    add_voice(p, {"s01": 2.0, "s02": 3.5, "s03": 1.25})
    pipeline.job_paper_build(job, p["id"])
    cap = Capture(tmp_path)
    monkeypatch.setattr(job, "run", cap.run)
    pipeline.job_paper_render(job, p["id"])
    cmd = cap.cmds[0]
    tm = pipeline.timing(core.load_project(p["id"]))
    assert cmd[1].endswith("capture.py") and cmd[2].endswith("paper")
    assert cmd[3:6] == [f"{t['id']}:timeline={t['dur']:.3f},30,{t['from']:.3f}" for t in tm], "shots come right after the project path"
    assert cmd[6:] == ["--size", size, "--audio"] and len(cap.cmds) == 1
    got = core.load_project(p["id"])
    assert [s["clip"] for s in got["scenes"]] == [f"paper/frames/s0{i}.mp4" for i in (1, 2, 3)] and got["paper"]["rendered"]


def test_render_retries_without_paper_sound_then_reports(make_project, job, tmp_path, monkeypatch, builder):
    builder()
    p = paper_project(make_project, 2)
    pipeline.job_paper_build(job, p["id"])
    cap = Capture(tmp_path, produce=("silent",))
    monkeypatch.setattr(job, "run", cap.run)
    pipeline.job_paper_render(job, p["id"])
    assert len(cap.cmds) == 2 and "--audio" in cap.cmds[0] and "--audio" not in cap.cmds[1]
    assert all(s["clip"] for s in core.load_project(p["id"])["scenes"])
    shutil.rmtree(core.pdir(p["id"]) / "paper" / "frames")
    cap = Capture(tmp_path, produce=())
    monkeypatch.setattr(job, "run", cap.run)
    with pytest.raises(RuntimeError, match="Không render được cảnh s01, s02"):
        pipeline.job_paper_render(job, p["id"])


def test_render_before_build(make_project, job):
    with pytest.raises(RuntimeError, match="Chưa dựng cảnh giấy"):
        pipeline.job_paper_render(job, paper_project(make_project, 2)["id"])


def test_render_warns_when_the_voice_changed_after_the_build(make_project, job, tmp_path, monkeypatch, builder):
    builder()
    p = paper_project(make_project, 2)
    pipeline.job_paper_build(job, p["id"])
    add_voice(p, {"s01": 5.0, "s02": 5.0})
    monkeypatch.setattr(job, "run", Capture(tmp_path).run)
    pipeline.job_paper_render(job, p["id"])
    assert any("thời lượng lời kể đã đổi" in line for line in job.log)


@pytest.mark.slow
def test_real_capture_of_the_skill_template(make_project, job):
    """The real renderer (Chrome + capture.py) on the skill's own template scene: two short wordless shots."""
    p = make_project(style="papercraft", fmt="reel", narrs=("", ""))
    d = pipeline.scaffold_paper(p["id"])
    tpl = (core.SKILL / "assets" / "templates" / "popup-3d" / "scene.js").read_text(encoding="utf-8")
    (d / "scene.js").write_text(tpl, encoding="utf-8")
    core.update_project(p["id"], lambda pp: pp.update(paper=dict(session="x", timing=pipeline.timing(pp), pending=[])))
    pipeline.job_paper_render(job, p["id"])
    got = core.load_project(p["id"])
    for s, t in zip(got["scenes"], pipeline.timing(got)):
        m = probe(core.pdir(p["id"]) / s["clip"])
        assert (m["w"], m["h"]) == (1080, 1920) and m["dur"] == pytest.approx(t["dur"], abs=0.1)
