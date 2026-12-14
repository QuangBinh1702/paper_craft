"""The "director": an LLM that proposes ideas, writes the script and (through Claude Code) builds the paper world.

Providers: `claude` = the Claude Code CLI already signed in on this machine (what the guide uses), `api` = any
OpenAI-compatible endpoint with a free tier (Groq, Gemini, OpenRouter...), `manual` = no LLM, templates only.
"""
from pathlib import Path
import json, re, random
import httpx
from .core import DATA, SKILL, FORMATS, get_settings, which, proc_env, PY, pdir
import subprocess

NEUTRAL = DATA / "_director"
NEUTRAL.mkdir(parents=True, exist_ok=True)
CLAUDE_BASE = ["-p", "--setting-sources", "project,local", "--strict-mcp-config"]

STYLE_NAME = {"papercraft": "Papercraft (cảnh giấy pop-up 3D dựng bằng code)", "giaybo": "Giấy bồi vẽ tay (ảnh AI chất giấy bồi mềm)"}


def claude_path():
    return which("claude")


def extract_json(text):
    """The first JSON object or array in an LLM answer (fenced or bare)."""
    m = re.search(r"```(?:json)?\s*([\[{].*?)```", text, re.S)
    cand = m.group(1) if m else text
    start = min([i for i in (cand.find("{"), cand.find("[")) if i >= 0], default=-1)
    if start < 0:
        raise ValueError("Đạo diễn không trả về JSON.")
    dec = json.JSONDecoder()
    obj, _ = dec.raw_decode(cand[start:])
    return obj


def ask(prompt, system=None, timeout=240):
    """One text answer from the configured director."""
    s = get_settings()
    if s["director"] == "claude":
        exe = claude_path()
        if not exe:
            raise RuntimeError("Không tìm thấy Claude Code trên máy. Cài Claude Code hoặc chọn API miễn phí trong Cài đặt.")
        cmd = [exe, *CLAUDE_BASE, "--output-format", "json", "--no-session-persistence", "--tools", ""]
        if s["claude_model"]:
            cmd += ["--model", s["claude_model"]]
        if system:
            cmd += ["--system-prompt", system]
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           cwd=str(NEUTRAL), env=proc_env(), timeout=timeout)
        try:
            j = json.loads(r.stdout)
        except ValueError:
            raise RuntimeError("Claude Code không phản hồi: " + (r.stderr or r.stdout)[-400:])
        if j.get("is_error"):
            raise RuntimeError("Claude Code báo lỗi: " + str(j.get("result"))[:400])
        return j.get("result") or ""
    if s["director"] == "api":
        if not s["api_key"]:
            raise RuntimeError("Chưa nhập API key trong Cài đặt.")
        model = s["api_model"] or pick_model(s)
        msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        with httpx.Client(timeout=timeout) as c:
            r = c.post(s["api_base"].rstrip("/") + "/chat/completions", headers={"Authorization": "Bearer " + s["api_key"]},
                       json={"model": model, "messages": msgs, "temperature": 0.9})
        if r.status_code >= 400:
            raise RuntimeError(f"API trả lỗi {r.status_code}: {r.text[:300]}")
        return r.json()["choices"][0]["message"]["content"]
    raise RuntimeError("manual")


def list_models(s=None):
    s = s or get_settings()
    with httpx.Client(timeout=20) as c:
        r = c.get(s["api_base"].rstrip("/") + "/models", headers={"Authorization": "Bearer " + s["api_key"]})
    if r.status_code >= 400:
        raise RuntimeError(f"API trả lỗi {r.status_code}: {r.text[:200]}")
    data = r.json().get("data") or r.json().get("models") or []
    return sorted({(m.get("id") or m.get("name") or "").replace("models/", "") for m in data} - {""})


def pick_model(s):
    names = list_models(s)
    for want in ("llama-3.3-70b", "gemini-2.5-flash", "gemini-flash", "70b", "flash", "gpt-4o-mini"):
        for n in names:
            if want in n and "whisper" not in n and "guard" not in n and "tts" not in n:
                return n
    if not names:
        raise RuntimeError("API không liệt kê được mô hình nào; hãy nhập tên mô hình trong Cài đặt.")
    return names[0]


# ---------------------------------------------------------------- ideas
SYSTEM = ("Bạn là đạo diễn kiêm biên kịch phim hoạt hình ngắn tiếng Việt cho TikTok, Reels và Shorts. "
          "Bạn kể chuyện có cốt truyện rõ ràng, giàu hình ảnh, có chiều sâu cảm xúc, phù hợp mọi lứa tuổi. "
          "Chỉ trả về JSON hợp lệ, không giải thích thêm.")

TONES = {
    "sausac": ("Sâu lắng", "sâu lắng, giàu suy ngẫm; thông điệp hiện ra qua hành động và hình ảnh, không giảng giải; kết có dư âm"),
    "camdong": ("Cảm động", "ấm áp, chạm tới cảm xúc; một mối quan hệ được thử thách rồi gắn bó hơn"),
    "hai": ("Hài hước", "hài hước, duyên dáng; tình huống trớ trêu leo thang và một cú lật bất ngờ ở cuối"),
    "phieuluu": ("Phiêu lưu", "phiêu lưu, hồi hộp; mỗi cảnh một hiểm nguy lớn hơn, nhân vật phải trả giá để đi tiếp"),
    "kienthuc": ("Kiến thức", "giải thích một kiến thức thú vị qua hành trình của một nhân vật tò mò; chính xác, dễ hiểu, không khô khan"),
}
WORDS_PER_SEC = 4.5   # VieNeu's reading pace for Vietnamese with a breath between sentences, measured on three finished films (4.47-4.57)
MAX_SCENES = 30

FOLK = ["Sự tích cây khế", "Thỏ và rùa", "Cáo mượn oai hùm", "Ếch ngồi đáy giếng", "Sự tích trầu cau", "Quạ và cáo",
        "Kiến và ve sầu", "Sự tích con rồng cháu tiên", "Cậu bé chăn cừu", "Chú mèo đi hia", "Sự tích bánh chưng bánh giầy",
        "Con cáo và chùm nho", "Sư tử và chuột nhắt", "Cây tre trăm đốt", "Thánh Gióng"]
ANGLES = [("Nếu {t} là một câu chuyện cổ tích", "Kể lại {t} bằng các con vật giấy trong một khu rừng nhỏ, có mở đầu, thử thách và bài học."),
          ("{t} qua mắt một nhân vật nhỏ bé", "Một nhân vật giấy tò mò đi tìm hiểu vì sao {t} đang được nhắc tới, gặp trở ngại, rồi tự rút ra điều mình cần."),
          ("Ngày xưa có một… {t}", "Biến {t} thành truyện ngụ ngôn: một nhân vật nhỏ bé, một mong ước, một cú ngoặt, một câu kết đáng nhớ."),
          ("Điều ít ai biết về {t}", "Ba sự thật thú vị về {t}, mỗi sự thật là một cảnh giấy bật lên, kết bằng câu hỏi mời bình luận.")]


def plan(duration):
    """How many scenes and words a film of this length needs."""
    duration = max(15, min(240, int(duration or 60)))
    n = max(3, min(22, round(duration / 9)))
    words = int(max(8, duration - 0.85 * n) * WORDS_PER_SEC)   # each scene adds a breath before and after
    return duration, n, words


def ideas(topic, style, note="", duration=60, tone="sausac"):
    topic = (topic or "").strip()
    s = get_settings()
    duration, n, _ = plan(duration)
    if s["director"] != "manual":
        prompt = f"""Đề xuất 5 ý tưởng phim hoạt hình ngắn (khoảng {duration} giây, dạng {STYLE_NAME.get(style, style)}).
{('Xu hướng / chủ đề đang hot cần bám: ' + topic) if topic else 'Chủ đề tự do, ưu tiên cổ tích, ngụ ngôn, kiến thức thú vị.'}
{('Ghi chú của người làm phim: ' + note) if note else ''}
Giọng kể mong muốn: {TONES.get(tone, TONES['sausac'])[1]}.
Yêu cầu:
- Mỗi ý tưởng là một CÂU CHUYỆN có nhân vật chính muốn một điều, gặp trở ngại, phải lựa chọn và thay đổi; kể được bằng khoảng {n} cảnh
  với ít nhân vật (con vật hoặc đồ vật). Năm ý tưởng khác hẳn nhau về góc nhìn.
- Không dùng người thật, nhãn hiệu hay nhân vật có bản quyền. Nếu xu hướng là tin thời sự nhạy cảm (tai nạn, chính trị, người nổi tiếng)
  thì chỉ mượn chủ đề chung, không nhắc tên riêng.
Trả về JSON: [{{"title": "tên phim ngắn gọn", "hook": "câu mở đầu 3 giây gây tò mò (dưới 12 từ)", "logline": "tóm tắt 2 câu: ai muốn gì, điều gì cản, cái giá là gì", "why": "vì sao hợp xu hướng (1 câu)"}}]"""
        try:
            got = extract_json(ask(prompt, SYSTEM))
            got = got if isinstance(got, list) else got.get("ideas", [])
            out = [dict(title=str(i.get("title", ""))[:120], hook=str(i.get("hook", "")), logline=str(i.get("logline", "")),
                        why=str(i.get("why", ""))) for i in got if isinstance(i, dict) and i.get("title")]
            if out:
                return dict(ideas=out, by=s["director"])
        except Exception as e:   # fall back to templates, but say why
            return dict(ideas=template_ideas(topic), by="manual", warning=str(e)[:300])
    return dict(ideas=template_ideas(topic), by="manual")


def template_ideas(topic):
    rnd = random.Random(topic or None)
    if topic:
        return [dict(title=a.format(t=topic), hook=f"Bạn có biết vì sao ai cũng nhắc tới {topic}?", logline=b.format(t=topic),
                     why="Bám từ khoá đang được tìm kiếm") for a, b in ANGLES]
    return [dict(title=t, hook="Ngày xửa ngày xưa, trong một khu rừng giấy…", logline=f"Kể lại truyện «{t}» trong 5 cảnh giấy, giữ bài học gốc.",
                 why="Truyện dân gian quen thuộc, dễ được xem hết") for t in rnd.sample(FOLK, 5)]


# ---------------------------------------------------------------- script
STORY_RULES = """Nguyên tắc kể chuyện (bắt buộc):
- Nhân vật chính có MỘT mong muốn cụ thể và một điểm yếu hoặc nỗi sợ. Người xem phải biết nó muốn gì trong 2 cảnh đầu.
- Trở ngại leo thang: mỗi lần thử, cái giá lớn hơn lần trước. Không có may mắn từ trên trời rơi xuống.
- Bước ngoặt đến từ một LỰA CHỌN khó của nhân vật (bỏ một thứ để được một thứ), và lựa chọn đó cho thấy nó đã thay đổi.
- Cao trào trả lời câu hỏi đặt ra ở mở đầu. Kết bằng một hình ảnh lặp lại từ đầu phim nhưng mang nghĩa mới (cài cắm rồi thu hoạch).
- Phim phải có CÁI KẾT trọn vẹn, không kết lửng: sau cao trào, người xem thấy rõ nhân vật được gì hoặc mất gì (hậu quả nhìn thấy được),
  thấy nó khác đầu phim thế nào, rồi mới tới hình ảnh dư âm. Người chỉ xem riêng cảnh cuối vẫn hiểu chuyện đã kết thúc ra sao.
- Thông điệp hiện ra qua hành động và hình ảnh. Cấm các câu kiểu "bài học rút ra là", "câu chuyện dạy ta rằng".
- Chi tiết cụ thể, có giác quan (âm thanh, mùi, ánh sáng, độ lạnh), tránh từ chung chung như "rất đẹp", "vô cùng buồn"."""

NARRATION_RULES = """Lời kể:
- Câu ngắn dài xen kẽ, dễ đọc thành tiếng; có thể chen MỘT câu thoại ngắn của nhân vật trong ngoặc kép ở vài cảnh.
- Không ký hiệu, không emoji, không chữ viết tắt, số viết bằng chữ. Không lặp lại bằng lời điều hình ảnh đã cho thấy; lời kể thêm
  điều hình ảnh không nói được (suy nghĩ, ký ức, điều sắp xảy ra)."""


HOOK_RULES = """Câu mở phim (ba giây đầu quyết định người xem có ở lại không):
- Viết NĂM câu mở khác hẳn nhau cho cảnh 1 vào "hooks", mỗi câu một kiểu: một câu thoại của nhân vật, một nghịch lý,
  một hình ảnh cụ thể lạ mắt, một câu hỏi người xem muốn biết đáp án, điều nhân vật sắp mất.
- Mỗi câu 6-14 từ, mở ra một câu hỏi mà CHƯA trả lời, có một chi tiết cụ thể (một vật, một cái tên, một con số viết bằng chữ)
  thay cho tính từ chung chung. Không chào hỏi, không "hôm nay", không "các bạn", không tự giải thích bằng "bởi vì".
- Chọn câu mạnh nhất, ghi vị trí của nó (0-4) vào "hook_pick", và lời kể cảnh 1 phải BẮT ĐẦU bằng đúng nguyên văn câu đó."""

CINEMA_RULES = """Ngôn ngữ điện ảnh (viết vào "visual" và "motion" như một đạo diễn hình ảnh):
- Mỗi cảnh ghi rõ CỠ CẢNH (toàn cảnh thiết lập, toàn, trung, cận trung, cận, đặc tả), GÓC MÁY (cao nhìn xuống, ngang tầm mắt nhân vật, thấp nhìn lên)
  và MỘT chuyển động máy có lý do (đẩy vào khi nhân vật nhận ra điều gì, kéo ra khi cô đơn hoặc kết, chạy song song khi lên đường,
  hạ cần cẩu khi mở phim, nâng cần cẩu khi khép phim, đi vòng khi nhân vật quyết định).
- Cỡ cảnh tiến dần từ xa vào gần; dành cảnh CẬN đầu tiên cho bước ngoặt cảm xúc (khoảng 60-75% thời lượng), sau đó lùi ra toàn một lần
  cho thấy thế giới đã đổi khác. Hai cảnh liền nhau về cùng nhân vật phải khác cỡ cảnh hoặc khác hướng máy rõ ràng.
- Ít nhất hai cảnh ngang tầm mắt hoặc góc thấp (để người xem đứng cùng nhân vật, hoặc thấy nó mạnh mẽ), còn lại là góc cao kiểu sa bàn.
- Ánh sáng có nguồn thật trong thế giới (cửa sổ, đèn đường, đèn lồng, trăng, đèn pha) và đổi theo câu chuyện: ấm đối lập lạnh,
  tương phản mạnh ở lúc tối tăm nhất, một ngọn đèn bật sáng ở bước ngoặt. Ban đêm trăng chiếu từ phía sau thành viền sáng;
  mưa chỉ hiện rõ khi có đèn ở phía sau.
- Có tiền cảnh, trung cảnh, hậu cảnh; khung trong khung (cửa sổ, ô cửa) khi hợp. Mỗi hồi một tông màu chủ đạo, giữ lại một màu
  (thường là màu của "nhà" hoặc của vật quan trọng) cho tới đúng lúc của nó.
- Hình ảnh mở phim và hình ảnh khép phim là một cặp: cùng nơi hoặc cùng bố cục, nhưng câu chuyện đã đổi nó."""

GREETING = ("xin chào", "chào các bạn", "chào mừng", "hôm nay", "các bạn", "video này", "trong video", "đăng ký kênh")
VAGUE = ("tuyệt vời", "kinh ngạc", "khó tin", "không thể tin", "cực kỳ", "vô cùng", "siêu ", "đỉnh cao", "hay nhất", "gây sốc",
         "sốc", "bất ngờ", "rơi nước mắt", "phải xem", "thần kỳ", "kỳ diệu")
CLOSED = ("bởi vì", "là vì", "vì thế", "cho nên", "nghĩa là")


def _has(text, phrases):
    t = " " + re.sub(r"\s+", " ", text.lower()) + " "
    return [x.strip() for x in phrases if re.search(r"(?<![\w])" + re.escape(x.strip()) + r"(?![\w])", t)]


def lint_hook(text):
    """Plain checks on an opening line. A rule of thumb for a second look, not a prediction of how the film will do."""
    n = len(text.split())
    notes = []
    if n < 5:
        notes.append(f"chỉ {n} từ: chưa đủ để gợi ra một câu hỏi")
    elif n > 16:
        notes.append(f"{n} từ: dài hơn ba giây đọc, nên cắt còn dưới 15 từ")
    g = _has(text, GREETING)
    if g:
        notes.append(f"mở bằng lời chào hoặc giới thiệu ({', '.join(g)})")
    v = _has(text, VAGUE)
    if v:
        notes.append(f"từ chung chung ({', '.join(v)}): thay bằng một vật, một cái tên hoặc một con số")
    c = _has(text, CLOSED)
    if c:
        notes.append(f"tự trả lời luôn ({', '.join(c)}): bỏ nửa câu giải thích để người xem còn tò mò")
    return dict(text=text, words=n, notes=notes)


# ---------------------------------------------------------------- posting pack: title and thumbnail text as one pair
T_DESKTOP, T_MOBILE, T_HARD = 60, 40, 100
STOP = set("và của là một những các cho với trong khi thì mà ở đã sẽ có này đó về cái con tôi bạn ta nó anh chị em ông bà "
           "rồi cũng như để từ ra vào lên xuống được bị không chưa phim video câu chuyện".split())
FILLER_START = {"đây", "là", "câu", "chuyện", "về", "một", "những", "các", "phim", "video", "hoạt", "hình", "ngắn", "của", "kể"}


def _tokens(t):
    return [w for w in re.findall(r"[\w']+", t.lower()) if w]


def lint_title(title, thumb="", names=()):
    """Is this title + thumbnail text a pair worth posting? Where platforms cut it, whether it says something concrete,
    and whether the thumbnail wastes its three words repeating the title."""
    t = (title or "").strip()
    th = (thumb or "").strip()
    n = len(t)
    issues, good = [], []
    if not t:
        return dict(title=t, thumb=th, chars=0, score=0, issues=[["empty", "chưa có tiêu đề"]], good=[])
    if n > T_HARD:
        issues.append(["length", f"{n} ký tự: YouTube chỉ nhận tối đa {T_HARD}"])
    elif n > T_DESKTOP:
        issues.append(["length", f"{n} ký tự: kết quả tìm kiếm trên máy tính cắt ở khoảng {T_DESKTOP}"])
    else:
        good.append(f"{n} ký tự, nằm gọn trong {T_DESKTOP} ký tự")
    if T_MOBILE < n <= T_HARD:
        head = t[:T_MOBILE].rsplit(" ", 1)[0]
        issues.append(["mobile", f"trên điện thoại chỉ hiện khoảng “{head}…”: xem ý chính có còn không"])
    caps = [w for w in t.split() if len(w) > 1 and w.isupper()]     # Vietnamese words are short: BỐ and CÓ shout too
    if len(caps) > 2:
        issues.append(["shouting", f"{len(caps)} từ VIẾT HOA: quá hai từ là trông như rác"])
    v = _has(t, VAGUE)
    if v:
        issues.append(["vague", f"từ chung chung ({', '.join(v)}): thay bằng một vật, một cái tên hoặc một con số"])
    ws = t.split()
    capital = [w for w in ws[1:] if w[:1].isupper() and not (len(w) > 1 and w.isupper())]
    named = bool(capital) and len(capital) < max(2, len(ws) * 0.6)     # a Title Cased Line names nothing in particular
    cast = [nm for nm in names if len(nm) > 1 and re.search(r"(?<!\w)" + re.escape(nm) + r"(?!\w)", t)]   # a title may open on the name
    if re.search(r"\d", t):
        good.append("có con số cụ thể")
    elif cast or named:
        good.append(f"có tên riêng ({', '.join(cast or capital[:2])})")
    else:
        issues.append(["concrete", "chưa có con số hay tên riêng: đây là cách sửa hiệu quả nhất"])
    if t.endswith("?"):
        good.append("tiêu đề là một câu hỏi mở")
    if all(w in FILLER_START for w in _tokens(t)[:3]):
        issues.append(["front", "ba từ đầu chỉ là từ đệm: đưa nhân vật hoặc sự việc lên trước"])
    if th:
        shared = (set(_tokens(t)) - STOP) & (set(_tokens(th)) - STOP)
        if shared:
            issues.append(["duplicate", f"chữ ảnh bìa lặp lại tiêu đề ở “{', '.join(sorted(shared))}”: ảnh bìa nên nói điều tiêu đề chưa nói"])
        else:
            good.append("ảnh bìa và tiêu đề dùng từ khác nhau")
        if len(th.split()) > 3:
            issues.append(["thumb", f"{len(th.split())} từ trên ảnh bìa: quá ba từ là không đọc kịp ở cỡ nhỏ"])
    else:
        issues.append(["thumb", "chưa có chữ cho ảnh bìa (tối đa ba từ)"])
    # every open issue costs points and a good sign wins a little back, so only a pair with nothing left to fix reads 100
    score = max(0, min(100 if not issues else 96, 100 - sum(7 if k == "mobile" else 14 for k, _ in issues) + 2 * len(good)))
    return dict(title=t, thumb=th, chars=n, score=score, issues=issues, good=good)


def cast_names(sc):
    """The characters' names, and each capitalised word of them: 'Bác Nâu' is also named by 'Nâu'."""
    out = []
    for c in (sc or {}).get("characters") or []:
        nm = str(c.get("name", "")).strip()
        for x in [nm, *[w for w in nm.split() if w[:1].isupper() and w.lower() not in ("bác", "chú", "cô", "bé", "ông", "bà", "anh", "chị", "em", "cụ")]]:
            if x and x not in out:
                out.append(x)
    return out


def package(p):
    """Ten title + thumbnail pairs from the director, linted here; the best three go back, the first one is proposed."""
    sc = p.get("script") or {}
    if not p.get("scenes"):
        raise RuntimeError("Chưa có kịch bản để đặt tiêu đề.")
    story = "\n".join(f"{s['id']} [{s.get('beat', '')}]: {s.get('narration', '')}" for s in p["scenes"])
    prompt = f"""Đặt tiêu đề và chữ trên ảnh bìa để đăng một phim hoạt hình ngắn lên YouTube Shorts, TikTok, Reels.
Tên phim: {sc.get('title') or p.get('title')}
Tóm tắt: {sc.get('logline', '')}
Lời kể từng cảnh:
{story}
Tiêu đề và ảnh bìa là MỘT cặp: ảnh bìa nói điều tiêu đề chưa nói, không lặp lại từ nào của tiêu đề.
Quy tắc:
- Viết MƯỜI cặp khác hẳn nhau về góc nhìn (một câu thoại, một nghịch lý, một câu hỏi, một chi tiết lạ, điều nhân vật sắp mất...).
- Tiêu đề: tối đa {T_DESKTOP} ký tự, ý chính nằm trong {T_MOBILE} ký tự đầu, viết hoa như câu thường (chỉ viết hoa chữ đầu và tên riêng).
  Có một con số viết bằng chữ số hoặc một tên riêng của nhân vật. Mở bằng nhân vật hoặc sự việc, không mở bằng "Câu chuyện về", "Phim về".
  Không dùng từ sáo rỗng (tuyệt vời, kinh ngạc, khó tin, sốc, bất ngờ, phải xem), không quá hai từ viết hoa toàn bộ, không hashtag.
- Chữ ảnh bìa: 2-3 từ, đọc được trong nửa giây.
- Chỉ dùng chi tiết có thật trong phim; không bịa con số, không hứa điều phim không có.
- "scene" là mã cảnh có khung hình hợp làm ảnh bìa nhất (khuôn mặt hoặc vật chính to, rõ).
Trả về JSON: [{{"title": "...", "thumb": "...", "scene": "s01"}}]"""
    data = extract_json(ask(prompt, SYSTEM, timeout=300))
    rows = data if isinstance(data, list) else (data or {}).get("titles") or (data or {}).get("pairs") or []
    ids = {s["id"] for s in p["scenes"]}
    out, seen = [], set()
    for x in rows:
        if not isinstance(x, dict) or not str(x.get("title", "")).strip():
            continue
        title = " ".join(str(x["title"]).split())[:T_HARD + 40]
        if title.lower() in seen:
            continue
        seen.add(title.lower())
        r = lint_title(title, " ".join(str(x.get("thumb", "")).split()), cast_names(sc))
        r["scene"] = x.get("scene") if x.get("scene") in ids else None
        out.append(r)
    if not out:
        raise ValueError("Đạo diễn chưa trả về tiêu đề nào.")
    out.sort(key=lambda r: -r["score"])
    return out[:3]


def _outline(p, note, duration, n, tone):
    prompt = f"""Phác thảo CỐT TRUYỆN cho một phim hoạt hình ngắn dài khoảng {duration} giây ({n} cảnh).
Ý tưởng: {p.get('idea') or p.get('title')}
Giọng kể: {tone}.
{('Yêu cầu thêm của người làm phim: ' + note) if note else ''}
{STORY_RULES}
- Tối đa 3 nhân vật có mặt xuyên suốt, là con vật hoặc đồ vật; không người thật, nhãn hiệu, nhân vật có bản quyền, tên riêng thời sự.
- Một thế giới duy nhất; các cảnh là những góc khác nhau của thế giới đó.
Cấu trúc {n} nhịp, lần lượt: mở đầu gây tò mò, giới thiệu mong muốn, biến cố, các lần thử và thất bại leo thang,
điểm tuyệt vọng nhất, lựa chọn, cao trào, kết (hậu quả nhìn thấy được của cao trào, rồi hình ảnh dư âm; không kết lửng).
Trả về JSON:
{{"title": "...", "logline": "2 câu", "theme": "thông điệp trong 1 câu, không giáo điều",
  "question": "câu hỏi kịch tính người xem muốn biết đáp án",
  "protagonist": {{"name": "...", "want": "...", "flaw": "...", "change": "cuối phim nó khác đầu phim thế nào"}},
  "setup_payoff": "hình ảnh hoặc đồ vật được cài ở đầu và trả lại ở cuối với nghĩa mới",
  "beats": [{{"beat": "tên nhịp (ví dụ: Mở đầu, Biến cố, Thử lần một, Tuyệt vọng, Lựa chọn, Cao trào, Kết)", "what": "chuyện gì xảy ra, cụ thể", "turn": "điều gì đổi khác sau nhịp này"}}]}}"""
    data = extract_json(ask(prompt, SYSTEM, timeout=420))
    if not isinstance(data, dict) or not data.get("beats"):
        raise ValueError("Đạo diễn chưa trả về dàn ý.")
    return data


def write_script(p, note=""):
    duration, n, words = plan(p.get("duration", 60))
    giaybo = p["style"] == "giaybo"
    tone = TONES.get(p.get("tone") or "sausac", TONES["sausac"])[1]
    trig = get_settings()["lora_trigger"]
    per = max(8, round(words / n))
    outline = None
    if duration >= 50:   # a longer film earns a plotted outline first; the script is then written against it
        outline = _outline(p, note, duration, n, tone)
    extra = f""",
      "image_prompt": "prompt TIẾNG ANH cho mô hình ảnh FLUX: bắt đầu bằng '{trig}', rồi lặp lại NGUYÊN VĂN mô tả ngoại hình nhân vật theo hồ sơ (màu, trang phục), bối cảnh, ánh sáng, bố cục khung {'dọc' if p['format'] == 'reel' else 'ngang' if p['format'] == '1080p' else 'vuông'}; không có chữ",
      "motion_prompt": "prompt TIẾNG ANH ngắn mô tả chuyển động cho Wan2.2 (nhân vật làm gì, máy quay di chuyển thế nào)\"""" if giaybo else ""
    story = (f"Dàn ý đã duyệt (bám sát từng nhịp, mỗi nhịp một cảnh, có thể gộp hoặc tách một nhịp nếu cần):\n{json.dumps(outline, ensure_ascii=False, indent=1)}"
             if outline else f"Ý tưởng: {p.get('idea') or p.get('title')}\n{STORY_RULES}")
    prompt = f"""Viết kịch bản phân cảnh hoàn chỉnh cho một phim hoạt hình ngắn.
{story}
Phong cách hình: {STYLE_NAME[p['style']]}. Khung hình: {FORMATS[p['format']][2]}. Thời lượng: khoảng {duration} giây. Giọng kể: {tone}.
{('Yêu cầu thêm của người làm phim: ' + note) if note else ''}
Quy tắc:
- {n} cảnh (có thể lệch 1). Tổng lời kể khoảng {words} từ tiếng Việt, tức mỗi cảnh khoảng {per} từ ({max(1, round(per / 11))}-{max(2, round(per / 8))} câu);
  cảnh cao trào có thể dài hơn, cảnh chuyển có thể ngắn hơn.
{HOOK_RULES}
{CINEMA_RULES}
- Cảnh cuối là cái kết thật sự: lời kể nói rõ kết cục (nhân vật đã đạt được hay đánh đổi điều gì), dài ít nhất bằng một cảnh trung bình,
  và nhắc lại câu hoặc hình ảnh mở đầu với nghĩa mới. Câu cuối cùng ngắn, tự nó đủ nghĩa, không phải câu đố và không đòi người xem
  nhớ một chi tiết nhỏ mới hiểu. "visual" của cảnh cuối tả một hình ảnh khép lại: các nhân vật chính ở cùng nhau, to và rõ giữa khung,
  máy quay dừng hẳn. Câu hỏi mời bình luận (nếu có) chỉ là câu sau cùng.
{NARRATION_RULES}
- Tối đa 3 nhân vật chính, là con vật hoặc đồ vật; mô tả ngoại hình cố định (màu, trang phục, chi tiết nhận dạng) để mọi cảnh nhất quán.
- Bảng màu 6 mã hex hợp không khí câu chuyện. Một thế giới (bối cảnh) duy nhất, các cảnh là những góc khác nhau của thế giới đó.
- "beat" là tên nhịp truyện của cảnh (2-4 chữ). "visual" tả điều người xem THẤY (ai, ở đâu, làm gì, biểu cảm, thời điểm trong ngày),
  đủ cụ thể để dựng hình; "motion" tả chuyển động chính và máy quay.
Trả về JSON đúng mẫu:
{{"title": "...", "logline": "...", "theme": "thông điệp trong 1 câu", "world": "mô tả bối cảnh chung, mùa, thời tiết, ánh sáng",
  "hooks": ["năm câu mở khác nhau cho cảnh 1"], "hook_pick": 0,
  "palette": ["#rrggbb", "... 6 màu"],
  "characters": [{{"name": "...", "look": "mô tả ngoại hình cố định"}}],
  "scenes": [{{"beat": "...", "visual": "...", "narration": "lời kể sẽ được đọc lên", "motion": "..."{extra}}}],
  "caption": "mô tả đăng kèm video (1-2 câu + 3 hashtag)"}}"""
    data = extract_json(ask(prompt, SYSTEM, timeout=480))
    script, scenes = normalise_script(data, giaybo)
    if outline and not script.get("theme"):
        script["theme"] = str(outline.get("theme", "")).strip()
    got = sum(len(s["narration"].split()) for s in scenes)
    if got < words * 0.7 or got > words * 1.4:   # far off the length that was asked for: one pass to resize the narration only
        try:
            fix = extract_json(ask(f"""Kịch bản dưới đây có tổng lời kể {got} từ, trong khi cần khoảng {words} từ (phim {duration} giây).
Giữ nguyên cốt truyện, số cảnh và thứ tự cảnh. Viết lại CHỈ phần lời kể của từng cảnh để tổng đạt khoảng {words} từ,
{'thêm chi tiết giác quan, suy nghĩ của nhân vật và một vài câu thoại ngắn' if got < words else 'cô đọng, bỏ ý lặp'}.
{NARRATION_RULES}
Các cảnh: {json.dumps([dict(id=s['id'], beat=s.get('beat', ''), visual=s['visual'], narration=s['narration']) for s in scenes], ensure_ascii=False)}
Trả về JSON: [{{"id": "s01", "narration": "..."}}]""", SYSTEM, timeout=420))
            by = {str(x.get("id")): str(x.get("narration", "")).strip() for x in (fix if isinstance(fix, list) else fix.get("scenes", [])) if isinstance(x, dict)}
            for sc in scenes:
                if by.get(sc["id"]):
                    sc["narration"] = by[sc["id"]]
        except Exception:
            pass   # the first draft stands; the UI shows the real estimated length
    return script, scenes


def normalise_script(d, giaybo=False):
    if not isinstance(d, dict) or not d.get("scenes"):
        raise ValueError("Kịch bản thiếu danh sách cảnh.")
    scenes = []
    for i, s in enumerate([x for x in d["scenes"] if isinstance(x, dict)][:MAX_SCENES]):
        sc = dict(id=f"s{i + 1:02d}", beat=str(s.get("beat", "")).strip()[:40], visual=str(s.get("visual", "")).strip(),
                  narration=str(s.get("narration", "")).strip(), motion=str(s.get("motion", "")).strip())
        if giaybo:
            sc["image_prompt"] = str(s.get("image_prompt", "")).strip()
            sc["motion_prompt"] = str(s.get("motion_prompt", "")).strip()
        scenes.append(sc)
    if not scenes:
        raise ValueError("Kịch bản thiếu danh sách cảnh.")
    pal = [c for c in d.get("palette", []) if isinstance(c, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", c)][:8]
    chars = [dict(name=str(c.get("name", "")), look=str(c.get("look", ""))) for c in d.get("characters", []) if isinstance(c, dict)][:4]
    hooks = []
    for h in d.get("hooks") if isinstance(d.get("hooks"), list) else []:
        h = " ".join(str(h).split())
        if h and h not in hooks:
            hooks.append(h)
    script = dict(title=str(d.get("title", "")).strip(), logline=str(d.get("logline", "")).strip(), theme=str(d.get("theme", "")).strip(),
                  world=str(d.get("world", "")).strip(), palette=pal, characters=chars, caption=str(d.get("caption", "")).strip(),
                  hooks=hooks[:5])
    return script, scenes


# ---------------------------------------------------------------- papercraft build (Claude Code as an agent)
def passes(ids, size=4):
    """Split a long film into build passes of a few shots each: short stretches, joined later (the guide's own advice)."""
    if len(ids) <= size + 2:
        return [list(ids)]
    k = -(-len(ids) // size)
    base, extra = divmod(len(ids), k)
    out, i = [], 0
    for g in range(k):
        n = base + (1 if g < extra else 0)
        out.append(list(ids[i:i + n]))
        i += n
    return out


LESSONS_FILE = Path(__file__).with_name("lessons.md")


def lessons():
    """What earlier films got wrong and had to be rebuilt for. One line per lesson in server/lessons.md; add to it freely."""
    try:
        return "\n".join(x.rstrip() for x in LESSONS_FILE.read_text(encoding="utf-8").splitlines() if x.strip().startswith("-"))
    except OSError:
        return ""


def _stills(timing, ids):
    """Three looks at every shot: its start (sNNa), its middle (sNN, kept as the shot's still) and its end (sNNz).
    The very last frame of the film is checked too: that is the picture the film closes on."""
    out = []
    for t in timing:
        if t["id"] in ids:
            edge = min(0.6, t["dur"] * 0.12)
            end = t["to"] - (0.1 if t is timing[-1] else edge)
            out += [f"{t['id']}a:time={t['from'] + edge:.2f}", f"{t['id']}:time={(t['from'] + t['to']) / 2:.2f}", f"{t['id']}z:time={end:.2f}"]
    return " ".join(out)


def _ending(timing):
    hold = timing[-1].get("hold") or 0
    if not hold:
        return ""
    return (f"- The ending: {timing[-1]['id']} is the film's closing picture. Its story action finishes with the narration, about "
            f"{hold:.1f} s before the end ({timing[-1]['to'] - hold:.2f}s). From there the camera is at rest on a composed picture and "
            f"nothing new happens: the picture holds, calm but alive, and the edit fades it to black over the final 0.8 s.\n")


def build_brief(p, timing, groups=None):
    W, H, _ = FORMATS[p["format"]]
    sc = p["script"] or {}
    skill = str(SKILL).replace("\\", "/")
    cap = f'python "{skill}/scripts/capture.py" .'
    groups = groups or [[t["id"] for t in timing]]
    first = set(groups[0])
    shots = "\n".join(
        f"- {t['id']}: {t['from']:.2f}s -> {t['to']:.2f}s ({t['dur']:.2f}s){' [' + s['beat'] + ']' if s.get('beat') else ''}\n    SEE: {s['visual']}\n    MOVES: {s.get('motion', '')}\n    NARRATION (for mood and timing only, never drawn): {s['narration']}"
        for t, s in zip(timing, p["scenes"]))
    chars = "\n".join(f"- {c['name']}: {c['look']}" for c in sc.get("characters", [])) or "- (none: a hero-less diorama film)"
    last_first = [t for t in timing if t["id"] in first][-1]
    staged = "" if len(groups) == 1 else f"""
## This film is built in {len(groups)} passes (you are on pass 1)
A film this long is built a few shots at a time, in this same session, so every pass stays small enough to check.
- THIS PASS: design the world large enough for EVERY shot below, build every character model, and build shots
  {groups[0][0]}..{groups[0][-1]} completely.
- Do not build the later shots yet. From {last_first['to']:.2f}s to the end, hold a calm wide view of the world so the
  timeline already has its full length. You will be asked for the next shots ({'; '.join(g[0] + '..' + g[-1] for g in groups[1:])}) one pass at a time.
- Write `scene.js` so that adding a shot later means adding one clearly marked block (its cue, its camera, its action),
  not rewriting what exists.
"""
    return f"""# Brief: a papercraft pop-up FILM ({W}x{H}, 30 fps, {timing[-1]['to']:.2f} s, {len(timing)} shots)

You are the art director and builder. Work on your own from start to finish: nobody can answer questions, so make
the calls yourself and note them in your final report.

## The skill
Read `{skill}/SKILL.md` first and follow it. This is the "Film, trailer, Reel or any video" build path on the 3D
template: also read `references/motion.md` section 11 (film wiring), `references/cinematography.md` (how a director
shoots each shot), `references/formats.md`, and the minimum reading list for a 3D scene. Read other references only
when a question comes up.

## Plan it like a film first: `SHOTS.md`
Before any shot is built, write `SHOTS.md` in this folder with `cinematography.md` section 1: one block for EVERY shot
of the film (size, angle and camera height, the move and its motivation, lens and focus, composition, the key light
and what motivates it, key:fill ratio, rim, practicals, rain and haze, colour, how it cuts in and out), then the colour
and light script per act. Check it with section 10 of that file, then build to it. The script's SEE and MOVES are the
story; `SHOTS.md` is how you film it, and you may improve on the script's camera notes when the plan reads better.
Keep `SHOTS.md` true to the film: when a shot changes, change its block.

## The project folder (your working directory)
- `index.html`, `harness.js`, `lib/`, `three/`: the fixed harness and kit. Do NOT edit them.
- `scene.js`: YOURS to write (an ES module; import the kit as `papercraft/lib/...`, the harness as `./harness.js`).
- `frames/`: captures land here.
Touch nothing outside this folder. No network, no image generation, no new dependencies.
{staged}
## The story (Vietnamese; subtitles and the narrator's voice are added later in the edit)
Title: {sc.get('title') or p['title']}
Logline: {sc.get('logline', '')}
Theme (shown through what happens, never written on screen): {sc.get('theme', '')}
World: {sc.get('world', '')}
Palette to derive from (roles are yours to assign): {', '.join(sc.get('palette', [])) or 'derive from the world'}
Characters (the same paper model in every shot, built once as a reusable function):
{chars}

## Shots (the cut times are fixed: the narration is already recorded to them)
{shots}

## Requirements
- One world, one `scene.js`. `createHarness({{ autoOpen: false, roam: true, ... }})`, rises on `H.cue`, the camera on
  `H.setCameraController`, cuts exactly at the shot boundaries above, `checkContinuity` with those `cuts`.
- Only the first shot rises from the flat page; later shots open already risen and alive. One committed camera move
  per shot. Several things move in every frame (the characters' action for that shot, plus the world's own life).
- Shoot it like a film (`cinematography.md`): shot sizes step in and the first close-up comes at the turn; at least
  two eye-level or low shots, each with the top of the frame closed by flats, eaves or a canopy; every light has a
  source in the world, the key:fill ratio and the saturation follow the story; at night the moon is a rim from behind,
  rain is lit from behind, wet ground is printed streaks of the lamp colours; foreground, subject and background in
  every shot, the subject the brightest and sharpest spot, its eyes with a catchlight; the first and last pictures rhyme.
- The story must read without the narration: each shot shows its beat through what the characters DO and how the
  light and weather change. A character's feeling shows in its pose and face (swap a face card, tilt, shrink, hop).
- Draw NO text, letters or numbers anywhere. In this {W}x{H} frame keep the main subject clear of the bottom 24 %
  (subtitles go there) and inside the platform safe area.
- No music renderer (`H.setMusicRenderer` stays unset). Paper sounds logged by the harness are welcome.
- Deterministic: seed every random choice; motion comes from the fixed clock.
{_ending(timing)}
## Lessons from earlier films (each of these cost a rebuild: hold every shot against them)
{lessons()}

## Check your work (python on PATH already has Playwright, numpy, Pillow)
- Stills at the delivery size: the start (`a`), middle and end (`z`) of every shot{' of this pass' if len(groups) > 1 else ''}:
  `{cap} {_stills(timing, first)} --size {W}x{H}`
  Then LOOK at each PNG in `frames/` with the Read tool. capture.py exits non-zero on a page error: fix it first.
  The start and end stills are where a blocked lens, a hidden face or a weak closing picture shows up.
- Also save the poster: `{cap} poster:time={(timing[0]['from'] + timing[0]['to']) / 2 + 0.6:.2f} --size {W}x{H}`
- Hold each still against its `SHOTS.md` block: is it the size, angle, light and composition you planned?
- Fix the three worst problems you see, capture again, and stop after at most two review rounds. A finished, working
  film that reads clearly matters more than the last 10 % of polish: get to the first full frame quickly.

## Finish
Reply in Vietnamese, 4-6 short lines: the world you built, what each shot {'of this pass ' if len(groups) > 1 else ''}shows, and what you could not verify.
"""


def pass_prompt(p, timing, ids, k, n):
    """The next few shots of a long film, added to the same scene.js in the same session."""
    W, H, _ = FORMATS[p["format"]]
    skill = str(SKILL).replace("\\", "/")
    cuts = ", ".join(f"{t['id']} {t['from']:.2f}-{t['to']:.2f}s" for t in timing if t["id"] in ids)
    last = k == n
    return f"""Pass {k} of {n}. Build shots {ids[0]}..{ids[-1]} into the same `scene.js` now ({cuts}; cut times unchanged).
Their SEE / MOVES / NARRATION are in BRIEF.md; film them as their blocks in `SHOTS.md` say. Reuse the world and the character functions; add what these shots need
(new corners of the world, props, light and weather changes) without changing how the earlier shots look.
{('After the last shot the film ends: no wide hold is needed any more. ' + _ending(timing).lstrip('- ').strip()) if last else 'Keep holding a calm wide view from the end of ' + ids[-1] + ' to the end of the timeline; the next pass fills it.'}
Check: `python "{skill}/scripts/capture.py" . {_stills(timing, set(ids))} --size {W}x{H}`, LOOK at each new PNG, fix the worst
problems against the "Lessons" list in BRIEF.md, one review round. Also make sure an earlier shot still renders: `python "{skill}/scripts/capture.py" . {_stills(timing, {timing[0]['id']})} --size {W}x{H}`.
{'Then reply in Vietnamese, 5-8 short lines: the world, what each part of the film shows, and what you could not verify.' if last else 'Then reply in Vietnamese in 2-3 lines: what these shots show and anything unfinished.'}"""


def revision_prompt(note, timing, p):
    W, H, _ = FORMATS[p["format"]]
    skill = str(SKILL).replace("\\", "/")
    return f"""Người duyệt phim đã xem bản dựng và yêu cầu chỉnh sửa như sau:

{note}

Hãy sửa `scene.js` theo yêu cầu (giữ nguyên các mốc cắt cảnh: {', '.join(f"{t['id']} {t['from']:.2f}-{t['to']:.2f}s" for t in timing)}),
chụp lại các khung liên quan bằng `python "{skill}/scripts/capture.py" . <id>:time=<giây> --size {W}x{H}` (với mỗi cảnh đã sửa:
một ảnh ngay sau đầu cảnh, một ảnh giữa cảnh, một ảnh sát cuối cảnh), tự xem lại ảnh và đối chiếu từng cảnh đã sửa với danh sách dưới đây và với khối của cảnh đó trong `SHOTS.md` (nếu có; sửa khối đó cho khớp),
rồi trả lời bằng tiếng Việt 3-5 dòng: đã đổi gì và còn gì chưa kiểm tra được.

Lessons from earlier films (do not reintroduce any of these):
{_ending(timing)}{lessons()}"""


def run_builder(job, p, prompt, resume=None, span=(0.03, 0.95)):
    """Run Claude Code headless in the paper project; stream what it does into the job log. Returns (text, session id)."""
    exe = claude_path()
    if not exe:
        raise RuntimeError("Phong cách Papercraft cần Claude Code trên máy để dựng cảnh (không tìm thấy lệnh `claude`).")
    s = get_settings()
    cwd = pdir(p["id"]) / "paper"
    cmd = [exe, *CLAUDE_BASE, "--output-format", "stream-json", "--verbose", "--permission-mode", "acceptEdits",
           "--add-dir", str(SKILL), "--allowedTools", "Read", "Write", "Edit", "Glob", "Grep", "Bash(python *)", "Bash(python.exe *)"]
    if s["claude_build_model"]:
        cmd += ["--model", s["claude_build_model"]]
    if resume:
        cmd += ["--resume", resume]
    state = dict(text="", session=resume, err=None, turns=0)

    def on_line(line):
        try:
            ev = json.loads(line)
        except ValueError:
            if line.strip():
                job.say(line[:300])
            return
        t = ev.get("type")
        if t == "system" and ev.get("session_id"):
            state["session"] = ev["session_id"]
        elif t == "assistant":
            for b in ev.get("message", {}).get("content", []):
                if b.get("type") == "text" and b.get("text", "").strip():
                    job.say("Đạo diễn: " + " ".join(b["text"].split())[:280])
                elif b.get("type") == "tool_use":
                    state["turns"] += 1
                    inp = b.get("input", {})
                    what = inp.get("file_path") or inp.get("command") or inp.get("pattern") or ""
                    done = 1 - 0.5 ** (state["turns"] / 45)   # no fixed count of steps: approach the end of this span, never reach it
                    job.say(f"[{b.get('name')}] {str(what).replace(str(SKILL), 'skill')[:200]}", span[0] + (span[1] - span[0]) * done)
        elif t == "result":
            state["text"] = ev.get("result") or ""
            state["session"] = ev.get("session_id") or state["session"]
            if ev.get("is_error"):
                state["err"] = state["text"] or ev.get("subtype") or "lỗi không rõ"

    code, _ = job.run(cmd, cwd=cwd, stdin_text=prompt, on_line=on_line, timeout=100 * 60)
    if state["err"] or (code != 0 and not state["text"]):
        raise RuntimeError("Claude Code dừng giữa chừng: " + str(state["err"] or f"mã thoát {code}")[:400])
    return state["text"], state["session"]
