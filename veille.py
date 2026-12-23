"""Veille Médiouna : كيجمع الأخبار، كيفيلتريها، كيسجلها وكيصيفط الإشعار لتيليغرام."""
import email.utils
import html
import json
import os
import re
import subprocess
import time
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).parent
DATA = ROOT / "docs" / "data.json"
NOW = datetime.now(timezone.utc)


def norm(text):
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = text.replace("ـ", "").replace("ة", "ه").replace("ى", "ي")
    return re.sub(r"\s+", " ", text)


# أسماء مميزة: كافية بوحدها
STRONG = {
    "الهراويين": r"هراويين|lahraoui?yine|lahraouyine|hraouiyine",
    "تيط مليل": r"تيط مليل|tit[ -]?mellil",
    "سيدي حجاج واد حصار": r"سيدي حجاج (?:و)?واد حصار|sidi ha[dj]{1,2}aj oued h?ass?ar",
    "المجاطية أولاد الطالب": r"مجاطيه(?: و)? ?ا?ولاد (?:ال)?طالب|m[ae]jj?atia oulad",
}
# "مديونة" بوحدها كتعني حتى "عليها ديون"، إذن خاص السياق
MEDIOUNA = re.compile(
    r"(?:اقليم|عماله|جماعه|بلديه|دائره|باشويه|مدينه|منطقه|درك|صحه|المجلس الاقليمي ب|المجلس الاقليمي) ?مديونه(?!\w)"
    r"|(?<!\w)[وف]?بمديونه(?!\w)"
    r"|(?:province|commune|prefecture|ville|cercle) (?:de |of )?mediouna"
)
# "مديونة" بلا "إقليم": كتقبل غير مع سياق بيضاوي واضح
BARE = re.compile(r"(?<!\w)(?:مديونه|mediouna)(?!\w)")
NOT_PLACE = re.compile(r"(?:شركه|شركات|دوله|اسر|الاسر|طريق|شارع|route de|rue de) (?:مديونه|mediouna)|مديونه (?:ل|ب)")
CONTEXT = re.compile(r"البيضاء|casablanca|النواصر|عامل|الدرك|^مديونه ?:")
EXCLUDE = re.compile(r"غليزان|الجزائر|طنجه|راس مديونه|cap mediouna|relizane|algerie|tanger")


# ديما كيتحيدو: عين مديونة وأخبار التساقطات
ALWAYS_OUT = re.compile(r"عين مديونه|a[iï]n mediouna|تساقطات|امطار|ثلوج|نشره انذاريه|meteo|pluie|precipitations")
# برا المغرب: كيتحيدو إلا ما كانت حتى جماعة واضحة
ABROAD = re.compile(r"(?<!\w)[وبل]?(?:مصر|المصري|المصريه|القاهره)(?!\w)|egypte|le caire|تونس|tunisie")


YT_DONE = {}
WATCH = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
PREFIX = r"(?:حي|دوار|تجزئه|مشروع|اقامه|ديار) (?:ال)?"


def load_keywords():
    """keywords.txt: عادية = قوية، @ = منطقة (قوية + سياق)، ? = ضعيفة (خاصها اسم منطقة معاها)."""
    strong, weak, places = [], [], []
    path = ROOT / "keywords.txt"
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("?"):
            weak.append(line[1:].strip())
        elif line.startswith("@"):
            places.append(line[1:].strip())
            strong.append(line[1:].strip())
        else:
            strong.append(line)
    return strong, weak, places


STRONG_KW, WEAK_KW, PLACE_KW = load_keywords()
NOISE = re.compile(r"عين مديونه|a[iï]n mediouna|راس مديونه|cap mediouna")


def variants(k):
    """محركات البحث ما كتلقطش 'بمديونة' ملي كنقلبو على 'مديونة': كنزيدو ب، و، ل."""
    first, _, rest = k.partition(" ")
    j = lambda w: (w + " " + rest).strip()
    lam = "ل" + first[1:] if first.startswith("ال") and len(first) > 3 else "ل" + first
    return list(dict.fromkeys([k, j("ب" + first), j("و" + first), j(lam)]))


def or_group(vs, quote=True):
    return "(" + " OR ".join(f'"{v}"' for v in vs) + ")"


def kw_in(k, t):
    """الكلمة كاملة (مع بادئات ب/ل/و/ف/ك، و'لل' ديال للهراويين)، ماشي جزء من كلمة أخرى."""
    kk = re.escape(norm(k))
    if norm(k).startswith("ال") and len(norm(k)) > 4:
        kk = f"(?:{kk}|لل{re.escape(norm(k)[2:])})"
    return re.search(r"(?<!\w)[وفبلك]?" + kk + r"(?!\w)", t)


def kw_hits(text):
    """كيرجع (المناطق المذكورة، الكلمات الأخرى المذكورة) من keywords.txt."""
    t = NOISE.sub(" ", norm(text))
    places = [k for k in PLACE_KW if kw_in(k, t)]
    others = [k for k in STRONG_KW if k not in PLACE_KW and kw_in(k, t)]
    if places:
        others += [k for k in WEAK_KW if kw_in(k, t)]
    return places, others


def relevant_title(title):
    """واش العنوان وحدو كيدل على إقليم مديونة؟ (كيستعمل حتى لتنظيف الأخبار القديمة)."""
    places, others = kw_hits(title)
    return bool(places or others or communes(title) or terms(title))


def has(term, t):
    return re.search(r"(?<!\w)[وفبل]?" + re.escape(norm(term)) + r"(?!\w)", t)


def terms(text):
    """الأشخاص والبلايص اللي كنتبعو."""
    t = norm(text)
    if ALWAYS_OUT.search(t):
        return []
    found = [n for n in WATCH["watch_names"] if has(n, t)]
    casa = re.search(r"البيضاء|مديونه|هراويين|تيط مليل|واد حصار|مجاطيه|casablanca", t)
    if casa and not ABROAD.search(t):
        found += [n for n in WATCH["watch_local"] if has(n, t)]
        found += [n for n in WATCH["watch_places"]
                  if re.search(PREFIX + re.escape(norm(n).removeprefix("ال")) + r"(?!\w)", t)]
    return found


def communes(text):
    """يرجع الجماعات المذكورة، أو لائحة خاوية إلا الخبر ما كيخصناش."""
    t = norm(text)
    if ALWAYS_OUT.search(t):
        return []
    if ABROAD.search(t) and not any(re.search(rx, t) for rx in STRONG.values()):
        return []
    found = [name for name, rx in STRONG.items() if re.search(rx, t)]
    bare = BARE.search(t) and CONTEXT.search(t) and not NOT_PLACE.search(t)
    if (MEDIOUNA.search(t) or bare) and (found or not EXCLUDE.search(t)):
        found.append("مديونة")
    return found


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def clean(s):
    return html.unescape(re.sub(r"<[^>]+>", " ", s or "")).strip()


def rss(url, default_source):
    for it in ET.fromstring(get(url)).iter("item"):
        date = it.findtext("pubDate")
        if not date:
            continue
        yield {
            "title": clean(it.findtext("title")),
            "text": clean(it.findtext("description")),
            "link": (it.findtext("link") or "").strip(),
            "source": it.findtext("source") or default_source,
            "date": email.utils.parsedate_to_datetime(date),
        }


def google_news(query, lang):
    params = {"q": f"{query} when:1d", "hl": lang, "gl": "MA", "ceid": f"MA:{lang}"}
    return rss("https://news.google.com/rss/search?" + urllib.parse.urlencode(params), "Google News")


def google_kw(kw, weak):
    q = or_group(variants(kw)) + (" " + or_group(PLACE_KW[:3]) if weak else "")
    for it in google_news(q, "ar"):
        it.update(hint=kw, weak=weak)
        yield it


def bing_kw(kw, weak):
    q = " OR ".join(f'"{v}"' for v in variants(kw)) + (" " + PLACE_KW[0] if weak else "")
    params = {"q": q, "format": "rss", "setlang": "ar", "cc": "MA", "qft": 'interval="8"'}
    for it in rss("https://www.bing.com/news/search?" + urllib.parse.urlencode(params), "Bing News"):
        real = urllib.parse.parse_qs(urllib.parse.urlparse(it["link"]).query).get("url")
        if real:
            it["link"] = real[0]
        it.update(hint=kw, weak=weak)
        yield it


def outlet_q(o, dom=None):
    """جريدة/صفحة معينة: كل أسماء المناطق (بجميع الصيغ) + حصر فالدومين، ولا باسم الجريدة إلا ما عرفناش الدومين."""
    places = or_group([v for k in PLACE_KW for v in variants(k)])
    return f"{places} site:{dom}" if dom else f'"{o["name"]}" {places}'


def load_sites():
    """sites.txt: دومين فكل سطر (كيقبل الرابط كامل)."""
    out = []
    path = ROOT / "sites.txt"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.split("#")[0].strip()
            if not line:
                continue
            host = urllib.parse.urlparse(line if "//" in line else "//" + line).netloc.lower()
            host = host.removeprefix("www.")
            if host and host not in out:
                out.append(host)
    return out


def google_outlet(q):
    yield from google_news(q, "ar")


def bing_outlet(q):
    params = {"q": q, "format": "rss", "setlang": "ar", "cc": "MA", "qft": 'interval="8"'}
    for it in rss("https://www.bing.com/news/search?" + urllib.parse.urlencode(params), "Bing News"):
        real = urllib.parse.parse_qs(urllib.parse.urlparse(it["link"]).query).get("url")
        if real:
            it["link"] = real[0]
        yield it


SOCIAL_SITES = ["facebook.com", "instagram.com", "tiktok.com", "x.com", "t.me"]
CSE_DONE = {}


def web_item(title, link, text, source, kw):
    """نتيجة بحث ويب: ما فيهاش تاريخ، كنعتبروها جديدة (المحرك كيفلتر على آخر 24 ساعة) والتكرار كيتحيد بالرابط."""
    return {"title": clean(title), "text": clean(text), "link": link, "source": source,
            "date": NOW, "hint": kw, "weak": True}  # weak=True: خاص الكلمة تبان فالعنوان ولا الوصف


def bing_web(q, kw, source="Bing", ez="ez1"):
    params = {"q": q, "format": "rss", "setlang": "ar", "cc": "MA", "filters": f'ex1:"{ez}"'}
    root = ET.fromstring(get("https://www.bing.com/search?" + urllib.parse.urlencode(params)))
    for it in root.iter("item"):
        link = (it.findtext("link") or "").strip()
        if link:
            yield web_item(it.findtext("title"), link, it.findtext("description"), source, kw)


def ddg_web(q, kw):
    page = get("https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": q, "df": "d", "kl": "ma-ar"})).decode("utf-8", "ignore")
    parts = re.split(r'(?=<a[^>]+class="result__a")', page)[1:]
    for blk in parts:
        m = re.search(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', blk, re.S)
        if not m:
            continue
        href = html.unescape(m.group(1))
        real = urllib.parse.parse_qs(urllib.parse.urlparse(href).query).get("uddg")
        link = real[0] if real else ("https:" + href if href.startswith("//") else href)
        sn = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', blk, re.S)
        yield web_item(m.group(2), link, sn.group(1) if sn else "", "DuckDuckGo", kw)


def yahoo_web(q, kw):
    page = get("https://search.yahoo.com/search?" + urllib.parse.urlencode({"p": q, "btf": "d", "ei": "UTF-8"})).decode("utf-8", "ignore")
    for m in re.finditer(r'<h3[^>]*class="[^"]*title[^"]*"[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', page, re.S):
        link = html.unescape(m.group(1))
        ru = re.search(r"/RU=([^/]+)/R[KV]=", link)
        if ru:
            link = urllib.parse.unquote(ru.group(1))
        yield web_item(m.group(2), link, page[m.end():m.end() + 600], "Yahoo", kw)


def google_cse(key, cx):
    """Google Programmable Search (100 طلب مجانا فاليوم): بحث عام فالويب + فيسبوك/إنستغرام/تيك توك/X.
    كيتشغل 3 مرات فاليوم: 5 مناطق × 5 أنواع = 25 طلب فكل مرة (75 فاليوم)."""
    for site in [None] + SOCIAL_SITES[:4]:
        for kw in PLACE_KW:
            q = or_group(variants(kw)) + (f" site:{site}" if site else "")
            params = {"key": key, "cx": cx, "q": q, "dateRestrict": "d2", "num": 10}
            data = json.loads(get("https://www.googleapis.com/customsearch/v1?" + urllib.parse.urlencode(params)))
            for r in data.get("items", []):
                yield web_item(r.get("title", ""), r["link"], r.get("snippet", ""),
                               site or urllib.parse.urlparse(r["link"]).netloc, kw)


def youtube(query, key):
    params = {
        "part": "snippet", "q": query, "type": "video", "order": "date", "maxResults": 25,
        "publishedAfter": (NOW - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ"), "key": key,
    }
    url = "https://www.googleapis.com/youtube/v3/search?" + urllib.parse.urlencode(params)
    for v in json.loads(get(url))["items"]:
        s = v["snippet"]
        yield {
            "title": html.unescape(s["title"]),
            "text": s["description"],
            "link": "https://youtu.be/" + v["id"]["videoId"],
            "source": "YouTube: " + s["channelTitle"],
            "date": datetime.fromisoformat(s["publishedAt"].replace("Z", "+00:00")),
        }


def telegram_channel(name):
    page = get(f"https://t.me/s/{name}").decode("utf-8", "ignore")
    for block in page.split("tgme_widget_message_wrap")[1:]:
        post = re.search(r'data-post="([^"]+)"', block)
        body = re.search(r'tgme_widget_message_text[^>]*>(.*?)</div>', block, re.S)
        date = re.search(r'<time datetime="([^"]+)"', block)
        if post and body and date:
            text = clean(body.group(1))
            yield {
                "title": text[:150], "text": text,
                "link": "https://t.me/" + post.group(1),
                "source": "Telegram: " + name,
                "date": datetime.fromisoformat(date.group(1)),
            }


def jobs(cfg):
    # youtube غير مرة فالساعة (الكوطا المجانية محدودة)
    for q in cfg["queries_ar"]:
        yield f"google ar {q}", lambda q=q: google_news(q, "ar")
    for o in cfg.get("outlets", []):
        for dom in o.get("domains") or [None]:
            q = outlet_q(o, dom)
            yield f"google outlet {o['name']} {dom or ''}", lambda q=q: google_outlet(q)
            yield f"bing outlet {o['name']} {dom or ''}", lambda q=q: bing_outlet(q)
    sites = load_sites()
    places = or_group([v for k in PLACE_KW for v in variants(k)])
    for i in range(0, len(sites), 8):  # 8 مواقع فكل طلب
        q = places + " (" + " OR ".join(f"site:{d}" for d in sites[i:i + 8]) + ")"
        yield f"google outlet sites{i // 8}", lambda q=q: google_outlet(q)
        yield f"bing outlet sites{i // 8}", lambda q=q: bing_outlet(q)
    for kw in STRONG_KW + WEAK_KW:
        weak = kw in WEAK_KW
        yield f"google kw {kw}", lambda kw=kw, weak=weak: google_kw(kw, weak)
        yield f"bing kw {kw}", lambda kw=kw, weak=weak: bing_kw(kw, weak)
    for kw in STRONG_KW:
        yield f"web bing {kw}", lambda kw=kw: bing_web(or_group(variants(kw)), kw)
    for kw in PLACE_KW + ["عمالة مديونة"]:
        yield f"web ddg {kw}", lambda kw=kw: ddg_web(or_group(variants(kw)), kw)
        yield f"web yahoo {kw}", lambda kw=kw: yahoo_web(" OR ".join(f'"{v}"' for v in variants(kw)), kw)
    for kw in PLACE_KW:
        for site in SOCIAL_SITES:
            yield f"web {site} {kw}", lambda kw=kw, site=site: bing_web(f"{or_group(variants(kw))} site:{site}", kw, site)
    cse_key, cse_cx = os.getenv("GOOGLE_API_KEY"), os.getenv("GOOGLE_CSE_ID")
    if cse_key and cse_cx and NOW.hour % 8 == 0 and NOW.minute < 10 and CSE_DONE.get("h") != NOW.strftime("%Y%m%d%H"):
        CSE_DONE["h"] = NOW.strftime("%Y%m%d%H")
        yield "cse social", lambda: google_cse(cse_key, cse_cx)
    for q in cfg["queries_fr"]:
        yield f"google fr {q}", lambda q=q: google_news(q, "fr")
    for url in cfg["rss"]:
        yield url, lambda url=url: rss(url, urllib.parse.urlparse(url).netloc)
    for ch in cfg["telegram_channels"]:
        yield ch, lambda ch=ch: telegram_channel(ch)
    key = os.getenv("YOUTUBE_API_KEY")
    if key and NOW.minute < 10 and YT_DONE.get("h") != NOW.strftime("%Y%m%d%H"):
        YT_DONE["h"] = NOW.strftime("%Y%m%d%H")
        query = "|".join(f'"{q}"' for q in cfg["youtube_queries"])
        yield "youtube", lambda: youtube(query, key)


def notify(item):
    token, chat = os.getenv("TELEGRAM_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not (token and chat):
        return False
    when = item["date"][:16].replace("T", " ")
    msg = f"📰 {' / '.join(item['communes'])}\n{item['title']}\n{item['source']} - {when} UTC\n{item['link']}"
    data = urllib.parse.urlencode({"chat_id": chat, "text": msg}).encode()
    urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data, timeout=30)
    return True


GENERIC_SRC = {"Bing News", "Bing", "Google News", "DuckDuckGo", "Yahoo"}


def split_title(title, source):
    """(العنوان بلا اسم الجريدة، الجريدة): 'خبر - هسبريس' ⇒ ('خبر', 'هسبريس')."""
    m = re.match(r"^(.*?)\s+[-–|]\s+([^-–|]{2,40})$", title or "")
    t, outlet = (m.group(1), m.group(2).strip()) if m else (title or "", "" if source in GENERIC_SRC else source)
    return re.sub(r"\s+", " ", norm(re.sub(r"[^\w\s]", " ", t))).strip()[:160], outlet.lower()


def is_dup(idx, title, source):
    """نفس العنوان من نفس الجريدة (ولا جريدة مجهولة) = مكرر؛ جريدة أخرى معروفة = مصدر مختلف، مسموح."""
    tk, o = split_title(title, source)
    return any(o == x or not o or not x for x in idx.get(tk, ()))


STATS = {"since": datetime.now(timezone.utc).isoformat(timespec="seconds"), "groups": {}}


def group_of(label):
    w = label.split()
    if label.startswith("web "):
        return "web " + w[1]
    if " outlet " in label:
        return "outlets"
    if label.startswith(("google kw", "bing kw")):
        return w[0] + "_news"
    if label.startswith("google"):
        return "google_fr"
    if label.startswith("http"):
        return "rss"
    return w[0] if w[0] in ("cse", "youtube") else "telegram"


def stat(label):
    return STATS["groups"].setdefault(group_of(label), {"jobs": 0, "raw": 0, "kept": 0, "errors": 0, "last_error": ""})


def run_once(part=0, parts=1):
    """دورة وحدة: المصادر الثقيلة (Google/Bing) كتتوزع على parts دورات."""
    global NOW
    NOW = datetime.now(timezone.utc)
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    items = json.loads(DATA.read_text(encoding="utf-8")) if DATA.exists() else []
    for i in items:  # أخبار قديمة كانت موسومة بـ "متابعة": كنبدلوها باسم الكلمة
        if i["communes"] == ["متابعة"] and i.get("terms"):
            i["communes"] = i["terms"][:2]
    seen = {i["link"] for i in items}
    idx = {}
    for i in items:
        tk, o = split_title(i["title"], i["source"])
        idx.setdefault(tk, set()).add(o)
    ok = 0
    heavy = 0
    for label, job in jobs(cfg):
        if label.startswith(("google", "bing", "web")):
            heavy += 1
            if heavy % parts != part:
                continue
        st = stat(label)
        st["jobs"] += 1
        try:
            for it in job():
                st["raw"] += 1
                text = it["title"] + " . " + it["text"]
                watched = terms(text)
                places, others = kw_hits(text)
                found = list(dict.fromkeys(communes(text) + places))
                watched = list(dict.fromkeys(watched + others))
                if not found and watched:
                    found = watched[:2]  # اسم الشخص/المكان اللي تلقى (عوض "متابعة")
                if ALWAYS_OUT.search(norm(text)) and not relevant_title(it["title"]):
                    continue
                age = NOW - it["date"]
                # التكرار كيتحيد غير إلا كان نفس الرابط
                if (found and it["link"] not in seen and age <= timedelta(hours=cfg["max_age_hours"])
                        and not is_dup(idx, it["title"], it["source"])):
                    seen.add(it["link"])
                    tk, o = split_title(it["title"], it["source"])
                    idx.setdefault(tk, set()).add(o)
                    st["kept"] += 1
                    items.append({
                        "title": it["title"], "link": it["link"], "source": it["source"],
                        "date": it["date"].astimezone(timezone.utc).isoformat(),
                        "communes": found, "terms": watched, "sent": False,
                    })
            ok += 1
        except Exception as e:
            st["errors"] += 1
            st["last_error"] = f"{type(e).__name__}: {str(e)[:100]}"
            print(f"مشكل فالمصدر {label}: {type(e).__name__}")
    old_cut = (NOW - timedelta(days=14)).isoformat()
    items = [i for i in items if i["date"] >= old_cut]
    items.sort(key=lambda i: i["date"])
    fresh = (NOW - timedelta(hours=cfg.get("notify_max_age_hours", 12))).isoformat()
    for it in items:
        if not it["sent"] and it["date"] < fresh:
            it["sent"] = True  # قديم: ما كنبعتوش
    sent_now = 0
    for it in items:
        if not it["sent"] and it["date"] >= fresh and sent_now < 40:
            sent_now += 1
            try:
                it["sent"] = notify(it)
                time.sleep(3)
            except Exception as e:
                print(f"الإشعار ما تصيفطش: {type(e).__name__}")
    DATA.parent.mkdir(exist_ok=True)
    DATA.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    STATS["updated"] = NOW.isoformat(timespec="seconds")
    (DATA.parent / "status.json").write_text(json.dumps(STATS, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"مصادر خدامة: {ok} | مجموع الأخبار: {len(items)}")
    if not ok:
        raise SystemExit("حتى مصدر ما خدم")
    return ok


def publish():
    """كيدير commit و push لـ docs/data.json (غير فـ GitHub Actions، وغير إلا تبدل)."""
    if not os.getenv("GITHUB_ACTIONS"):
        return
    run = lambda *a: subprocess.run(a, cwd=ROOT).returncode
    run("git", "config", "user.name", "veille")
    run("git", "config", "user.email", "veille@users.noreply.github.com")
    run("git", "add", "docs/data.json", "docs/status.json")
    if run("git", "diff", "--cached", "--quiet"):
        run("git", "commit", "-q", "-m", "news")
        for _ in range(3):
            if run("git", "pull", "--rebase", "--autostash", "-q") == 0 and run("git", "push", "-q") == 0:
                break


def main():
    loop = float(os.getenv("LOOP_MINUTES", "0"))      # 0 = دورة وحدة
    every = int(os.getenv("EVERY_SECONDS", "120"))     # الفاصل بين الدورات
    parts = max(1, int(os.getenv("PARTS", "5")))       # كاملين كيتغطاو فكل every*parts ثانية
    push_every = int(os.getenv("PUSH_EVERY_SECONDS", "400"))  # Pages ما كيقبلش بزاف ديال البناءات فالساعة
    if not loop:
        run_once(0, 1)
        return
    end, n, last_push = time.time() + loop * 60, 0, time.time()
    while True:
        t0 = time.time()
        try:
            run_once(n % parts, parts)
        except SystemExit as e:
            print(e)
        except Exception as e:
            print(f"دورة فاشلة: {type(e).__name__}: {e}")
        n += 1
        if time.time() - last_push >= push_every:
            publish()
            last_push = time.time()
        if time.time() + every > end:
            break
        time.sleep(max(5, every - (time.time() - t0)))
    publish()


if __name__ == "__main__":
    main()
