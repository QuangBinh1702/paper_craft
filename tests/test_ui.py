"""The page itself, driven in a real browser (Chrome through Playwright) against a server on the test data folder.
Covers what the API tests cannot see: rendering, clicks, autosave, the subtitle switch, the phone layout."""
import json, os, socket, subprocess, sys, time
import httpx
import pytest
from server import core, pipeline
from helpers import add_voice, add_clips

pw = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def site():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    env = dict(os.environ, XUONGGIAY_DATA=str(core.DATA), PYTHONUTF8="1")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "server.app:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
                            cwd=str(core.ROOT), env=env)
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                if httpx.get(url + "/api/options", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.2)
        else:
            raise RuntimeError("the test server did not start")
        yield url
    finally:
        proc.terminate()
        proc.wait(timeout=10)


@pytest.fixture(scope="module")
def browser():
    with pw.sync_playwright() as p:
        try:
            b = p.chromium.launch(channel="chrome", headless=True)
        except Exception:
            b = p.chromium.launch(headless=True)
        yield b
        b.close()


@pytest.fixture
def page(browser, site):
    core.save_settings({"director": "manual"})          # the page must never spend the user's Claude quota in a test
    ctx = browser.new_context(viewport=dict(width=1320, height=860), locale="vi-VN")
    pg = ctx.new_page()
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append("pageerror: " + str(e)))
    pg.on("console", lambda m: pg.errors.append("console: " + m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
    pg.on("response", lambda r: pg.errors.append(f"{r.status} {r.request.method} {r.url}") if r.status >= 400 else None)
    trends = dict(items=[dict(title="thợ xây", metric="100+ lượt tìm", image=None, note="Tin về thợ xây", url="https://example.com/1"),
                         dict(title="bánh mì", metric="50+ lượt tìm", image=None, note="", url="https://example.com/2")], cached=False, at=1)
    pg.route("**/api/trends?*", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(trends)))
    pg.on("dialog", lambda d: d.accept())
    yield pg
    ctx.close()
    assert not pg.errors, pg.errors


def no_sideways_scroll(pg):
    return pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")


def test_from_idea_to_an_edited_script(page, site):
    page.goto(site + "/")
    page.wait_for_selector("#idea")
    assert "phim giấy" in page.inner_text("h1")
    page.wait_for_selector("text=thợ xây")                                  # the trend list on the first page
    page.fill("#idea", "Chú rùa giấy thi chạy với thỏ")
    page.click('[data-act="style"][data-v="giaybo"]')
    page.click('[data-act="duration"][data-v="180"]')
    page.click('[data-act="tone"][data-v="hai"]')
    assert "lập dàn ý" in page.inner_text("main")
    page.click('[data-act="create"]')
    page.wait_for_selector('[data-act="blank-script"]')
    pid = page.url.split("/p/")[1].split("/")[0]
    assert "cần khoảng 20 cảnh" in page.inner_text("main")
    assert page.get_attribute('[data-act="p-duration"][data-v="180"]', "class").endswith("on")
    page.click('[data-act="blank-script"]')
    page.wait_for_selector('[data-k="narration"]')
    assert page.locator('[data-k="narration"]').count() == 3
    page.fill('[data-scene="0"][data-k="beat"]', "Mở đầu")
    page.fill('[data-scene="0"][data-k="narration"]', "Rùa buộc dây giày. Thỏ thì đang quay TikTok.")
    page.fill('[data-scene="0"][data-k="image_prompt"]', "paper cutout style, a turtle")
    page.click('[data-act="scene-add"]')
    page.wait_for_function("document.querySelectorAll('[data-k=\"narration\"]').length === 4")
    assert page.input_value('[data-scene="0"][data-k="narration"]').startswith("Rùa buộc"), "adding a scene keeps what was typed"
    page.wait_for_timeout(1800)                                             # autosave
    saved = core.load_project(pid)
    assert saved["style"] == "giaybo" and saved["duration"] == 180 and saved["tone"] == "hai" and len(saved["scenes"]) == 4
    assert saved["scenes"][0]["beat"] == "Mở đầu" and saved["scenes"][0]["image_prompt"] == "paper cutout style, a turtle"
    page.reload()
    page.wait_for_selector('[data-k="narration"]')
    assert page.input_value('[data-scene="0"][data-k="narration"]') == "Rùa buộc dây giày. Thỏ thì đang quay TikTok."
    page.click('[data-act="p-duration"][data-v="30"]')
    page.wait_for_function("document.querySelector('main').innerText.includes('cần khoảng 3 cảnh')")
    page.click('[data-act="scene-del"] >> nth=3')
    page.wait_for_function("document.querySelectorAll('[data-k=\"narration\"]').length === 3")
    for step in ("voice", "visual", "edit"):                                # every step renders without the earlier ones being done
        page.goto(f"{site}/#/p/{pid}/{step}")
        page.wait_for_selector(".step-head h2")
        assert no_sideways_scroll(page)
    page.set_viewport_size(dict(width=375, height=812))
    for step in ("script", "voice", "visual", "edit"):
        page.goto(f"{site}/#/p/{pid}/{step}")
        page.wait_for_selector(".step-head h2")
        assert no_sideways_scroll(page), f"the {step} step fits a phone"
    page.goto(site + "/#/")
    page.wait_for_selector("#idea")
    assert no_sideways_scroll(page)


def test_subtitle_switch_swaps_the_film(page, site, make_project, job):
    p = make_project()
    add_voice(p)
    add_clips(p)
    pipeline.job_assemble(job, p["id"], True)
    f = core.load_project(p["id"])["final"]
    page.goto(f"{site}/#/p/{p['id']}/edit")
    page.wait_for_selector("video")
    assert page.get_attribute("video", "src").endswith(f["sub"]) and page.get_attribute('[data-act="sub-toggle"]', "aria-checked") == "true"
    page.wait_for_function("document.querySelector('video').readyState >= 1")
    assert page.evaluate("document.querySelector('video').duration") == pytest.approx(f["dur"], abs=0.2), "the browser can play the export"
    page.click('[data-act="sub-toggle"]')
    page.wait_for_function("document.querySelector('[data-act=\"sub-toggle\"]').getAttribute('aria-checked') === 'false'")
    assert page.get_attribute("video", "src").endswith(f["clean"]) and "Tắt" in page.inner_text('[data-act="sub-toggle"]')
    links = page.eval_on_selector_all("a[download]", "els => els.map(e => e.getAttribute('href'))")
    assert [x.split("/out/")[1] for x in links] == [f["sub"].split("/")[1], f["clean"].split("/")[1], "subs.srt"]
    page.click('[data-act="sub-toggle"]')
    page.wait_for_function("document.querySelector('video').getAttribute('src').includes('_sub')")
    page.goto(site + "/#/")
    page.wait_for_selector(f'a[href="#/p/{p["id"]}/script"], a[href^="#/p/{p["id"]}"]')
    assert "đã xuất" in page.inner_text("main").lower()


def test_trends_page_and_settings_drawer(page, site):
    page.goto(site + "/#/trends")
    page.wait_for_selector("text=Tin về thợ xây")
    assert page.locator('[data-act="trend-idea"]').count() >= 2
    page.click('[data-act="trend-idea"] >> nth=0')                          # manual mode: template ideas, no model call
    page.wait_for_selector('[data-act="use-idea"]')
    assert "thợ xây" in page.inner_text(".ideas")
    page.click('[data-act="use-idea"] >> nth=0')
    page.wait_for_function("document.querySelector('#idea').value.includes('thợ xây')")
    page.click('[data-act="settings"]')
    page.wait_for_selector('#drawer [data-set="comfy_url"]')
    page.fill('#drawer [data-set="comfy_url"]', "http://may-gpu:8188")
    page.click('[data-act="save-settings"]')
    page.wait_for_function("document.querySelector('#drawer').hidden === true")
    assert core.get_settings()["comfy_url"] == "http://may-gpu:8188"
    page.wait_for_timeout(6000)                                             # the slow tool check coming back must not reopen or reset it
    assert page.evaluate("document.querySelector('#drawer').hidden") is True
    page.click('[data-act="settings"]')
    page.wait_for_selector('#drawer [data-set="lora_trigger"]')
    page.fill('#drawer [data-set="lora_trigger"]', "giấy bồi của tôi")
    page.wait_for_timeout(6000)
    assert page.input_value('#drawer [data-set="lora_trigger"]') == "giấy bồi của tôi", "typing survives the background refresh"
    page.keyboard.press("Escape")
    assert page.evaluate("document.querySelector('#drawer').hidden") is True


def test_half_built_paper_film_offers_to_continue(page, site, make_project):
    p = make_project(style="papercraft", narrs=tuple(f"Cảnh {i}." for i in range(1, 8)))
    d = pipeline.scaffold_paper(p["id"])
    (d / "scene.js").write_text("// một cảnh trống\n", encoding="utf-8")
    core.update_project(p["id"], lambda pp: pp.update(paper=dict(session="phien", built=1, report="**Đợt 1** xong.", timing=[], rendered=None,
                                                                 pending=[["s05", "s06", "s07"]])))
    page.goto(f"{site}/#/p/{p['id']}/visual")
    page.wait_for_selector('[data-act="paper-continue"]')
    text = page.inner_text("main")
    assert "cảnh 5–7" in text and "Đợt 1" in text
    assert page.locator('[data-act="paper-render"]').count() == 0, "no render button until every pass is built"
    core.update_project(p["id"], lambda pp: pp["paper"].update(pending=[]))
    page.reload()
    page.wait_for_selector('[data-act="paper-render"]')
    assert page.locator('[data-act="paper-continue"]').count() == 0


def test_opening_lines_and_posting_pack(page, site, make_project):
    p = make_project(style="papercraft", narrs=("Chú thỏ giấy bước ra khỏi hang. Trời đã sáng.", "Rồi chú gặp một con rùa."))
    p["script"].update(hooks=["Chú thỏ giấy bước ra khỏi hang.", "“Ai bảo rùa thì không biết vội?”", "Sáng nay khu rừng giấy thiếu mất một tiếng chân."],
                       caption="Thỏ và rùa. #phimgiay", post_options=[dict(title="Rùa thắng Thỏ 2 bước chân", thumb="ĐỪNG NGỦ", scene="s02", score=100),
                                                                     dict(title="Vì sao Thỏ dừng lại giữa đường?", thumb="KHÔNG PHẢI MỆT", scene="s01", score=96)])
    p["final"] = dict(file="out/none.mp4", clean="out/none.mp4", sub=None, srt=None, vtt=None, dur=5.0, at=1, size_mb=1.0, subtitles=False, sub_size="medium")
    core.save_project(p)
    pid = p["id"]
    page.route("**/out/**", lambda r: r.fulfill(status=200, content_type="video/mp4", body=b""))
    # the script step: three drafts, the one in use is marked, a click swaps scene 1's first sentence only
    page.goto(f"{site}/#/p/{pid}/script")
    page.wait_for_selector('[data-act="hook-pick"]')
    assert page.locator('[data-act="hook-pick"]').count() == 3 and "Đang dùng" in page.inner_text('[data-act="hook-pick"].on')
    assert page.locator('[data-act="hook-pick"].on').count() == 1
    page.click('[data-act="hook-pick"] >> nth=1')
    page.wait_for_function("document.querySelector('[data-scene=\"0\"][data-k=\"narration\"]').value.startsWith('“Ai bảo rùa')")
    assert page.input_value('[data-scene="0"][data-k="narration"]') == "“Ai bảo rùa thì không biết vội?” Trời đã sáng."
    page.wait_for_function("document.querySelectorAll('[data-act=\"hook-pick\"]')[1].classList.contains('on')")
    for _ in range(40):
        if core.load_project(pid)["scenes"][0]["narration"].startswith("“Ai bảo rùa"):
            break
        time.sleep(0.1)
    assert core.load_project(pid)["scenes"][0]["narration"] == "“Ai bảo rùa thì không biết vội?” Trời đã sáng.", "saved"
    # the edit step: type a title, the check answers while typing; pick one of the director's pairs
    page.goto(f"{site}/#/p/{pid}/edit")
    page.wait_for_selector("#postPack")
    assert "Gõ tiêu đề" in page.inner_text("#postLint")
    page.fill('[data-bind="script.post_title"]', "Câu chuyện về một chú thỏ vô cùng tuyệt vời")
    page.wait_for_selector("#postLint .lint-score.no")
    assert "từ đệm" in page.inner_text("#postLint") and "chung chung" in page.inner_text("#postLint")
    assert page.evaluate("document.activeElement.dataset.bind") == "script.post_title", "typing is not interrupted by the check"
    page.click('[data-act="post-pick"] >> nth=0')
    page.wait_for_selector("#postLint .lint-score.ok")
    assert page.input_value('[data-bind="script.post_title"]') == "Rùa thắng Thỏ 2 bước chân" and page.input_value('[data-bind="script.post_thumb"]') == "ĐỪNG NGỦ"
    assert "cảnh 2" in page.inner_text("#postPack") and "Thỏ và rùa. #phimgiay" in page.input_value("#postPack textarea")
    page.set_viewport_size(dict(width=375, height=812))
    assert no_sideways_scroll(page)


def test_change_request_survives_a_slow_click_and_a_redraw(page, site, make_project):
    """Type a change request, then press the button the way a person does (press, hold a moment, release). The page used
    to redraw 60 ms after the text box lost focus: the note vanished and the click landed on nothing."""
    p = make_project(style="papercraft")
    d = pipeline.scaffold_paper(p["id"])
    (d / "scene.js").write_text("// một cảnh trống\n", encoding="utf-8")
    core.update_project(p["id"], lambda pp: pp.update(paper=dict(session="phien", built=1, report="Xong.", timing=[], rendered=None, pending=[])))
    sent = []
    job = dict(id="j_gia", project=p["id"], kind="build", label="Dựng cảnh giấy", status="running", progress=0.1, message="Đang sửa", error=None,
               started=time.time(), ended=None, lines=0, log=[])

    def build(route):                                   # never the real builder: that would spend the user's Claude quota
        sent.append(json.loads(route.request.post_data))
        route.fulfill(status=200, content_type="application/json", body=json.dumps(job))
    page.route("**/paper/build", build)
    page.route("**/api/jobs/j_gia*", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(job)))
    page.goto(f"{site}/#/p/{p['id']}/visual")
    page.wait_for_selector("textarea#buildNote")
    page.click("textarea#buildNote")
    page.keyboard.type("đáy thuyền phải kín")
    page.hover('[data-act="paper-revise"]')             # waits until the page has stopped moving, then points at the button
    page.mouse.down()
    page.wait_for_timeout(350)                          # an unhurried finger
    page.mouse.up()
    page.wait_for_function("document.querySelector('[data-act=\"paper-revise\"]').disabled")
    assert sent == [dict(note="đáy thuyền phải kín")], "the request reached the server with the words that were typed"
    assert page.input_value("textarea#buildNote") == "", "sent, so the box is cleared"
    assert "Đã gửi yêu cầu" in page.inner_text(".toast")
    # a note that is typed and then left alone survives the redraw as well
    job.update(status="done", ended=time.time())
    page.wait_for_function("!document.querySelector('[data-act=\"paper-revise\"]').disabled")
    page.click("textarea#buildNote")
    page.keyboard.type("thêm mưa")
    page.click("h2")
    page.wait_for_timeout(400)
    assert page.input_value("textarea#buildNote") == "thêm mưa"
    page.click('[data-act="paper-revise"]')
    page.wait_for_function("document.querySelector('textarea#buildNote').value === ''")
    assert sent[-1] == dict(note="thêm mưa")
    # the script step's note to the director is kept the same way
    page.goto(f"{site}/#/p/{p['id']}/script")
    page.wait_for_selector("#scriptNote")
    page.click("#scriptNote")
    page.keyboard.type("kết có hậu")
    page.click("h2")
    page.wait_for_timeout(400)
    assert page.input_value("#scriptNote") == "kết có hậu"


def test_one_button_runs_every_step_and_edits_show_what_is_out_of_date(page, site, make_project):
    """A finished film; then the owner edits scene 2's picture. The rail marks the picture and the film out of date,
    lists what one click would redo, the paper step names scene 2 and offers to catch up, and the button starts the run."""
    from test_sync import built
    p = built(make_project)
    page.goto(f"{site}/#/p/{p['id']}/visual")
    page.wait_for_selector(".auto")
    assert "Bốn bước đã khớp nhau" in page.inner_text(".auto")
    assert page.locator(".steps a.done").count() == 4
    core.update_project(p["id"], lambda pp: pp["scenes"][1].update(visual="Thỏ đứng trên đồi, gió thổi tung khăn đỏ."))
    page.reload()
    page.wait_for_selector('[data-act="auto"]')
    rail = page.inner_text(".rail")
    assert "Cập nhật cảnh giấy theo kịch bản mới (1 cảnh)" in rail and "Render các cảnh" in rail and "Ghép lại phim" in rail
    assert page.locator(".steps a.stale").count() == 2, "the picture and the film"
    assert "cần cập nhật" in page.inner_text('.steps a[href$="/visual"]') and "bản cũ" in page.inner_text('.steps a[href$="/edit"]')
    note = page.inner_text(".note.sync")
    assert "đổi nội dung cảnh 2" in note and page.locator('[data-act="paper-sync"]').count() == 1
    sent = []
    job = dict(id="j_auto", project=p["id"], kind="auto", label="Làm tự động", status="running", progress=0.3, message="Render…", error=None,
               started=time.time(), ended=None, lines=0, log=[], stage="render")
    page.route("**/api/projects/*/auto", lambda r: (sent.append(json.loads(r.request.post_data or "{}")),
                                                    r.fulfill(status=200, content_type="application/json", body=json.dumps(job))))
    page.route("**/api/jobs/j_auto*", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(job)))
    page.click('[data-act="auto"]')
    page.wait_for_selector(".auto .run")
    assert sent == [{}] and "render các cảnh" in page.inner_text(".auto")
    assert page.locator('[data-act="paper-render"]').first.is_disabled(), "the step being run shows as running"
    page.click('[data-act="paper-revise"]', force=True)
    assert "Đang làm tự động" in page.inner_text("#toasts"), "nothing else starts while the run works"
    # the film step says the film is old and points at the button
    page.goto(f"{site}/#/p/{p['id']}/edit")
    page.wait_for_selector(".note.sync")
    assert "Phim đang là bản cũ" in page.inner_text(".note.sync")
