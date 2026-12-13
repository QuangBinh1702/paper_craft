"""The edit: real ffmpeg on small synthetic clips, for every frame format and every mix of inputs."""
import subprocess
import pytest
from server import core, pipeline
from server.pipeline import LEAD, TAIL, END_HOLD, FADE
from helpers import add_voice, add_clips, probe, loudness, gray, differ, wav

SIZE = {"reel": (1080, 1920), "1080p": (1920, 1080), "square": (1080, 1080)}


def final(p):
    p = core.load_project(p["id"])
    return p["final"], core.pdir(p["id"])


@pytest.mark.parametrize("fmt,clip_size", [("reel", "270x480"), ("1080p", "480x270"), ("square", "480x270")])
def test_film_in_every_format_with_both_versions(make_project, job, fmt, clip_size):
    p = make_project(fmt=fmt)
    add_voice(p, {"s01": 1.8, "s02": 1.4})
    add_clips(p, 3.0, clip_size)                      # the square film is cut from a wide clip: it must be cropped, not squashed
    pipeline.job_assemble(job, p["id"], True, "medium")
    f, d = final(p)
    want = (1.8 + LEAD + TAIL) + (1.4 + LEAD + TAIL) + END_HOLD
    assert f["subtitles"] is True and f["file"] == f["sub"] and f["clean"] != f["sub"] and f["dur"] == pytest.approx(want, abs=0.05)
    for key in ("clean", "sub"):
        m = probe(d / f[key])
        assert (m["w"], m["h"]) == SIZE[fmt] and m["vcodec"] == "h264" and m["acodec"] == "aac" and m["fps"] == 30
        assert m["dur"] == pytest.approx(want, abs=0.12), "picture and sound end together"
    assert (d / "out" / "poster.jpg").exists() and (d / f["srt"]).read_text(encoding="utf-8").startswith("1\n00:00:00,300 -->")
    assert (d / f["vtt"]).read_text(encoding="utf-8").startswith("WEBVTT")
    W, H = SIZE[fmt]
    band = f"{W}:{int(H * 0.3)}:0:{int(H * 0.68)}"    # where the subtitles sit
    top = f"{W}:{int(H * 0.3)}:0:0"
    t = LEAD + 0.5
    low = differ(gray(d / f["clean"], t, band), gray(d / f["sub"], t, band))
    high = differ(gray(d / f["clean"], t, top), gray(d / f["sub"], t, top))
    assert low > 0.4 and low > 4 * high, f"the subtitled version shows text in the lower part only ({low:.2f} vs {high:.2f})"
    left = sorted(x.name for x in (d / "out").iterdir())
    assert not [n for n in left if n.startswith(("seg_", "stem_", "video", "mix", "concat", "_fonts"))], left


def test_loudness_and_no_subtitle_export(make_project, job):
    p = make_project()
    add_voice(p, {"s01": 4.0, "s02": 4.0})
    add_clips(p, 5.0)
    pipeline.job_assemble(job, p["id"], False)
    f, d = final(p)
    assert f["subtitles"] is False and f["sub"] is None and f["file"] == f["clean"] and f["srt"], "the caption file is still written"
    assert len(list((d / "out").glob("final_*.mp4"))) == 1
    assert -17.0 <= loudness(d / f["clean"]) <= -11.5, "close to the -14 LUFS the platforms normalise to"


def test_re_export_replaces_the_old_files(make_project, job, monkeypatch):
    p = make_project()
    add_voice(p)
    add_clips(p)
    clock = [1000]
    monkeypatch.setattr(pipeline.time, "time", lambda: clock[0])
    pipeline.job_assemble(job, p["id"], True)
    clock[0] = 2000
    pipeline.job_assemble(job, p["id"], True, "large")
    f, d = final(p)
    assert sorted(x.name for x in (d / "out").glob("final_*.mp4")) == ["final_2000.mp4", "final_2000_sub.mp4"]
    assert f["at"] == 2000 and f["sub_size"] == "large"


def test_mixed_sound_sources_and_music(make_project, job, tmp_path):
    """Some clips carry paper sounds, some are silent, and there is music: all of it must mix without error."""
    p = make_project(narrs=("Cảnh một có tiếng giấy.", "Cảnh hai im lặng.", "Cảnh ba lại có tiếng."))
    add_voice(p)
    add_clips(p, 3.0, audio={"s01", "s03"})
    wav(core.pdir(p["id"]) / "audio" / "music.wav", 1.0, 220)            # shorter than the film: it must loop
    core.update_project(p["id"], lambda pp: pp.update(music="audio/music.wav"))
    pipeline.job_assemble(job, p["id"], True)
    f, d = final(p)
    m = probe(d / f["clean"])
    assert m["acodec"] == "aac" and m["dur"] == pytest.approx(f["dur"], abs=0.12)
    assert -17.5 <= loudness(d / f["clean"]) <= -11.0


def test_short_ai_clip_is_slowed_then_held(make_project, job):
    """Wan2.2 gives about 5 seconds; a 9 second narration still gets a full-length picture."""
    p = make_project(narrs=("Một lời kể dài hơn hẳn đoạn phim.",))
    add_voice(p, {"s01": 6.0})
    add_clips(p, 2.0)
    pipeline.job_assemble(job, p["id"], False)
    f, d = final(p)
    m = probe(d / f["clean"])
    assert m["dur"] == pytest.approx(6.0 + LEAD + TAIL + END_HOLD, abs=0.12) and m["frames"] == round((6.0 + LEAD + TAIL + END_HOLD) * 30)
    late = gray(d / f["clean"], 6.5, "1080:600:0:400")
    assert differ(late, gray(d / f["clean"], 6.8, "1080:600:0:400")) < 0.5, "the tail is a held frame, not black and not looping"
    assert sum(late) / len(late) > 20, "not black"


def test_long_clip_is_cut_to_the_narration(make_project, job):
    p = make_project(narrs=("Ngắn thôi.",))
    add_voice(p, {"s01": 1.0})
    add_clips(p, 8.0)
    pipeline.job_assemble(job, p["id"], False)
    f, d = final(p)
    assert probe(d / f["clean"])["dur"] == pytest.approx(1.0 + LEAD + TAIL + END_HOLD, abs=0.12)


def test_wordless_scenes(make_project, job):
    p = make_project(narrs=("Mở đầu có lời.", "", "Kết có lời."))
    add_voice(p)
    add_clips(p, 4.0)
    pipeline.job_assemble(job, p["id"], True)
    f, d = final(p)
    want = 2 * (1.6 + LEAD + TAIL) + (pipeline.SILENT + LEAD + TAIL) + END_HOLD
    assert f["dur"] == pytest.approx(want, abs=0.05) and probe(d / f["sub"])["dur"] == pytest.approx(want, abs=0.12)
    srt = (d / f["srt"]).read_text(encoding="utf-8")
    assert "Mở đầu có lời." in srt and "Kết có lời." in srt and srt.count("-->") == 2


def test_film_without_any_words_still_has_a_sound_track(make_project, job):
    p = make_project(narrs=("", ""))
    add_clips(p, 4.0)
    pipeline.job_assemble(job, p["id"], True)
    f, d = final(p)
    m = probe(d / f["clean"])
    assert m["acodec"] == "aac" and f["subtitles"] is False and f["srt"] is None and f["sub"] is None


def test_long_film_of_many_scenes(make_project, job):
    """22 scenes: the longest plan. Mixing must not hit a limit on inputs, and the cuts must not drift."""
    p = make_project(narrs=tuple(f"Lời kể của cảnh số {i}." for i in range(1, 23)))
    add_voice(p, {f"s{i:02d}": 0.6 + (i % 3) * 0.137 for i in range(1, 23)})
    add_clips(p, 1.0, "108x192", audio={f"s{i:02d}" for i in range(1, 23, 2)})
    pipeline.job_assemble(job, p["id"], True)
    f, d = final(p)
    tm = pipeline.timing(core.load_project(p["id"]))
    m = probe(d / f["sub"])
    assert f["dur"] == pytest.approx(tm[-1]["to"], abs=0.01) and m["dur"] == pytest.approx(tm[-1]["to"], abs=0.12)
    assert m["frames"] == round(tm[-1]["to"] * 30), "frame-exact over 22 cuts"
    assert (d / f["srt"]).read_text(encoding="utf-8").count("-->") >= 22


@pytest.mark.parametrize("break_it,msg", [
    (lambda pp: pp["scenes"][0].update(audio=None), "Chưa lồng tiếng cho cảnh: s01"),
    (lambda pp: pp["scenes"][1].update(clip=None), "Chưa có hình cho cảnh: s02"),
    (lambda pp: pp["scenes"][1].update(clip="clips/da-xoa.mp4"), "Chưa có hình cho cảnh: s02"),
    (lambda pp: pp.update(scenes=[]), "Chưa có cảnh nào"),
])
def test_missing_pieces_are_named(make_project, job, break_it, msg):
    p = make_project()
    add_voice(p)
    add_clips(p)
    core.update_project(p["id"], break_it)
    with pytest.raises(RuntimeError, match=msg):
        pipeline.job_assemble(job, p["id"], True)
    assert core.load_project(p["id"])["final"] is None


def test_broken_clip_gives_a_readable_error(make_project, job):
    p = make_project()
    add_voice(p)
    add_clips(p)
    (core.pdir(p["id"]) / "clips" / "s01.mp4").write_bytes(b"day khong phai video")
    with pytest.raises(RuntimeError, match="ffmpeg lỗi khi khớp hình"):
        pipeline.job_assemble(job, p["id"], True)


def test_cancel_stops_the_edit(make_project, job):
    p = make_project()
    add_voice(p)
    add_clips(p)
    job.cancelled = True
    with pytest.raises(core.Cancelled):
        pipeline.job_assemble(job, p["id"], True)


# ---- Ken Burns: the no-GPU way to move a still
@pytest.mark.parametrize("fmt", ["reel", "1080p", "square"])
def test_kenburns_clips_last_as_long_as_their_narration(make_project, job, fmt):
    from helpers import image
    p = make_project(fmt=fmt, narrs=("Một.", "Hai.", "Ba."))
    add_voice(p, {"s01": 1.0, "s02": 1.2, "s03": 0.9})
    d = core.pdir(p["id"])

    def imgs(pp):
        for s in pp["scenes"][:2]:
            image(d / "images" / f"{s['id']}.png", "320x200")     # any aspect ratio: it is cropped to the frame
            s["image"] = f"images/{s['id']}.png"
    core.update_project(p["id"], imgs)
    pipeline.job_kenburns(job, p["id"])
    got = core.load_project(p["id"])
    tm = pipeline.timing(got)
    for s, t in list(zip(got["scenes"], tm))[:2]:
        m = probe(d / s["clip"])
        assert (m["w"], m["h"]) == SIZE[fmt] and m["frames"] == round(t["dur"] * 30)
    assert got["scenes"][2].get("clip") is None, "a scene without a picture is left for the user to fill"
    a, b = gray(d / got["scenes"][0]["clip"], 0.0, "400:400:300:300"), gray(d / got["scenes"][0]["clip"], 1.5, "400:400:300:300")
    assert differ(a, b) > 0.5, "the camera really moves"


def test_kenburns_needs_pictures(make_project, job):
    with pytest.raises(RuntimeError, match="Chưa có ảnh"):
        pipeline.job_kenburns(job, make_project()["id"])


def test_the_ending_holds_then_fades_out(make_project, job):
    """A film must not stop on its last word: the closing picture rests, then picture and sound fade together."""
    p = make_project(narrs=("Cảnh mở đầu.", "Câu cuối cùng của phim."))
    add_voice(p, {"s01": 1.5, "s02": 2.0})
    add_clips(p, 6.0, audio={"s02"})                  # the last clip carries sound right to its end
    pipeline.job_assemble(job, p["id"], True)
    f, d = final(p)
    tm = pipeline.timing(core.load_project(p["id"]))
    total = tm[-1]["to"]
    assert tm[0]["hold"] == 0 and tm[-1]["hold"] == END_HOLD and tm[-1]["dur"] == pytest.approx(2.0 + LEAD + TAIL + END_HOLD, abs=1 / 30)
    assert f["dur"] == pytest.approx(total, abs=0.01)
    box = "1080:900:0:300"
    mean = lambda b: sum(b) / len(b)
    for key in ("clean", "sub"):
        rest = gray(d / f[key], total - FADE - 0.3, box)        # after the last word, before the fade: the picture is still there
        assert mean(rest) > 40, key
        assert mean(gray(d / f[key], total - 0.04, box)) < mean(rest) * 0.25, f"{key}: the last frame has faded"
    srt = (d / f["srt"]).read_text(encoding="utf-8")
    last_end = srt.strip().split("-->")[-1].split()[0]
    h, m, s_ = last_end.replace(",", ".").split(":")
    assert int(m) * 60 + float(s_) <= total - END_HOLD + 0.05, "no caption hangs over the closing hold"

    def level(a, b):
        r = subprocess.run(["ffmpeg", "-hide_banner", "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", str(d / f["clean"]), "-af", "volumedetect",
                            "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        return float(r.stderr.split("mean_volume:")[1].split("dB")[0])
    assert level(total - 0.15, total) < level(total - FADE - 0.5, total - FADE - 0.1) - 10, "the sound fades with the picture"
