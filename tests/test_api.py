"""The HTTP API the page talks to."""
import io, json, sys, time
import pytest
from server import core, director, pipeline, trends
from helpers import wait_job, image, wav

PNG = None


def png_bytes(tmp_path):
    return image(tmp_path / "a.png", "64x64").read_bytes()


def new(client, **body):
    r = client.post("/api/projects", json=dict(dict(title="Thử", idea="ý", style="giaybo", format="reel"), **body))
    assert r.status_code == 200
    return r.json()


def test_page_and_static_files(client):
    r = client.get("/")
    assert r.status_code == 200 and "Xưởng Giấy" in r.text and r.headers["cache-control"] == "no-cache"
    assert client.get("/app.js").headers["cache-control"] == "no-cache"
    assert client.get("/fonts/BeVietnamPro-ExtraBold.ttf").status_code == 200
    assert client.get("/khong-co.html").status_code == 404


def test_options_and_status(client):
    o = client.get("/api/options").json()
    assert {t["id"] for t in o["tones"]} == set(director.TONES) and 180 in o["durations"] and "medium" in o["sub_sizes"]
    s = client.get("/api/status").json()
    assert s["ffmpeg"] is True and set(s) >= {"claude", "papercraft", "vieneu", "playwright", "chrome", "gpu", "comfy", "director"}
    assert s["comfy"]["ok"] in (True, False)


def test_create_clamps_and_defaults(client):
    p = new(client, duration=5000, tone="không có", style="lạ", format="imax", title="")
    assert (p["duration"], p["tone"], p["style"], p["format"]) == (240, "sausac", "papercraft", "reel") and p["title"]
    assert new(client, duration=3)["duration"] == 15
    p = new(client, duration=180, tone="hai")
    assert p["tone"] == "hai" and p["plan"] == dict(scenes=20, words=director.plan(180)[2], have=0) and p["base"] == f"/p/{p['id']}/"


def test_crud(client):
    p = new(client)
    assert client.get(f"/api/projects/{p['id']}").json()["id"] == p["id"]
    assert p["id"] in [x["id"] for x in client.get("/api/projects").json()["projects"]]
    assert client.delete(f"/api/projects/{p['id']}").json() == {"ok": True}
    assert client.get(f"/api/projects/{p['id']}").status_code == 404
    assert p["id"] not in [x["id"] for x in client.get("/api/projects").json()["projects"]]


@pytest.mark.parametrize("pid", ["p_0000dead", "abc", "p_ABCDEFGH", "..%2F..%2Fsettings"])
def test_unknown_project_is_404_everywhere(client, pid):
    assert client.get(f"/api/projects/{pid}").status_code == 404
    gone = (404, 405)      # an encoded slash never reaches a project route at all
    assert client.patch(f"/api/projects/{pid}", json={}).status_code in gone
    for path in ("voice", "assemble", "paper/build", "paper/render", "comfy/images", "comfy/videos"):
        assert client.post(f"/api/projects/{pid}/{path}", json={}).status_code in gone, path
    assert not [j for j in core.JOBS.values() if j.project == pid], "no job was started for a project that does not exist"


def test_patch_fields(client):
    p = new(client)
    r = client.patch(f"/api/projects/{p['id']}", json=dict(title="Mới", duration="abc", tone="phieuluu", format="1080p", style="x",
                                                           id="p_hack0000", final={"file": "x"}, seed=1)).json()
    assert (r["title"], r["duration"], r["tone"], r["format"], r["style"]) == ("Mới", 60, "phieuluu", "1080p", "papercraft")
    assert r["id"] == p["id"] and r["final"] is None, "only the editable fields can be set"
    assert client.patch(f"/api/projects/{p['id']}", json=dict(duration=120)).json()["plan"]["scenes"] == 13


def test_scene_editing_keeps_ids_and_drops_stale_voice(client):
    p = new(client)
    pid = p["id"]
    p = client.post(f"/api/projects/{pid}/script/blank").json()
    assert [s["id"] for s in p["scenes"]] == ["s01", "s02", "s03"] and p["script"]["title"] == "Thử"
    assert len(client.post(f"/api/projects/{pid}/script/blank").json()["scenes"]) == 3, "asking twice adds nothing"

    def voiced(pp):
        for s in pp["scenes"]:
            s["narration"] = "Lời " + s["id"]
            s["audio"] = dict(file="audio/x.wav", dur=1.0, text=s["narration"], cues=[])
    core.update_project(pid, voiced)
    scenes = [dict(id="s03", narration="Lời s03", beat="Kết"), dict(id="s01", narration="Lời đã sửa"), dict(narration="Cảnh mới", visual="v"),
              dict(id="lạ", narration="id lạ")]
    r = client.patch(f"/api/projects/{pid}", json=dict(scenes=scenes, script=dict(theme="Thông điệp", world="Rừng", hack="x"))).json()
    assert [s["id"] for s in r["scenes"]] == ["s03", "s01", "s02", "s04"], "kept ids stay, new scenes take free ids, s02 was removed and reused"
    assert r["scenes"][0]["audio"] and r["scenes"][0]["beat"] == "Kết", "unchanged words keep their recording"
    assert r["scenes"][1]["audio"] is None, "changed words lose it"
    assert r["scenes"][2].get("audio") is None and r["scenes"][2]["narration"] == "Cảnh mới"
    assert r["script"]["theme"] == "Thông điệp" and "hack" not in r["script"]
    assert all(s["t"]["dur"] > 0 for s in r["scenes"]) and r["total"] == pytest.approx(sum(s["t"]["dur"] for s in r["scenes"]), abs=0.02)
    many = client.patch(f"/api/projects/{pid}", json=dict(scenes=[dict(narration=str(i)) for i in range(80)])).json()
    assert len(many["scenes"]) == director.MAX_SCENES and len({s["id"] for s in many["scenes"]}) == director.MAX_SCENES


def test_script_endpoint(client, monkeypatch):
    p = new(client, style="papercraft", title="")
    pid = p["id"]
    core.save_settings({"director": "manual"})
    r = client.post(f"/api/projects/{pid}/script", json={})
    assert r.status_code == 400 and "tự viết" in r.json()["detail"]
    core.save_settings({"director": "claude"})
    core.update_project(pid, lambda pp: pp.update(final=dict(file="out/x.mp4"), paper=dict(session="cũ")))
    seen = {}

    def fake(pp, note=""):
        seen.update(note=note, duration=pp["duration"])
        return dict(title="Tên phim AI", logline="", theme="", world="", palette=[], characters=[], caption=""), [dict(id="s01", visual="v", narration="n", motion="")]
    monkeypatch.setattr(director, "write_script", fake)
    r = client.post(f"/api/projects/{pid}/script", json=dict(note="kết mở")).json()
    assert r["title"] == "Tên phim AI" and len(r["scenes"]) == 1 and seen == dict(note="kết mở", duration=60)
    assert r["final"] is None and r["paper"] == {}, "a new script retires the old build and film"
    monkeypatch.setattr(director, "write_script", lambda pp, note="": (_ for _ in ()).throw(ValueError("Đạo diễn không trả về JSON.")))
    r = client.post(f"/api/projects/{pid}/script", json={})
    assert r.status_code == 400 and "JSON" in r.json()["detail"]
    assert len(client.get(f"/api/projects/{pid}").json()["scenes"]) == 1, "a failed rewrite leaves the script alone"


def test_ideas_endpoint(client):
    core.save_settings({"director": "manual"})
    r = client.post("/api/ideas", json=dict(topic="thợ xây", style="papercraft", duration=90, tone="hai")).json()
    assert r["by"] == "manual" and r["ideas"]


def test_uploads(client, tmp_path):
    p = new(client)
    pid = p["id"]
    client.post(f"/api/projects/{pid}/script/blank")
    core.update_project(pid, lambda pp: pp["scenes"][0].update(clip="clips/old.mp4"))
    png = png_bytes(tmp_path)
    r = client.post(f"/api/projects/{pid}/scenes/s01/image", files=dict(file=("ảnh của tôi.PNG", png, "image/png")))
    s = r.json()["scenes"][0]
    assert r.status_code == 200 and s["image"].startswith("images/s01_up_") and s["image"].endswith(".png") and s["clip"] is None
    assert client.get(f"/p/{pid}/{s['image']}").content == png
    assert client.post(f"/api/projects/{pid}/scenes/s01/image", files=dict(file=("virus.exe", b"MZ", "image/png"))).status_code == 400
    assert client.post(f"/api/projects/{pid}/scenes/s01/image", files=dict(file=("../../x.svg", b"<svg/>", "image/svg+xml"))).status_code == 400
    assert client.post(f"/api/projects/{pid}/scenes/s99/image", files=dict(file=("a.png", png, "image/png"))).status_code == 404
    mp3 = wav(tmp_path / "n.wav", 0.5).read_bytes()
    r = client.post(f"/api/projects/{pid}/music", files=dict(file=("..\\..\\nhạc nền.wav", mp3, "audio/wav"))).json()
    assert r["music"] == "audio/music.wav", "the upload gets our own file name, whatever the browser sent"
    assert client.post(f"/api/projects/{pid}/music", files=dict(file=("a.txt", b"x", "text/plain"))).status_code == 400
    assert client.delete(f"/api/projects/{pid}/music").json()["music"] is None


def test_project_files_cannot_escape_the_project(client, make_project):
    p = make_project()
    (core.DATA / "settings.json").write_text('{"api_key": "bí mật"}', encoding="utf-8")
    for path in ("../../settings.json", "..%2F..%2Fsettings.json", "%2e%2e/%2e%2e/settings.json", "..\\..\\settings.json", "audio/../../../settings.json", ""):
        r = client.get(f"/p/{p['id']}/{path}")
        assert r.status_code == 404 and "bí mật" not in r.text, path
    assert client.get(f"/p/{p['id']}/project.json").status_code == 200
    assert client.get("/p/p_0000dead/project.json").status_code == 404
    assert client.get("/data-audio/..%2F..%2Fsettings.json").status_code == 404


def test_settings_endpoint_never_returns_keys(client):
    r = client.put("/api/settings", json=dict(api_key="khoa-bi-mat", director="api", comfy_url="http://x:1")).json()
    assert r["api_key"] == "" and r["api_key_set"] is True and r["director"] == "api"
    assert "khoa-bi-mat" not in client.get("/api/settings").text
    client.put("/api/settings", json=dict(api_key="", director="claude"))
    assert core.get_settings()["api_key"] == "khoa-bi-mat", "an empty field means: keep the saved key"
    client.put("/api/settings", json=dict(api_key_clear=True))
    assert core.get_settings()["api_key"] == ""


def test_jobs_endpoints(client, make_project):
    p = make_project(narrs=())
    assert client.get("/api/jobs/j_khongco").status_code == 404 and client.post("/api/jobs/j_khongco/cancel").status_code == 404
    j = client.post(f"/api/projects/{p['id']}/assemble", json={}).json()
    done = wait_job(j["id"])
    assert done.status == "error" and "Chưa có cảnh" in done.error
    got = client.get(f"/api/jobs/{j['id']}?since=0").json()
    assert got["status"] == "error" and got["log"] and client.get(f"/api/jobs?project={p['id']}").json()["jobs"][0]["id"] == j["id"]
    j = client.post(f"/api/projects/{p['id']}/voice", json={}).json()
    assert "Chưa có lời kể" in wait_job(j["id"]).error


def test_running_job_blocks_a_twin_and_a_delete(client, make_project, monkeypatch):
    p = make_project()
    monkeypatch.setattr(pipeline, "job_voice", lambda j, pid, only=None: j.run([sys.executable, "-c", "import time; time.sleep(30)"]))
    j = client.post(f"/api/projects/{p['id']}/voice", json={}).json()
    t0 = time.time()
    while core.JOBS[j["id"]].status != "running" and time.time() - t0 < 5:
        time.sleep(0.02)
    r = client.post(f"/api/projects/{p['id']}/voice", json={})
    assert r.status_code == 400 and "đang chạy" in r.json()["detail"]
    assert client.delete(f"/api/projects/{p['id']}").status_code == 400
    assert client.post(f"/api/jobs/{j['id']}/cancel").status_code == 200
    assert wait_job(j["id"], 20).status == "cancelled"
    assert client.delete(f"/api/projects/{p['id']}").status_code == 200


def test_paper_reset(client, make_project):
    p = make_project(style="papercraft")
    d = core.pdir(p["id"]) / "paper"
    (d / "frames").mkdir(parents=True)
    (d / "scene.js").write_text("// x", encoding="utf-8")
    (d / "frames" / "s01.mp4").write_bytes(b"x")
    (d / "harness.js").write_text("// kit", encoding="utf-8")
    core.update_project(p["id"], lambda pp: (pp.update(paper=dict(session="s", pending=[["s02"]])), pp["scenes"][0].update(clip="paper/frames/s01.mp4"),
                                             pp["scenes"][1].update(clip="clips/keep.mp4")))
    assert client.get(f"/api/projects/{p['id']}").json()["paper_ready"] is True
    r = client.post(f"/api/projects/{p['id']}/paper/reset").json()
    assert r["paper"] == {} and r["paper_ready"] is False and r["scenes"][0]["clip"] is None and r["scenes"][1]["clip"] == "clips/keep.mp4"
    assert not (d / "scene.js").exists() and not (d / "frames").exists() and (d / "harness.js").exists()


def test_trends_endpoint(client, monkeypatch):
    trends._cache.clear()
    calls = []
    monkeypatch.setitem(trends.SOURCES, "google", ("Google Trends", "", lambda geo: calls.append(geo) or [dict(title="thợ xây", metric="100+", image=None, note="", url="u")]))
    r = client.get("/api/trends?source=google&geo=ZZ").json()
    assert r["items"][0]["title"] == "thợ xây" and r["cached"] is False and calls == ["VN"], "an unknown country falls back to Việt Nam"
    assert client.get("/api/trends?source=google&geo=VN").json()["cached"] is True and calls == ["VN"]
    assert client.get("/api/trends?source=khongco").status_code == 404
    r = client.get("/api/trends?source=youtube&geo=VN")
    assert r.status_code == 400 and "key" in r.json()["detail"]

    def down(geo):
        raise OSError("mạng rớt")
    monkeypatch.setitem(trends.SOURCES, "music", ("Nhạc", "", down))
    assert client.get("/api/trends?source=music&geo=VN").status_code == 502
    src = client.get("/api/trends/sources").json()
    assert {s["id"] for s in src["sources"]} >= {"google", "wikipedia", "music", "youtube", "hackernews"} and src["geos"][0]["id"] == "VN"


def test_trend_parsers(monkeypatch):
    rss = """<rss xmlns:ht="https://trends.google.com/trending/rss"><channel><item><title>thợ xây</title>
<ht:approx_traffic>100+</ht:approx_traffic><ht:picture>http://i/p.jpg</ht:picture>
<ht:news_item><ht:news_item_title>Tin một</ht:news_item_title><ht:news_item_url>http://n/1</ht:news_item_url></ht:news_item></item>
<item><title>không tin</title><ht:approx_traffic>50+</ht:approx_traffic></item></channel></rss>"""

    class R:
        content = rss.encode()
    monkeypatch.setattr(trends, "_get", lambda url, **kw: R())
    got = trends.google("VN")
    assert got[0] == dict(title="thợ xây", metric="100+ lượt tìm", image="http://i/p.jpg", note="Tin một", url="http://n/1")
    assert got[1]["note"] == "" and "trends.google.com" in got[1]["url"]
    assert trends.WIKI_SKIP.search("Trang_Chính") and trends.WIKI_SKIP.search("Đặc_biệt:Tìm_kiếm") and trends.WIKI_SKIP.search("XNXX")
    assert not trends.WIKI_SKIP.search("Hồ_Gươm") and not trends.WIKI_SKIP.search("Bánh_mì")


def test_posting_pack_endpoint_and_live_title_check(client, make_project, clean_settings, monkeypatch):
    from server import director
    p = make_project()
    pid = p["id"]
    got = client.get(f"/api/projects/{pid}").json()
    assert got["hooks"] == [] and got["post"]["score"] == 0, "nothing to check yet"
    core.save_settings({"director": "manual"})
    r = client.post(f"/api/projects/{pid}/package")
    assert r.status_code == 400 and "tự viết" in r.json()["detail"]
    got = client.patch(f"/api/projects/{pid}", json=dict(script=dict(post_title="Thỏ gặp Rùa lúc 5 giờ sáng", post_thumb="AI NHANH HƠN"))).json()
    assert got["post"]["score"] == 100 and got["script"]["post_title"] == "Thỏ gặp Rùa lúc 5 giờ sáng", "a hand-typed title is checked too"
    got = client.patch(f"/api/projects/{pid}", json=dict(script=dict(post_thumb="THỎ GẶP RÙA"))).json()
    assert any(k == "duplicate" for k, _ in got["post"]["issues"])
    core.save_settings({"director": "claude"})
    monkeypatch.setattr(director, "ask", lambda *a, **k: '[{"title": "Rùa thắng Thỏ 2 bước chân", "thumb": "ĐỪNG NGỦ", "scene": "s02"}, {"title": "Chuyện thỏ và rùa", "thumb": ""}]')
    got = client.post(f"/api/projects/{pid}/package").json()
    sc = got["script"]
    assert sc["post_title"] == "Rùa thắng Thỏ 2 bước chân" and sc["post_thumb"] == "ĐỪNG NGỦ" and sc["post_scene"] == "s02"
    assert [o["title"] for o in sc["post_options"]] == ["Rùa thắng Thỏ 2 bước chân", "Chuyện thỏ và rùa"] and got["post"]["score"] == 100
    assert sc["title"] == "Phim thử" and sc["logline"] == "Thỏ gặp rùa.", "the rest of the script is untouched"
    monkeypatch.setattr(director, "ask", lambda *a, **k: "không phải JSON")
    assert client.post(f"/api/projects/{pid}/package").status_code == 400
    assert client.post("/api/projects/p_khongco/package").status_code == 404


def test_opening_lines_reach_the_page_with_their_checks(client, make_project):
    p = make_project()
    p["script"]["hooks"] = ["Chú thỏ giấy bước ra khỏi hang.", "Xin chào các bạn, hôm nay có chuyện thỏ và rùa"]
    core.save_project(p)
    got = client.get(f"/api/projects/{p['id']}").json()
    assert [h["text"] for h in got["hooks"]] == p["script"]["hooks"] and got["hooks"][0]["notes"] == [] and got["hooks"][1]["notes"]
    got = client.patch(f"/api/projects/{p['id']}", json=dict(script=dict(title="Tên mới", hooks=["bị chèn"]))).json()
    assert got["script"]["hooks"] == p["script"]["hooks"], "the page cannot overwrite the director's drafts"
