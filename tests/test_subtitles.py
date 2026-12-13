"""Timing and subtitles, without touching ffmpeg."""
import re
import pytest
from server import core, pipeline, tts_worker
from server.pipeline import LEAD, TAIL, FPS


def scene(i, narr, audio=None, cues=None):
    s = dict(id=f"s{i:02d}", narration=narr)
    if audio:
        s["audio"] = dict(file="x.wav", dur=audio, text=narr, cues=cues or [])
    return s


def test_scene_length_follows_the_recorded_voice():
    p = dict(scenes=[scene(1, "Một hai ba bốn.", audio=2.0), scene(2, "Năm sáu.", audio=1.234), scene(3, "")])
    tm = pipeline.timing(p)
    assert tm[0]["dur"] == pytest.approx(2.0 + LEAD + TAIL, abs=1 / FPS)
    assert tm[1]["from"] == tm[0]["to"] and tm[2]["from"] == tm[1]["to"]
    assert tm[2]["dur"] == pytest.approx(pipeline.SILENT + LEAD + TAIL + pipeline.END_HOLD, abs=1 / FPS), "a wordless scene is a short silent beat; the last scene also holds its closing picture"
    assert [t["hold"] for t in tm] == [0, 0, pipeline.END_HOLD]
    assert all(round(t["dur"] * FPS) == pytest.approx(t["dur"] * FPS, abs=1e-6) for t in tm), "whole frames only: no drift in a long film"


def test_length_is_estimated_before_the_voice_exists():
    tm = pipeline.timing(dict(scenes=[scene(1, " ".join(["từ"] * 39)), scene(2, "ngắn")]))
    assert tm[0]["audio"] == pytest.approx(10.0, abs=0.6) and tm[1]["audio"] == 2.0


def test_long_film_timeline_has_no_gaps():
    p = dict(scenes=[scene(i, "lời", audio=3.337 + i * 0.011) for i in range(1, 23)])
    tm = pipeline.timing(p)
    assert all(a["to"] == b["from"] for a, b in zip(tm, tm[1:]))
    assert tm[-1]["to"] == pytest.approx(sum(t["dur"] for t in tm), abs=0.01)


@pytest.mark.parametrize("text", [
    "Chỉ còn một que diêm. Thỏ con Mơ nên giữ cho mình, hay thắp giúp ai?",
    "“Cái máy bảo: bố tôi không có vân tay.” Tôi thì thuộc những ngón tay ấy từ trước khi biết nói.",
    "Một câu rất dài không có dấu phẩy nào cả kéo mãi kéo mãi qua mười mấy từ liền nhau như thế này đây",
    "Ừ.",
    "Ba... hai... một! Chạy!",
])
def test_caption_lines_are_short_and_lose_nothing(text):
    lines = pipeline.caption_chunks(text)
    assert " ".join(lines).split() == text.split(), "every word appears once, in order"
    assert all(1 <= len(line.split()) <= 6 for line in lines)


def test_caption_lines_break_at_sentence_ends():
    lines = pipeline.caption_chunks("Trời tối. Gió nổi lên, lá rơi.")
    assert lines[0] == "Trời tối." and "Gió nổi lên," in lines[1]
    assert pipeline.caption_chunks("") == [] and pipeline.caption_chunks("   ") == []


def test_subtitles_sit_on_their_sentences():
    narr = "Chú thỏ giấy bước ra khỏi hang. Trời đã sáng."
    cues = [dict(text="Chú thỏ giấy bước ra khỏi hang.", start=0.0, end=2.0), dict(text="Trời đã sáng.", start=2.2, end=3.0)]
    p = dict(scenes=[scene(1, narr, audio=3.0, cues=cues), scene(2, ""), scene(3, "Hết rồi.", audio=1.0)])
    tm = pipeline.timing(p)
    ev = pipeline.subtitle_events(p, tm)
    assert [e[2] for e in ev] == ["Chú thỏ giấy bước", "ra khỏi hang.", "Trời đã sáng.", "Hết rồi."]
    assert ev[0][0] == pytest.approx(LEAD) and ev[1][1] <= LEAD + 2.2 + 1e-6, "the first sentence is gone before the second starts"
    assert ev[2][0] == pytest.approx(LEAD + 2.2), "the second sentence appears exactly when it is spoken"
    assert ev[3][0] == pytest.approx(tm[2]["from"] + LEAD), "a later scene's line starts in that scene"
    assert all(a[1] <= b[0] + 1e-6 for a, b in zip(ev, ev[1:])), "never two lines at once"
    assert all(e[1] - e[0] > 0.04 for e in ev)


def test_subtitles_without_cues_spread_over_the_recording():
    p = dict(scenes=[scene(1, "Một hai ba bốn năm sáu bảy tám chín mười.", audio=4.0)])
    ev = pipeline.subtitle_events(p, pipeline.timing(p))
    assert ev[0][0] == pytest.approx(LEAD) and ev[-1][1] == pytest.approx(LEAD + 4.0, abs=0.01)


def test_stale_cues_are_ignored_after_the_words_change():
    s = scene(1, "Lời cũ.", audio=2.0, cues=[dict(text="Lời cũ.", start=0, end=2)])
    s["narration"] = "Lời mới hoàn toàn khác."
    ev = pipeline.subtitle_events(dict(scenes=[s]), pipeline.timing(dict(scenes=[s])))
    assert "".join(e[2] for e in ev).startswith("Lời mới")


def test_subtitle_files(tmp_path):
    ev = [(0.3, 1.25, "Xin chào {bạn}"), (3661.5, 3662.0, "Hết.")]
    pipeline.build_srt(ev, tmp_path / "a.srt")
    pipeline.build_vtt(ev, tmp_path / "a.vtt")
    srt = (tmp_path / "a.srt").read_text(encoding="utf-8")
    vtt = (tmp_path / "a.vtt").read_text(encoding="utf-8")
    assert srt.startswith("1\n00:00:00,300 --> 00:00:01,250\nXin chào {bạn}\n\n2\n01:01:01,500 --> 01:01:02,000\nHết.")
    assert vtt.startswith("WEBVTT\n\n00:00:00.300 --> 00:00:01.250\n")
    for fmt, (w, h) in dict(reel=(1080, 1920), **{"1080p": (1920, 1080)}, square=(1080, 1080)).items():
        pipeline.build_ass(dict(format=fmt), ev, tmp_path / "a.ass", "large")
        ass = (tmp_path / "a.ass").read_text(encoding="utf-8")
        assert f"PlayResX: {w}" in ass and f"PlayResY: {h}" in ass and "Be Vietnam Pro ExtraBold" in ass
        assert "Xin chào (bạn)" in ass, "braces would be read as ASS commands"
        assert ass.count("Dialogue:") == 2 and "1:01:01.50,1:01:02.00" in ass


def test_subtitle_size_setting(tmp_path):
    sizes = {}
    for name in pipeline.SUB_SIZES:
        pipeline.build_ass(dict(format="reel"), [(0, 1, "a")], tmp_path / "s.ass", name)
        sizes[name] = int(re.search(r"ExtraBold,(\d+),", (tmp_path / "s.ass").read_text(encoding="utf-8"))[1])
    assert sizes["small"] < sizes["medium"] < sizes["large"] and 60 <= sizes["medium"] <= 110


@pytest.mark.parametrize("text,want", [
    ("Một câu. Hai câu! Ba câu? Bốn năm…", ["Một câu.", "Hai câu!", "Ba câu?", "Bốn năm…"]),
    ("“Bố tự lo được.” Rồi bố quay đi.", ["“Bố tự lo được.”", "Rồi bố quay đi."]),
    ("Không có dấu chấm", ["Không có dấu chấm"]),
    ("Dòng một\nDòng hai", ["Dòng một", "Dòng hai"]),
    ("Vừa khít. Ừ.", ["Vừa khít. Ừ."]),
    ("", []),
])
def test_voice_reads_sentence_by_sentence(text, want):
    assert tts_worker.sentences(text) == want


def test_voice_trims_silence_but_keeps_the_sound():
    import numpy as np
    sr = 1000
    a = np.concatenate([np.zeros(500), np.ones(1000) * 0.5, np.zeros(700)]).astype("float32")
    out = tts_worker.trim(a, np, sr)
    assert 1000 <= out.size <= 1000 + 2 * int(0.03 * sr) + 2
    assert tts_worker.trim(np.zeros(100, dtype="float32"), np, sr).size == 100, "pure silence is left alone, not emptied"
    assert tts_worker.trim(np.zeros(0, dtype="float32"), np, sr).size == 0


# ---- ComfyUI workflow templates
def test_workflow_templates_fill_in():
    wf = pipeline.load_workflow("flux_paper_t2i.json", {"%PROMPT%": "paper cutout style, a fox", "%SEED%": 77, "%WIDTH%": 832, "%HEIGHT%": 1472,
                                                        "%NAME%": "p_x_s01"})
    flat = str(wf)
    assert "%" not in flat and "_readme" not in wf
    assert wf["5"]["inputs"]["text"] == "paper cutout style, a fox" and wf["9"]["inputs"]["seed"] == 77
    assert wf["8"]["inputs"]["width"] == 832 and isinstance(wf["8"]["inputs"]["height"], int), "numbers stay numbers"
    assert wf["11"]["inputs"]["filename_prefix"] == "xuonggiay/p_x_s01"
    v = pipeline.load_workflow("wan22_i2v.json", {"%IMAGE%": "up.png", "%PROMPT%": "pan", "%SEED%": 1, "%WIDTH%": 720, "%HEIGHT%": 1280, "%NAME%": "n"})
    assert "%" not in str(v) and v["5"]["inputs"]["image"] == "up.png" and v["11"]["inputs"]["noise_seed"] == 1


def test_missing_workflow_is_reported():
    with pytest.raises(RuntimeError, match="workflow"):
        pipeline.load_workflow("khong-co.json", {})


@pytest.mark.parametrize("fmt,img,vid", [("reel", (832, 1472), (720, 1280)), ("1080p", (1472, 832), (1280, 720)), ("square", (1152, 1152), (960, 960))])
def test_generation_sizes_match_the_frame(fmt, img, vid):
    assert pipeline.comfy_size(dict(format=fmt)) == img and pipeline.comfy_size(dict(format=fmt), video=True) == vid
    assert all(x % 16 == 0 for x in img + vid), "diffusion models want multiples of 16"
