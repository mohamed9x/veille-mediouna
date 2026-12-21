"""Veille Médiouna : كيجمع الأخبار، كيفيلتريها، كيسجلها وكيصيفط الإشعار لتيليغرام."""
import email.utils
import html
import json
import os
import re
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


WATCH = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
PREFIX = r"(?:حي|دوار|تجزئه|مشروع|اقامه|ديار) (?:ال)?"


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
    params = {"q": f"{query} when:2d", "hl": lang, "gl": "MA", "ceid": f"MA:{lang}"}
    return rss("https://news.google.com/rss/search?" + urllib.parse.urlencode(params), "Google News")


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
    for q in cfg["queries_fr"]:
        yield f"google fr {q}", lambda q=q: google_news(q, "fr")
    for url in cfg["rss"]:
        yield url, lambda url=url: rss(url, urllib.parse.urlparse(url).netloc)
    for ch in cfg["telegram_channels"]:
        yield ch, lambda ch=ch: telegram_channel(ch)
    key = os.getenv("YOUTUBE_API_KEY")
    if key and NOW.minute < 10:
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


def main():
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    items = json.loads(DATA.read_text(encoding="utf-8")) if DATA.exists() else []
    seen = {i["link"] for i in items}
    ok = 0
    for label, job in jobs(cfg):
        try:
            for it in job():
                text = it["title"] + " . " + it["text"]
                watched = terms(text)
                found = communes(text) or (["متابعة"] if watched else [])
                age = NOW - it["date"]
                # التكرار كيتحيد غير إلا كان نفس الرابط
                if found and it["link"] not in seen and age <= timedelta(hours=cfg["max_age_hours"]):
                    seen.add(it["link"])
                    items.append({
                        "title": it["title"], "link": it["link"], "source": it["source"],
                        "date": it["date"].astimezone(timezone.utc).isoformat(),
                        "communes": found, "terms": watched, "sent": False,
                    })
            ok += 1
        except Exception as e:
            print(f"مشكل فالمصدر {label}: {type(e).__name__}")
    items.sort(key=lambda i: i["date"])
    fresh = (NOW - timedelta(hours=cfg["max_age_hours"])).isoformat()
    for it in items:
        if not it["sent"] and it["date"] >= fresh:
            try:
                it["sent"] = notify(it)
                time.sleep(3)
            except Exception as e:
                print(f"الإشعار ما تصيفطش: {type(e).__name__}")
    DATA.parent.mkdir(exist_ok=True)
    DATA.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"مصادر خدامة: {ok} | مجموع الأخبار: {len(items)}")
    if not ok:
        raise SystemExit("حتى مصدر ما خدم")


if __name__ == "__main__":
    main()
