"""Free trend sources, no key needed (YouTube is optional and uses the user's own free API key)."""
import datetime, re, time, xml.etree.ElementTree as ET
import json
import urllib.request

import httpx
from .core import get_settings

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"}
_cache = {}
TTL = 600

GEOS = {"VN": "Việt Nam", "US": "Mỹ", "JP": "Nhật Bản", "KR": "Hàn Quốc", "TH": "Thái Lan", "ID": "Indonesia", "GB": "Anh"}
# pages that top Wikipedia every day and say nothing about a trend
WIKI_SKIP = re.compile(r"^(Trang_Chính|Main_Page|Đặc_biệt:|Special:|Wikipedia:|Thể_loại:|Tập_tin:|Cổng_thông_tin:|Portal:|File:|Help:)|"
                       r"(XVideos|XNXX|XXX|Pornhub|Tình_dục|dâm|Sex|Porn|Hentai|xHamster|Onlyfans|âm_hộ|âm_đạo|dương_vật|khỏa_thân|loạn_luân|làm_tình|liếm|"
                       r"phim_người_lớn|JAV|cực_khoái|xuất_tinh|bao_cao_su|thần_tượng_áo_tắm|giao_phối|xuân_cung|giết_người|phân_xác|thảm_sát)", re.I)


def _get(url, **kw):
    with httpx.Client(timeout=15, follow_redirects=True, headers=UA) as c:
        r = c.get(url, **kw)
        r.raise_for_status()
        return r


def google(geo):
    ns = {"ht": "https://trends.google.com/trending/rss"}
    root = ET.fromstring(_get(f"https://trends.google.com/trending/rss?geo={geo}").content)
    out = []
    for it in root.iter("item"):
        news = [dict(title=n.findtext("ht:news_item_title", "", ns), url=n.findtext("ht:news_item_url", "", ns),
                     source=n.findtext("ht:news_item_source", "", ns)) for n in it.findall("ht:news_item", ns)][:2]
        out.append(dict(title=it.findtext("title", ""), metric=it.findtext("ht:approx_traffic", "", ns) + " lượt tìm",
                        image=it.findtext("ht:picture", "", ns) or None, note=news[0]["title"] if news else "",
                        url=news[0]["url"] if news else f"https://trends.google.com/trending?geo={geo}"))
    return out


def wikipedia(geo):
    lang = "vi" if geo == "VN" else "en"
    for back in (1, 2, 3):   # yesterday's table is published a few hours into the day
        d = datetime.date.today() - datetime.timedelta(days=back)
        try:
            # Wikimedia turns httpx away (403) but serves the standard library client, so this one call uses urllib
            req = urllib.request.Request(f"https://wikimedia.org/api/rest_v1/metrics/pageviews/top/{lang}.wikipedia/all-access/{d:%Y/%m/%d}",
                                         headers={"User-Agent": "XuongGiayLocal/1.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                j = json.loads(r.read().decode("utf-8"))
            break
        except (OSError, ValueError):
            j = None
    if not j:
        return []
    out = []
    for a in j["items"][0]["articles"]:
        if WIKI_SKIP.search(a["article"]):
            continue
        out.append(dict(title=a["article"].replace("_", " "), metric=f"{a['views']:,} lượt đọc".replace(",", "."), image=None,
                        note=f"Bài được đọc nhiều trên Wikipedia tiếng {'Việt' if lang == 'vi' else 'Anh'}",
                        url=f"https://{lang}.wikipedia.org/wiki/{a['article']}"))
        if len(out) >= 30:
            break
    return out


def music(geo):
    j = _get(f"https://rss.marketingtools.apple.com/api/v2/{geo.lower()}/music/most-played/25/songs.json").json()
    return [dict(title=f"{r['name']} — {r['artistName']}", metric=f"#{i + 1} Apple Music", image=r.get("artworkUrl100"),
                 note="Bài đang được nghe nhiều: gợi ý âm thanh để chọn trong app khi đăng", url=r.get("url"))
            for i, r in enumerate(j["feed"]["results"])]


def hackernews(geo):
    ids = _get("https://hacker-news.firebaseio.com/v0/topstories.json").json()[:14]
    out = []
    with httpx.Client(timeout=10) as c:
        for i in ids:
            try:
                it = c.get(f"https://hacker-news.firebaseio.com/v0/item/{i}.json").json()
            except httpx.HTTPError:
                continue
            if it and it.get("title"):
                out.append(dict(title=it["title"], metric=f"{it.get('score', 0)} điểm", image=None, note="Công nghệ, khoa học (Hacker News)",
                                url=it.get("url") or f"https://news.ycombinator.com/item?id={i}"))
    return out


def youtube(geo):
    key = get_settings().get("youtube_key")
    if not key:
        raise RuntimeError("Cần YouTube Data API key (miễn phí) trong Cài đặt để xem video thịnh hành.")
    j = _get("https://www.googleapis.com/youtube/v3/videos", params=dict(part="snippet,statistics", chart="mostPopular",
             regionCode=geo, maxResults=25, key=key)).json()
    out = []
    for v in j.get("items", []):
        views = int(v.get("statistics", {}).get("viewCount", 0))
        out.append(dict(title=v["snippet"]["title"], metric=f"{views:,} lượt xem".replace(",", "."),
                        image=v["snippet"]["thumbnails"].get("medium", {}).get("url"), note=v["snippet"]["channelTitle"],
                        url=f"https://www.youtube.com/watch?v={v['id']}"))
    return out


SOURCES = {
    "google": ("Google Trends", "Từ khoá đang được tìm nhiều hôm nay", google),
    "wikipedia": ("Wikipedia", "Chủ đề đang được đọc nhiều", wikipedia),
    "music": ("Nhạc hot", "Bảng xếp hạng Apple Music", music),
    "youtube": ("YouTube", "Video thịnh hành (cần key miễn phí)", youtube),
    "hackernews": ("Công nghệ", "Hacker News", hackernews),
}


def fetch(source, geo):
    if source not in SOURCES:
        raise KeyError(source)
    geo = geo if geo in GEOS else "VN"
    key = (source, geo)
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < TTL:
        return dict(items=hit[1], cached=True, at=int(hit[0]))
    items = SOURCES[source][2](geo)
    _cache[key] = (time.time(), items)
    return dict(items=items, cached=False, at=int(time.time()))
