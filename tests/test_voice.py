"""The voice job around VieNeu-TTS. The model itself (minutes to load) runs only with --runslow."""
import json
from pathlib import Path
import pytest
from server import core, pipeline
from helpers import wav, wait_job


@pytest.fixture
def fake_tts(monkeypatch):
    calls = []

    def run_tts(job, voice, items):
        calls.append(dict(voice=voice, texts=[it["text"] for it in items]))
        for it in items:
            wav(it["out"], 1.2)
            Path(it["out"] + ".json").write_text(json.dumps(dict(cues=[dict(text=it["text"], start=0.0, end=1.2)], dur=1.2)), encoding="utf-8")
    monkeypatch.setattr(pipeline, "run_tts", run_tts)
    return calls


def test_voice_job_records_each_narrated_scene(make_project, job, fake_tts):
    p = make_project(narrs=("Một câu.", "", "Ba câu."), voice="Ngọc Linh")
    pipeline.job_voice(job, p["id"])
    got = core.load_project(p["id"])["scenes"]
    d = core.pdir(p["id"])
    assert fake_tts == [dict(voice="Ngọc Linh", texts=["Một câu.", "Ba câu."])], "a wordless scene is not sent to the voice"
    for s in (got[0], got[2]):
        a = s["audio"]
        assert (d / a["file"]).exists() and a["dur"] == pytest.approx(1.2, abs=0.05) and a["text"] == s["narration"] and a["voice"] == "Ngọc Linh"
        assert a["cues"] == [dict(text=s["narration"], start=0.0, end=1.2)]
    assert not got[1].get("audio") and not list((d / "audio").glob("*.json")), "the timing sidecars are folded into the project"


def test_revoicing_one_scene_replaces_only_its_file(make_project, job, fake_tts, monkeypatch):
    p = make_project(narrs=("Một.", "Hai."))
    clock = [1000]
    monkeypatch.setattr(pipeline.time, "time", lambda: clock[0])
    pipeline.job_voice(job, p["id"])
    clock[0] = 2000
    pipeline.job_voice(job, p["id"], only=["s02"])
    files = sorted(f.name for f in (core.pdir(p["id"]) / "audio").glob("*.wav"))
    assert files == ["s01_1000.wav", "s02_2000.wav"] and fake_tts[1]["texts"] == ["Hai."]


def test_words_edited_while_the_voice_was_reading_are_not_mislabelled(make_project, job, monkeypatch):
    p = make_project(narrs=("Lời ban đầu.",))

    def run_tts(job, voice, items):
        wav(items[0]["out"], 1.0)
        core.update_project(p["id"], lambda pp: pp["scenes"][0].update(narration="Lời đã sửa trong lúc đọc."))
    monkeypatch.setattr(pipeline, "run_tts", run_tts)
    pipeline.job_voice(job, p["id"])
    assert not core.load_project(p["id"])["scenes"][0].get("audio"), "the recording of the old words is not attached to the new ones"


def test_nothing_to_read(make_project, job, fake_tts):
    with pytest.raises(RuntimeError, match="Chưa có lời kể"):
        pipeline.job_voice(job, make_project(narrs=("", ""))["id"])


def test_voice_worker_failure_is_reported(make_project, job, monkeypatch):
    monkeypatch.setattr(pipeline, "PY", "python")
    monkeypatch.setattr(pipeline, "ROOT", core.DATA)          # no tts_worker.py there: the child fails at once
    with pytest.raises(RuntimeError, match="VieNeu-TTS lỗi"):
        pipeline.job_voice(job, make_project()["id"])
    assert not list(core.DATA.glob("_tts_*.json")), "the job spec is removed even on failure"


def test_voice_list_and_previews(client):
    vs = client.get("/api/voices").json()["voices"]
    assert len(vs) >= 5 and all(v["id"] and v["preview"] is None for v in vs)
    prev = core.DATA / "voice_previews"
    prev.mkdir(exist_ok=True)
    wav(prev / "Mai_Anh.wav", 0.3)
    vs = {v["id"]: v for v in client.get("/api/voices").json()["voices"]}
    assert vs["Mai Anh"]["preview"] == "/data-audio/Mai_Anh.wav" and client.get("/data-audio/Mai_Anh.wav").status_code == 200
    assert client.get("/data-audio/khong-co.wav").status_code == 404


@pytest.mark.slow
def test_real_vieneu_reads_sentence_by_sentence(make_project, job):
    p = make_project(narrs=("Chú thỏ giấy bước ra khỏi hang. Trời đã sáng rồi! “Đi thôi nào.”",))
    pipeline.job_voice(job, p["id"])
    a = core.load_project(p["id"])["scenes"][0]["audio"]
    cues = a["cues"]
    assert [c["text"] for c in cues] == ["Chú thỏ giấy bước ra khỏi hang.", "Trời đã sáng rồi!", "“Đi thôi nào.”"]
    assert cues[0]["start"] == 0 and all(x["end"] > x["start"] for x in cues) and all(x["end"] < y["start"] for x, y in zip(cues, cues[1:]))
    assert cues[-1]["end"] == pytest.approx(a["dur"], abs=0.05) and 2.0 < a["dur"] < 12.0
