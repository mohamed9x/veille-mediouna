#!/usr/bin/env python3
"""بوت تيليغرام: أخبار إقليم مديونة.

المصادر: Google News + Bing News + مواقع RSS (feeds.txt) + قنوات تيليغرام عمومية
+ فيسبوك/إنستغرام/تيليغرام عبر Google Programmable Search (اختياري).
"""
import asyncio
import hashlib
import html
import logging
import os
import re
import sqlite3
import time
from calendar import timegm
from collections import Counter
from urllib.parse import parse_qs, quote_plus, urlparse

import feedparser
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import Application, CommandHandler, ContextTypes

load_dotenv()
logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
log = logging.getLogger("mediouna-bot")

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
OWNER_ENV = os.getenv("OWNER_CHAT_ID", "").strip()
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY", "").strip()
GOOGLE_CSE_ID = os.getenv("GOOGLE_CSE_ID", "").strip()
CHANNELS = [c.strip().lstrip("@") for c in os.getenv("TELEGRAM_CHANNELS", "").split(",") if c.strip()]
NEWS_INTERVAL_MIN = int(os.getenv("NEWS_INTERVAL_MIN", "30"))
SOCIAL_INTERVAL_MIN = int(os.getenv("SOCIAL_INTERVAL_MIN", "480"))
MAX_PER_CYCLE = int(os.getenv("MAX_PER_CYCLE", "50"))
MAX_AGE_DAYS = int(os.getenv("MAX_AGE_DAYS", "3"))
KW_FILE = os.getenv("KEYWORDS_FILE", "keywords.txt")
FEEDS_FILE = os.getenv("FEEDS_FILE", "feeds.txt")
DB_FILE = os.getenv("DB_FILE", "seen.db")
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}

ICONS = {"google": "📰", "bing": "📰", "feed": "🗞", "tgchan": "✈️",
         "facebook": "📘", "instagram": "📸", "telegram": "✈️"}
SOCIAL_SITES = {"facebook": "facebook.com", "instagram": "instagram.com", "telegram": "t.me"}


# ---------------------------------------------------------------- قاعدة البيانات
def db():
    con = sqlite3.connect(DB_FILE)
    con.execute("CREATE TABLE IF NOT EXISTS seen (k TEXT PRIMARY KEY, ts INTEGER)")
    con.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
    return con


def sha(s: str) -> str:
    return hashlib.sha1(s.encode()).hexdigest()


def link_key(link: str) -> str:
    return "l:" + sha(link.split("#")[0])


def title_key(title: str) -> str:
    return "t:" + sha(clean_title(title))


def is_seen(*keys) -> bool:
    with db() as con:
        return any(con.execute("SELECT 1 FROM seen WHERE k=?", (k,)).fetchone() for k in keys)


def mark_seen(*keys):
    with db() as con:
        for k in keys:
            con.execute("INSERT OR IGNORE INTO seen VALUES (?,?)", (k, int(time.time())))


def get_owner():
    if OWNER_ENV:
        return int(OWNER_ENV)
    with db() as con:
        r = con.execute("SELECT v FROM meta WHERE k='owner'").fetchone()
    return int(r[0]) if r else None


def set_owner(chat_id: int):
    with db() as con:
        con.execute("INSERT OR REPLACE INTO meta VALUES ('owner', ?)", (str(chat_id),))


# ---------------------------------------------------------------- الكلمات المفتاحية
_DIAC = re.compile(r"[\u0617-\u061A\u064B-\u0652\u0640]")


def norm(s: str) -> str:
    s = _DIAC.sub("", s or "")
    s = re.sub("[أإآ]", "ا", s).replace("ى", "ي").replace("ة", "ه")
    return re.sub(r"\s+", " ", s).lower()


def clean_title(t: str) -> str:
    """كيحيد اسم الموقع من آخر العنوان (Google/Bing كيزيدوه) باش نعرفو الخبر المكرر."""
    t = re.sub(r"\s+[-–|]\s+[^-–|]{2,40}$", "", t or "")
    return norm(re.sub(r"[^\w\s]", " ", t))[:200]


def load_keywords():
    strong, weak, ctx = [], [], []
    with open(KW_FILE, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("?"):
                weak.append(line[1:].strip())
            elif line.startswith("@"):
                k = line[1:].strip()
                strong.append(k)
                ctx.append(k)
            else:
                strong.append(line)
    return strong, weak, ctx


def match(text: str, strong, weak, ctx):
    t = norm(text)
    for k in strong:
        if norm(k) in t:
            return k
    if any(norm(c) in t for c in ctx):
        for k in weak:
            if norm(k) in t:
                return k
    return None


def variants(k: str):
    """محركات البحث ما كتلقطش 'بمديونة' ملي كتقلب على 'مديونة'، فكنزيدو الصيغ بالبادئات (ب، ل، و)."""
    words = k.split()
    first, rest = words[0], " ".join(words[1:])

    def j(w):
        return (w + " " + rest).strip()

    out = [k, j("ب" + first), j("و" + first)]
    # ل + ال = لل (للهراويين)، وإلا ل + الكلمة (لمديونة)
    out.append(j("ل" + first[1:]) if first.startswith("ال") and len(first) > 3 else j("ل" + first))
    return list(dict.fromkeys(out))


def or_group(vs):
    return "(" + " OR ".join(f'"{v}"' for v in vs) + ")"


def chunks(lst, n):
    for i in range(0, len(lst), n):
        yield lst[i:i + n]


def fresh_enough(parsed) -> bool:
    return not parsed or timegm(parsed) >= time.time() - MAX_AGE_DAYS * 86400


# ---------------------------------------------------------------- المصادر
def google_news(strong, weak, ctx):
    items = []
    ctx_q = " " + or_group(ctx[:3]) if ctx else ""
    queries = [(k, or_group(variants(k))) for k in strong] + \
              [(k, or_group(variants(k)) + ctx_q) for k in weak]
    for kw, q in queries:
        url = ("https://news.google.com/rss/search?q=" + quote_plus(f"{q} when:{MAX_AGE_DAYS}d")
               + "&hl=ar&gl=MA&ceid=MA:ar")
        try:
            r = requests.get(url, headers=UA, timeout=20)
            feed = feedparser.parse(r.content)
        except Exception as e:
            log.warning("google news failed for %s: %s", kw, e)
            continue
        for e in feed.entries:
            if not fresh_enough(e.get("published_parsed")):
                continue
            items.append({"origin": "google", "title": e.get("title", ""), "link": e.get("link", ""),
                          "source": (e.get("source") or {}).get("title", ""), "kw": kw})
        time.sleep(1)
    return items


def bing_news(strong, weak, ctx):
    items = []
    ctx_q = " " + ctx[0] if ctx else ""
    queries = [(k, " OR ".join(f'"{v}"' for v in variants(k))) for k in strong] + \
              [(k, f'"{k}"{ctx_q}') for k in weak]
    for kw, q in queries:
        url = ("https://www.bing.com/news/search?q=" + quote_plus(q)
               + "&format=rss&setlang=ar&cc=MA&qft=interval%3d%228%22")  # 8 = آخر 7 أيام
        try:
            r = requests.get(url, headers=UA, timeout=20)
            feed = feedparser.parse(r.content)
        except Exception as e:
            log.warning("bing failed for %s: %s", kw, e)
            continue
        for e in feed.entries:
            if not fresh_enough(e.get("published_parsed")):
                continue
            link = e.get("link", "")
            real = parse_qs(urlparse(link).query).get("url")
            if real:
                link = real[0]
            items.append({"origin": "bing", "title": e.get("title", ""), "link": link,
                          "source": (e.get("source") or {}).get("title", "") if isinstance(e.get("source"), dict)
                          else "", "kw": kw})
        time.sleep(1)
    return items


def load_feeds():
    out = []
    if not os.path.exists(FEEDS_FILE):
        return out
    with open(FEEDS_FILE, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            kind, _, url = line.partition(" ")
            if kind in ("rss", "search") and url.strip():
                out.append((kind, url.strip()))
    return out


def rss_feeds(strong, weak, ctx):
    """مواقع RSS: 'rss URL' كيجيب آخر الأخبار وكيفلترها محليا، 'search URL?s={q}' كيقلب بكلمة كلمة."""
    items = []
    for kind, url in load_feeds():
        targets = [url] if kind == "rss" else [url.replace("{q}", quote_plus(k)) for k in ctx]
        host = urlparse(url).netloc
        for u in targets:
            try:
                r = requests.get(u, headers=UA, timeout=20)
                feed = feedparser.parse(r.content)
            except Exception as e:
                log.warning("feed %s failed: %s", u, e)
                continue
            if not feed.entries:
                log.warning("feed %s: ما رجع حتى خبر (تأكد من الرابط)", u)
            for e in feed.entries:
                if not fresh_enough(e.get("published_parsed")):
                    continue
                text = f"{e.get('title', '')} {e.get('summary', '')}"
                kw = match(text, strong, weak, ctx)
                if kw:
                    items.append({"origin": "feed", "title": e.get("title", ""), "link": e.get("link", ""),
                                  "source": host, "kw": kw})
            time.sleep(1)
    return items


def telegram_channels(strong, weak, ctx):
    items = []
    for ch in CHANNELS:
        try:
            r = requests.get(f"https://t.me/s/{ch}", headers=UA, timeout=20)
            soup = BeautifulSoup(r.text, "html.parser")
        except Exception as e:
            log.warning("channel %s failed: %s", ch, e)
            continue
        for m in soup.select(".tgme_widget_message"):
            body = m.select_one(".tgme_widget_message_text")
            a = m.select_one("a.tgme_widget_message_date")
            if not body or not a:
                continue
            text = body.get_text(" ", strip=True)
            kw = match(text, strong, weak, ctx)
            if kw:
                items.append({"origin": "tgchan", "title": text[:300], "link": a["href"],
                              "source": f"@{ch}", "kw": kw})
        time.sleep(1)
    return items


def google_cse(q):
    r = requests.get("https://www.googleapis.com/customsearch/v1",
                     params={"key": GOOGLE_API_KEY, "cx": GOOGLE_CSE_ID, "q": q,
                             "dateRestrict": f"d{MAX_AGE_DAYS}", "num": 10}, timeout=20)
    if r.status_code != 200:
        log.warning("CSE error %s: %s", r.status_code, r.text[:200])
        return []
    return r.json().get("items", [])


def social_search(strong, weak, ctx):
    if not (GOOGLE_API_KEY and GOOGLE_CSE_ID):
        log.info("GOOGLE_API_KEY/GOOGLE_CSE_ID ما كايناش: كنتجاوز البحث فـ فيسبوك/إنستغرام/تيليغرام")
        return []
    items = []
    ctx_q = " " + or_group(ctx[:3]) if ctx else ""
    batches = [(b, "") for b in chunks(strong, 3)] + [(b, ctx_q) for b in chunks(weak, 3)]
    for origin, site in SOCIAL_SITES.items():
        for batch, extra in batches:
            vs = [v for k in batch for v in variants(k)]
            q = or_group(vs) + extra + f" site:{site}"
            try:
                res = google_cse(q)
            except Exception as e:
                log.warning("CSE failed: %s", e)
                continue
            for it in res:
                text = f"{it.get('title', '')} {it.get('snippet', '')}"
                kw = match(text, strong, weak, ctx)
                if kw:
                    items.append({"origin": origin, "title": it.get("title", ""),
                                  "link": it.get("link", ""), "source": site, "kw": kw})
            time.sleep(0.5)
    return items


def collect(kind: str):
    strong, weak, ctx = load_keywords()
    if kind == "news":
        return (google_news(strong, weak, ctx) + bing_news(strong, weak, ctx)
                + rss_feeds(strong, weak, ctx) + telegram_channels(strong, weak, ctx))
    return social_search(strong, weak, ctx)


def dedupe(items):
    """كيحيد غير نفس الرابط (المكرر أو المرسل من قبل). نفس الخبر من مصادر مختلفة كيتبعت."""
    seen_now, fresh = set(), []
    for i in items:
        if not i["link"]:
            continue
        lk = link_key(i["link"])
        if lk in seen_now or is_seen(lk):
            continue
        seen_now.add(lk)
        i["keys"] = (lk,)
        fresh.append(i)
    return fresh


# ---------------------------------------------------------------- الإرسال
def fmt(i):
    t = f"{ICONS.get(i['origin'], '🔹')} <b>{html.escape(i['title'][:300])}</b>\n"
    if i["source"]:
        t += f"المصدر: {html.escape(i['source'])}\n"
    t += f"🔎 {html.escape(i['kw'])}\n{html.escape(i['link'])}"
    return t


async def run_cycle(bot, kind: str):
    chat_id = get_owner()
    if not chat_id:
        log.info("ما كاين حتى مالك: صيفط /start للبوت")
        return 0
    items = await asyncio.to_thread(collect, kind)
    fresh = dedupe(items)
    by_src = Counter(i["origin"] for i in items)
    log.info("%s: جمعت %d (%s) | جداد %d", kind, len(items), dict(by_src), len(fresh))

    sent = 0
    for i in fresh[:MAX_PER_CYCLE]:
        try:
            await bot.send_message(chat_id, fmt(i), parse_mode=ParseMode.HTML)
            mark_seen(*i["keys"])
            sent += 1
            await asyncio.sleep(0.6)
        except Exception as e:
            log.warning("send failed: %s", e)
    rest = len(fresh) - sent
    if rest > 0:
        await bot.send_message(chat_id, f"➕ بقاو {rest} نتيجة جديدة، غادي توصلك فالدورة الجاية.")
    return sent


async def job_news(ctx: ContextTypes.DEFAULT_TYPE):
    await run_cycle(ctx.bot, "news")


async def job_social(ctx: ContextTypes.DEFAULT_TYPE):
    await run_cycle(ctx.bot, "social")


# ---------------------------------------------------------------- الأوامر
def is_owner(update: Update) -> bool:
    o = get_owner()
    return o is None or update.effective_chat.id == o


async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if get_owner() is None:
        set_owner(update.effective_chat.id)
    if not is_owner(update):
        return
    await update.message.reply_text(
        "مرحبا 👋 هاد البوت خاص بيك وكيجيب ليك أخبار إقليم مديونة.\n\n"
        "/now - قلب دابا\n/debug - تشخيص: شحال كيجيب كل مصدر (بلا إرسال)\n"
        "/keywords - الكلمات المفتاحية\n/status - الحالة")


async def cmd_now(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update):
        return
    await update.message.reply_text("كنقلب... 🔎 (ممكن تاخد دقيقتين)")
    a = await run_cycle(ctx.bot, "news")
    b = await run_cycle(ctx.bot, "social")
    if a + b == 0:
        await update.message.reply_text("ما لقيت والو جديد دابا.")


async def cmd_debug(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """كيقلب بلا ما يصيفط ولا يسجل، وكيعطيك عدد النتائج فكل مصدر."""
    if not is_owner(update):
        return
    await update.message.reply_text("كنشخص... 🔬 (دقيقة ولا زوج)")
    news = await asyncio.to_thread(collect, "news")
    social = await asyncio.to_thread(collect, "social")
    items = news + social
    c = Counter(i["origin"] for i in items)
    fresh = Counter(i["origin"] for i in dedupe(items))
    names = {"google": "Google News", "bing": "Bing News", "feed": "مواقع RSS", "tgchan": "قنوات تيليغرام",
             "facebook": "فيسبوك", "instagram": "إنستغرام", "telegram": "t.me (Google)"}
    lines = [f"• {names[k]}: {c.get(k, 0)} نتيجة، منها {fresh.get(k, 0)} جديدة" for k in names]
    notes = []
    if not (GOOGLE_API_KEY and GOOGLE_CSE_ID):
        notes.append("⚠️ فيسبوك/إنستغرام معطلين: ناقص GOOGLE_API_KEY و GOOGLE_CSE_ID")
    if not CHANNELS:
        notes.append("⚠️ ما كاين حتى قناة فـ TELEGRAM_CHANNELS")
    if not load_feeds():
        notes.append("⚠️ feeds.txt خاوي ولا ما كايناش")
    kw = Counter(i["kw"] for i in items).most_common(8)
    txt = "نتيجة التشخيص:\n" + "\n".join(lines)
    if notes:
        txt += "\n\n" + "\n".join(notes)
    if kw:
        txt += "\n\nأكثر الكلمات نتائج:\n" + "\n".join(f"• {k}: {n}" for k, n in kw)
    await update.message.reply_text(txt[:4000])


async def cmd_keywords(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update):
        return
    s, w, _ = load_keywords()
    txt = "الكلمات القوية:\n" + "\n".join(f"• {k}" for k in s) + "\n\nالضعيفة (بسياق):\n" + "\n".join(f"• {k}" for k in w)
    await update.message.reply_text(txt[:4000])


async def cmd_status(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update):
        return
    with db() as con:
        n = con.execute("SELECT COUNT(*) FROM seen WHERE k LIKE 'l:%'").fetchone()[0]
    await update.message.reply_text(
        f"الأخبار كل {NEWS_INTERVAL_MIN} دقيقة\n"
        f"السوشيال كل {SOCIAL_INTERVAL_MIN} دقيقة ({'مفعّل' if GOOGLE_API_KEY and GOOGLE_CSE_ID else 'غير مفعّل: ناقص مفتاح Google'})\n"
        f"مواقع RSS: {len(load_feeds())} | قنوات تيليغرام: {len(CHANNELS)}\nنتائج تم إرسالها: {n}")


def main():
    if not TOKEN:
        raise SystemExit("حط TELEGRAM_BOT_TOKEN فـ ملف .env")
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("now", cmd_now))
    app.add_handler(CommandHandler("debug", cmd_debug))
    app.add_handler(CommandHandler("keywords", cmd_keywords))
    app.add_handler(CommandHandler("status", cmd_status))
    app.job_queue.run_repeating(job_news, interval=NEWS_INTERVAL_MIN * 60, first=15)
    app.job_queue.run_repeating(job_social, interval=SOCIAL_INTERVAL_MIN * 60, first=60)
    log.info("البوت بدا...")
    app.run_polling()


if __name__ == "__main__":
    main()
