import sys, time
import pytest
from server import core
from helpers import wait_job


@pytest.mark.parametrize("bad", ["", None, "p_XYZ", "../x", "p_1234567", "p_123456789", "p_1234567/", "p_abcd..ef", "x_12345678"])
def test_project_ids_are_validated(bad):
    with pytest.raises(KeyError):
        core.pdir(bad)


def test_project_round_trip(make_project):
    p = make_project()
    got = core.load_project(p["id"])
    assert got["scenes"][0]["id"] == "s01" and got["duration"] == 60 and got["tone"] == "sausac"
    core.update_project(p["id"], lambda pp: pp.update(title="Tên mới"))
    assert core.load_project(p["id"])["title"] == "Tên mới"
    assert not list(core.pdir(p["id"]).glob("*.tmp")), "an atomic write leaves no temp file"


def test_new_project_falls_back_to_valid_values():
    p = core.new_project("", "kỳ lạ", "8k", "")
    assert p["style"] == "papercraft" and p["format"] == "reel" and p["title"]


def test_listing_skips_folders_that_are_not_projects(make_project):
    p = make_project()
    (core.PROJECTS / "rác").mkdir(exist_ok=True)
    (core.PROJECTS / "rác" / "project.json").write_text('{"id": "../../x"}', encoding="utf-8")
    (core.PROJECTS / "trống").mkdir(exist_ok=True)
    ids = [x["id"] for x in core.list_projects()]
    assert p["id"] in ids and "../../x" not in ids
    row = next(x for x in core.list_projects() if x["id"] == p["id"])
    assert row["scenes"] == 2 and row["final"] is False and row["dur"] is None


def test_unknown_project():
    with pytest.raises(KeyError):
        core.load_project("p_0000dead")


def test_settings_keep_secrets_out_of_the_api():
    core.save_settings({"api_key": " sk-test-123 ", "comfy_url": "http://gpu:8188", "khong_ton_tai": "x", "director": 5})
    s = core.get_settings()
    assert s["api_key"] == "sk-test-123" and s["comfy_url"] == "http://gpu:8188"
    assert "khong_ton_tai" not in s and s["director"] == "claude", "unknown keys and non-strings are ignored"
    pub = core.public_settings()
    assert pub["api_key"] == "" and pub["api_key_set"] is True and pub["youtube_key_set"] is False


def test_nested_claude_gets_a_clean_environment(monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")
    env = core.proc_env({"X": "1"})
    assert "CLAUDECODE" not in env and "CLAUDE_CODE_ENTRYPOINT" not in env and env["X"] == "1" and env["PYTHONUTF8"] == "1"


def test_job_runs_and_reports(make_project):
    p = make_project()

    def body(j):
        j.say("bước một", 0.4)
        code, out = j.run([sys.executable, "-c", "print('xin chào')"])
        assert code == 0 and "xin chào" in out
    j = wait_job(core.submit(p["id"], "thu", "Thử", body).id)
    assert j.status == "done" and j.progress == 1.0 and any("xin chào" in line for line in j.log)
    assert list((core.pdir(p["id"]) / "logs").glob("thu-*.log")), "the log is kept with the project"


def test_job_error_is_shown_not_swallowed(make_project):
    p = make_project()

    def body(j):
        raise RuntimeError("hỏng rồi")
    j = wait_job(core.submit(p["id"], "loi", "Lỗi", body).id)
    assert j.status == "error" and j.error == "hỏng rồi"


def test_one_job_of_a_kind_per_project_and_cancel_kills_the_child(make_project):
    p = make_project()
    t0 = time.time()
    j = core.submit(p["id"], "cho", "Chờ", lambda jb: jb.run([sys.executable, "-c", "import time; print('bắt đầu', flush=True); time.sleep(60)"]))
    while not j.proc and time.time() - t0 < 10:
        time.sleep(0.05)
    with pytest.raises(RuntimeError):
        core.submit(p["id"], "cho", "Chờ", lambda jb: None)
    other = core.submit(p["id"], "khac", "Khác", lambda jb: None)      # another kind may run alongside
    assert wait_job(other.id).status == "done"
    core.cancel(j.id)
    j = wait_job(j.id, timeout=20)
    assert j.status == "cancelled" and time.time() - t0 < 30
    assert wait_job(core.submit(p["id"], "cho", "Chờ", lambda jb: None).id).status == "done", "a finished job frees its slot"


def test_job_timeout(job):
    with pytest.raises(RuntimeError, match="Quá thời gian"):
        job.run([sys.executable, "-c", "import time\nfor i in range(100):\n print(i, flush=True); time.sleep(0.2)"], timeout=1)


def test_duration_of_a_missing_file_is_zero():
    assert core.ffprobe_duration(core.DATA / "khong-co.mp4") == 0.0


def test_thumbnail_only_points_at_files_that_exist(make_project):
    p = make_project()
    core.update_project(p["id"], lambda pp: pp["scenes"][0].update(image="images/da-xoa.png"))
    assert core.project_thumb(core.load_project(p["id"])) is None
    f = core.pdir(p["id"]) / "images" / "co.png"
    f.parent.mkdir()
    f.write_bytes(b"x")
    core.update_project(p["id"], lambda pp: pp["scenes"][1].update(image="images/co.png"))
    assert core.project_thumb(core.load_project(p["id"])) == f"/p/{p['id']}/images/co.png"
    (core.pdir(p["id"]) / "out").mkdir()
    (core.pdir(p["id"]) / "out" / "poster.jpg").write_bytes(b"x")
    assert "/out/poster.jpg?v=" in core.project_thumb(core.load_project(p["id"]))
