import json
import pytest
from server import core, director, pipeline
from helpers import MockServer


@pytest.mark.parametrize("dur,n", [(15, 3), (30, 3), (60, 7), (90, 10), (120, 13), (180, 20), (240, 22)])
def test_plan_grows_with_the_film(dur, n):
    d, scenes, words = director.plan(dur)
    assert (d, scenes) == (dur, n)
    spoken = words / director.WORDS_PER_SEC + 0.85 * scenes
    assert abs(spoken - dur) < 1.5, "the words asked for, read aloud with the pauses, fill the requested length"


def test_plan_clamps_odd_input():
    assert director.plan(5)[0] == 15 and director.plan(9999)[0] == 240 and director.plan(None)[0] == 60


@pytest.mark.parametrize("n", range(1, 31))
def test_passes_cover_every_shot_once_in_order(n):
    ids = [f"s{i:02d}" for i in range(1, n + 1)]
    groups = director.passes(ids)
    assert [x for g in groups for x in g] == ids
    assert all(1 <= len(g) <= 6 for g in groups)
    if n > 6:
        assert max(map(len, groups)) <= 4 and max(map(len, groups)) - min(map(len, groups)) <= 1, "balanced: no stray one-shot pass"
    else:
        assert len(groups) == 1


@pytest.mark.parametrize("text,want", [
    ('{"a": 1}', {"a": 1}),
    ('Đây là kết quả:\n```json\n{"a": [1, 2]}\n```\nHết.', {"a": [1, 2]}),
    ('Vâng. [{"t": "x"}] và vài lời thêm {không phải json}', [{"t": "x"}]),
    ('```\n[1, 2]\n```', [1, 2]),
])
def test_extract_json(text, want):
    assert director.extract_json(text) == want


def test_extract_json_without_json():
    with pytest.raises(ValueError):
        director.extract_json("Xin lỗi, tôi không làm được.")


def test_normalise_script_cleans_what_the_model_returns():
    raw = dict(title=" Phim ", logline="x", theme="t", world="w", palette=["#12abEF", "đỏ", "#123", 7], caption="c",
               characters=[dict(name="A", look="xám"), "rác"] + [dict(name=str(i), look="") for i in range(9)],
               scenes=[dict(beat=" Mở đầu ", visual="v", narration=" lời ", motion="m", image_prompt="ip"), "rác"] +
                      [dict(visual=str(i), narration="n") for i in range(60)])
    script, scenes = director.normalise_script(raw, giaybo=True)
    assert script["title"] == "Phim" and script["palette"] == ["#12abEF"] and len(script["characters"]) == 4
    assert len(scenes) == director.MAX_SCENES and scenes[0] == dict(id="s01", beat="Mở đầu", visual="v", narration="lời", motion="m",
                                                                   image_prompt="ip", motion_prompt="")
    assert [s["id"] for s in scenes[:3]] == ["s01", "s02", "s03"]
    assert "image_prompt" not in director.normalise_script(raw)[1][0]


@pytest.mark.parametrize("bad", [None, [], {}, {"scenes": []}, {"scenes": ["x"]}])
def test_normalise_script_rejects_an_empty_script(bad):
    with pytest.raises(ValueError):
        director.normalise_script(bad)


def canned(n_scenes, words_each, giaybo=False):
    sc = dict(beat="Nhịp", visual="thấy", narration=" ".join(["từ"] * words_each), motion="lia")
    if giaybo:
        sc |= dict(image_prompt="paper cutout style, a rabbit", motion_prompt="pan")
    return dict(title="Phim", logline="l", world="w", palette=["#000000"], characters=[dict(name="Thỏ", look="trắng")],
                scenes=[dict(sc) for _ in range(n_scenes)], caption="c")


def test_short_film_is_written_in_one_call(monkeypatch, make_project):
    calls = []
    monkeypatch.setattr(director, "ask", lambda prompt, system=None, timeout=0: calls.append(prompt) or json.dumps(canned(3, 37)))
    p = make_project(duration=30, tone="hai")
    script, scenes = director.write_script(p, "kết mở")
    assert len(calls) == 1 and "kết mở" in calls[0] and director.TONES["hai"][1] in calls[0] and "3 cảnh" in calls[0]
    assert len(scenes) == 3 and script["title"] == "Phim"


def test_long_film_gets_an_outline_first(monkeypatch, make_project):
    calls = []
    outline = dict(title="Phim", logline="l", theme="Chậm mà chắc", question="q", protagonist={}, setup_payoff="x",
                   beats=[dict(beat="Mở đầu", what="a", turn="b")])

    def ask(prompt, system=None, timeout=0):
        calls.append(prompt)
        return json.dumps(outline if len(calls) == 1 else canned(13, 34, giaybo=True))
    monkeypatch.setattr(director, "ask", ask)
    p = make_project(duration=120, style="giaybo")
    script, scenes = director.write_script(p)
    assert len(calls) == 2 and "CỐT TRUYỆN" in calls[0] and "13 cảnh" in calls[0]
    assert "Dàn ý đã duyệt" in calls[1] and "Chậm mà chắc" in calls[1] and "image_prompt" in calls[1]
    assert script["theme"] == "Chậm mà chắc", "the outline's theme fills in when the script omits it"
    assert len(scenes) == 13 and scenes[0]["image_prompt"]


def test_a_script_far_too_short_is_resized_once(monkeypatch, make_project):
    calls = []

    def ask(prompt, system=None, timeout=0):
        calls.append(prompt)
        if len(calls) == 1:
            return json.dumps(canned(3, 5))
        return json.dumps([dict(id="s01", narration="một lời kể dài hơn nhiều"), dict(id="s03", narration="")])
    monkeypatch.setattr(director, "ask", ask)
    _, scenes = director.write_script(make_project(duration=30))
    assert len(calls) == 2 and "15 từ" in calls[1]
    assert scenes[0]["narration"] == "một lời kể dài hơn nhiều" and scenes[1]["narration"].startswith("từ"), "only what came back is replaced"
    assert scenes[2]["narration"].startswith("từ"), "an empty rewrite never wipes a scene"


def test_a_failed_resize_keeps_the_first_draft(monkeypatch, make_project):
    calls = []

    def ask(prompt, system=None, timeout=0):
        calls.append(1)
        if len(calls) > 1:
            raise RuntimeError("hết hạn mức")
        return json.dumps(canned(3, 5))
    monkeypatch.setattr(director, "ask", ask)
    _, scenes = director.write_script(make_project(duration=30))
    assert len(scenes) == 3 and len(calls) == 2


def test_ideas_manual_mode_never_calls_a_model(monkeypatch):
    core.save_settings({"director": "manual"})
    monkeypatch.setattr(director, "ask", lambda *a, **k: pytest.fail("no model in manual mode"))
    with_topic = director.ideas("lạm phát", "papercraft")
    assert with_topic["by"] == "manual" and len(with_topic["ideas"]) >= 3 and all("lạm phát" in i["title"] for i in with_topic["ideas"])
    assert len(director.ideas("", "giaybo")["ideas"]) == 5


def test_ideas_from_the_director_and_fallback(monkeypatch):
    monkeypatch.setattr(director, "ask", lambda *a, **k: '```json\n[{"title": "A", "hook": "h", "logline": "l", "why": "w"}, {"hook": "thiếu tên"}]\n```')
    got = director.ideas("thợ xây", "papercraft", duration=90, tone="camdong")
    assert got["by"] == "claude" and got["ideas"] == [dict(title="A", hook="h", logline="l", why="w")]

    def broken(*a, **k):
        raise RuntimeError("Claude Code chưa đăng nhập")
    monkeypatch.setattr(director, "ask", broken)
    got = director.ideas("thợ xây", "papercraft")
    assert got["by"] == "manual" and "chưa đăng nhập" in got["warning"] and got["ideas"]


def test_brief_and_pass_prompts_carry_the_cut_times(make_project):
    p = make_project(style="papercraft", narrs=[f"Lời kể của cảnh số {i}." for i in range(1, 11)])
    tm = pipeline.timing(p)
    groups = director.passes([t["id"] for t in tm])
    brief = director.build_brief(p, tm, groups)
    for t in tm:
        assert f"- {t['id']}: {t['from']:.2f}s -> {t['to']:.2f}s" in brief
    assert "built in 3 passes" in brief and "s01..s04" in brief and "1080x1920" in brief and "Chậm mà chắc" in brief
    assert "s05:time=" not in brief.split("## Check your work")[1], "the first pass only checks its own shots"
    single = director.build_brief(p, tm[:3] and pipeline.timing(dict(p, scenes=p["scenes"][:3])))
    assert "passes" not in single
    mid = director.pass_prompt(p, tm, groups[1], 2, 3)
    last = director.pass_prompt(p, tm, groups[2], 3, 3)
    assert "Pass 2 of 3" in mid and "s05..s07" in mid and "Keep holding" in mid and "s05:time=" in mid and "s01:time=" in mid
    assert "Pass 3 of 3" in last and "no wide hold is needed" in last and "closing picture" in last
    assert "s01a:time=" in brief and "s04z:time=" in brief, "every shot is looked at near its start and its end, not only mid-shot"
    assert f"s10z:time={tm[-1]['to'] - 0.1:.2f}" in last, "the very last frame of the film is checked"
    assert "Lessons from earlier films" in brief and "closing picture" in brief and "front of the lens" in brief
    assert "references/cinematography.md" in brief and "SHOTS.md" in brief and "key:fill" in brief, "every film is planned shot by shot like a film"
    assert "SHOTS.md" in mid and "SHOTS.md" in director.revision_prompt("x", tm, p)
    assert (director.SKILL / "references" / "cinematography.md").exists(), "the reference the brief points at is in the skill"
    assert all(x.startswith("- ") for x in director.lessons().splitlines()) and len(director.lessons().splitlines()) >= 8
    rev = director.revision_prompt("cho thỏ to hơn", tm, p)
    assert "cho thỏ to hơn" in rev and "s10" in rev and "front of the lens" in rev, "a revision is held to the same lessons"


# ---- the free-API director (Groq / Gemini / OpenRouter speak the same protocol), against a stand-in server
def api_server(models=("whisper-large", "llama-guard-4", "llama-3.3-70b-versatile", "tiny-8b"), fail=None):
    seen = []

    def handle(method, path, query, body, headers):
        seen.append(dict(method=method, path=path, body=body and json.loads(body), auth=headers.get("Authorization")))
        if fail:
            return fail, "application/json", b'{"error": {"message": "rate limit"}}'
        if path == "/v1/models":
            return 200, "application/json", json.dumps({"data": [{"id": m} for m in models]}).encode()
        if path == "/v1/chat/completions":
            return 200, "application/json", json.dumps({"choices": [{"message": {"content": '[{"title": "Ý tưởng API"}]'}}]}).encode()
        return 404, "text/plain", b"?"
    return MockServer(handle), seen


def test_api_director_picks_a_text_model_and_sends_the_key():
    srv, seen = api_server()
    with srv as url:
        core.save_settings({"director": "api", "api_base": url + "/v1/", "api_key": "khoa-thu"})
        assert director.list_models() == ["llama-3.3-70b-versatile", "llama-guard-4", "tiny-8b", "whisper-large"]
        assert director.pick_model(core.get_settings()) == "llama-3.3-70b-versatile", "never a speech or safety model"
        got = director.ideas("thợ xây", "papercraft")
    assert got == dict(ideas=[dict(title="Ý tưởng API", hook="", logline="", why="")], by="api")
    chat = [x for x in seen if x["path"].endswith("/chat/completions")][0]
    assert chat["auth"] == "Bearer khoa-thu" and chat["body"]["model"] == "llama-3.3-70b-versatile"
    assert [m["role"] for m in chat["body"]["messages"]] == ["system", "user"] and "thợ xây" in chat["body"]["messages"][1]["content"]


def test_api_director_uses_the_model_the_user_typed():
    srv, seen = api_server()
    with srv as url:
        core.save_settings({"director": "api", "api_base": url + "/v1", "api_key": "k", "api_model": "gemini-2.5-flash"})
        director.ask("xin chào")
    assert [x["path"] for x in seen] == ["/v1/chat/completions"] and seen[0]["body"]["model"] == "gemini-2.5-flash"


def test_api_director_errors_are_readable():
    core.save_settings({"director": "api", "api_key": ""})
    with pytest.raises(RuntimeError, match="Chưa nhập API key"):
        director.ask("x")
    srv, _ = api_server(fail=429)
    with srv as url:
        core.save_settings({"director": "api", "api_base": url + "/v1", "api_key": "k", "api_model": "m"})
        with pytest.raises(RuntimeError, match="429"):
            director.ask("x")
        assert director.ideas("x", "papercraft")["by"] == "manual", "ideas fall back to templates and say why"
    srv, _ = api_server(models=())
    with srv as url:
        core.save_settings({"director": "api", "api_base": url + "/v1", "api_key": "k", "api_model": ""})
        with pytest.raises(RuntimeError, match="không liệt kê"):
            director.ask("x")


def test_claude_director_needs_the_cli(monkeypatch):
    monkeypatch.setattr(director, "claude_path", lambda: None)
    with pytest.raises(RuntimeError, match="Không tìm thấy Claude Code"):
        director.ask("x")
    with pytest.raises(RuntimeError, match="cần Claude Code"):
        director.run_builder(core.Job("p_00000000", "b", "b"), dict(id="p_00000000"), "x")


def test_the_script_prompt_demands_a_real_ending(make_project, monkeypatch):
    seen = []

    def fake(prompt, system=None, timeout=0):
        seen.append(prompt)
        if "Phác thảo CỐT TRUYỆN" in prompt:
            return json.dumps(dict(title="T", theme="x", beats=[dict(beat="Mở đầu", what="a", turn="b")]))
        return json.dumps(dict(title="T", scenes=[dict(beat="Kết", visual="v", narration=" ".join(["từ"] * 230), motion="m")]))
    monkeypatch.setattr(director, "ask", fake)
    p = make_project(style="papercraft")
    director.write_script(dict(p, duration=60))
    outline, script = seen[0], seen[1]
    assert "không kết lửng" in outline and "CÁI KẾT trọn vẹn" in outline
    assert "Cảnh cuối là cái kết thật sự" in script and "không phải câu đố" in script


# ---------------------------------------------------------------- opening lines and the posting pack
def test_script_asks_for_five_opening_lines_and_keeps_them(make_project, monkeypatch):
    seen = []
    hooks = ["“Cái máy bảo: bố tôi không có vân tay.”", "Bố tôi nặn bánh ba mươi năm, giờ máy không nhận ra bố.", "  Bàn tay ấy   trơn như mặt kính. ",
             "Ai chứng minh được một người cha là chính ông?", "Còn ba ngày nữa đèo đóng tuyết.", "câu thứ sáu bị bỏ", "Còn ba ngày nữa đèo đóng tuyết."]

    def fake(prompt, system=None, timeout=0):
        seen.append(prompt)
        return json.dumps(dict(title="T", hooks=hooks, hook_pick=0,
                               scenes=[dict(beat="Mở đầu", visual="v", narration=hooks[0] + " " + " ".join(["từ"] * 90), motion="m")]))
    monkeypatch.setattr(director, "ask", fake)
    script, scenes = director.write_script(dict(make_project(style="papercraft"), duration=30))
    assert "NĂM câu mở" in seen[0] and '"hooks"' in seen[0] and "hook_pick" in seen[0]
    assert "CỠ CẢNH" in seen[0] and "GÓC MÁY" in seen[0] and "bước ngoặt" in seen[0], "the script is written with a director's eye for shots and light"
    assert script["hooks"] == [hooks[0], hooks[1], "Bàn tay ấy trơn như mặt kính.", hooks[3], hooks[4]], "five, tidied, no repeats"
    assert scenes[0]["narration"].startswith(script["hooks"][0])
    assert director.normalise_script(dict(scenes=[dict(narration="a")]))[0]["hooks"] == [], "an old or hand-written script simply has none"


@pytest.mark.parametrize("line,flag", [
    ("“Cái máy bảo: bố tôi không có vân tay.”", None),
    ("Xin chào các bạn, hôm nay mình kể một câu chuyện", "lời chào"),
    ("Chú gấu vô cùng tuyệt vời ấy sống ở chân đèo", "chung chung"),
    ("Bố mất vân tay bởi vì ba mươi năm nhào bột", "tự trả lời"),
    ("Bố ơi", "chưa đủ"),
    (" ".join(["từ"] * 20), "dài hơn ba giây"),
])
def test_opening_line_checks(line, flag):
    r = director.lint_hook(line)
    assert r["words"] == len(line.split())
    assert (r["notes"] == []) if flag is None else any(flag in n for n in r["notes"]), r


def kinds(r):
    return {k for k, _ in r["issues"]}


def test_title_and_thumbnail_are_checked_as_one_pair():
    good = director.lint_title("Máy quét từ chối bác Nâu 3 lần", "bàn tay bố")
    assert good["issues"] == [] and good["score"] == 100 and good["chars"] == 30
    assert kinds(director.lint_title("", "")) == {"empty"} and director.lint_title("", "")["score"] == 0
    assert "thumb" in kinds(director.lint_title("Máy quét từ chối bác Nâu 3 lần")), "a title alone is half a pair"
    dup = director.lint_title("Máy quét từ chối bác Nâu 3 lần", "MÁY QUÉT")
    assert "duplicate" in kinds(dup) and "máy" in dict(dup["issues"])["duplicate"]
    assert "thumb" in kinds(director.lint_title("Máy quét từ chối bác Nâu 3 lần", "bốn từ trên ảnh"))
    long = director.lint_title("Bác Nâu đi tìm lại vân tay của mình suốt ba mươi ngày đêm tuyết phủ trên đèo", "CHỈ CON BIẾT")
    assert {"length", "mobile"} <= kinds(long) and "…" in dict(long["issues"])["mobile"]
    mid = director.lint_title("Bố tôi không có vân tay, và cái máy nói đúng", "CHỈ MẬT BIẾT")
    assert kinds(mid) == {"mobile", "concrete"}, "44 characters: fine on a desktop, cut on a phone"
    phone = director.lint_title("Máy bảo bố tôi không có vân tay, tôi thuộc 10 ngón ấy", "Thành người lạ")
    assert kinds(phone) == {"mobile"} and 90 <= phone["score"] < 100, "one open issue never reads as a perfect score"
    assert "concrete" in kinds(director.lint_title("Dấu Tay Của Bố", "ba từ thôi")), "a Title Cased Line names nobody"
    assert "concrete" in kinds(director.lint_title("Mật nhắm mắt vẫn nhận ra bố", "ba từ thôi")), "a first word is capitalised anyway"
    cast = director.cast_names(dict(characters=[dict(name="Bác Nâu"), dict(name="Mật"), dict(name="máy quét")]))
    assert cast == ["Bác Nâu", "Nâu", "Mật", "máy quét"]
    assert "concrete" not in kinds(director.lint_title("Mật nhắm mắt vẫn nhận ra bố", "ba từ thôi", cast)), "unless the film has a character of that name"
    assert "concrete" not in kinds(director.lint_title("Chỉ con gái mới nhận ra Nâu", "ba từ thôi", cast))
    bad = director.lint_title("Câu chuyện về một chú gấu vô cùng tuyệt vời khiến bạn bất ngờ rơi nước mắt khi xem", "Chú gấu tuyệt vời nhất")
    assert {"length", "vague", "front", "duplicate", "thumb", "concrete"} <= kinds(bad) and bad["score"] < 20
    assert "shouting" in kinds(director.lint_title("BỐ TÔI KHÔNG CÓ vân tay", "x"))
    assert good["score"] > mid["score"] > bad["score"] and good["score"] > long["score"] > bad["score"]


def test_posting_pack_ranks_what_the_director_proposes(make_project, monkeypatch):
    p = make_project()
    seen = []
    reply = [dict(title="Câu chuyện về một chú thỏ vô cùng tuyệt vời", thumb="chú thỏ tuyệt vời nhất", scene="s01"),
             dict(title="Thỏ gặp Rùa lúc 5 giờ sáng", thumb="AI NHANH HƠN", scene="s02"),
             dict(title="thỏ gặp rùa lúc 5 giờ sáng", thumb="trùng", scene="s02"),
             dict(title="Vì sao Thỏ dừng lại giữa đường?", thumb="KHÔNG PHẢI MỆT", scene="s99"),
             dict(title="   ", thumb="rỗng"), "rác"]

    def fake(prompt, system=None, timeout=0):
        seen.append(prompt)
        return json.dumps(reply, ensure_ascii=False)
    monkeypatch.setattr(director, "ask", fake)
    rows = director.package(p)
    assert "MƯỜI cặp" in seen[0] and "Chú thỏ giấy bước ra khỏi hang" in seen[0] and "không bịa con số" in seen[0]
    assert [r["title"] for r in rows] == ["Thỏ gặp Rùa lúc 5 giờ sáng", "Vì sao Thỏ dừng lại giữa đường?", "Câu chuyện về một chú thỏ vô cùng tuyệt vời"]
    assert rows[0]["scene"] == "s02" and rows[1]["scene"] is None, "a scene the film does not have is dropped"
    assert rows[0]["score"] >= rows[1]["score"] > rows[2]["score"]
    monkeypatch.setattr(director, "ask", lambda *a, **k: "[]")
    with pytest.raises(ValueError):
        director.package(p)
    with pytest.raises(RuntimeError):
        director.package(dict(p, scenes=[]))
