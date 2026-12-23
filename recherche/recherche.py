#!/usr/bin/env python3
"""برنامج البحث: كتحدد الكلمة + التاريخ + الساعة وكيقلب فالإنترنت وكيعرض ليك النتائج.
كيخدم محليا على كمبيوترك (بلا تثبيت مكتبات). شغلو بـ lancer.bat ولا: python recherche.py
"""
import email.utils
import html
import json
import re
import secrets
import sys
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
import uuid
import webbrowser
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).parent
SETTINGS = ROOT / "settings.json"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}
SOCIAL_SITES = ["facebook.com", "instagram.com", "tiktok.com", "x.com", "t.me"]
MAX_DAYS = 31
TOKEN = secrets.token_urlsafe(16)

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo("Africa/Casablanca")
except Exception:  # ويندوز بلا tzdata: كنفترضو UTC+1
    TZ = timezone(timedelta(hours=1))


# ---------------------------------------------------------------- كلمات
def norm(text):
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = text.replace("ـ", "").replace("ة", "ه").replace("ى", "ي")
    return re.sub(r"\s+", " ", text)


def variants(k):
    """ب، و، ل + الكلمة (مديونة، بمديونة، ومديونة، لمديونة)."""
    first, _, rest = k.partition(" ")
    j = lambda w: (w + " " + rest).strip()
    lam = "ل" + first[1:] if first.startswith("ال") and len(first) > 3 else "ل" + first
    return list(dict.fromkeys([k, j("ب" + first), j("و" + first), j(lam)]))


def or_group(vs):
    return "(" + " OR ".join(f'"{v}"' for v in vs) + ")"


def kw_in(k, t):
    kk = re.escape(norm(k))
    if norm(k).startswith("ال") and len(norm(k)) > 4:
        kk = f"(?:{kk}|لل{re.escape(norm(k)[2:])})"
    return re.search(r"(?<!\w)[وفبلك]?" + kk + r"(?!\w)", t)


def clean(s):
    return html.unescape(re.sub(r"<[^>]+>", " ", s or "")).strip()


def get(url, data=None):
    req = urllib.request.Request(url, data=data, headers=UA)
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read()


# ---------------------------------------------------------------- مصادر
def rss_items(raw, engine, default_source, dated=True):
    for it in ET.fromstring(raw).iter("item"):
        d = it.findtext("pubDate")
        date = None
        if d:
            try:
                date = email.utils.parsedate_to_datetime(d)
                if date.tzinfo is None:
                    date = date.replace(tzinfo=timezone.utc)
            except Exception:
                date = None
        src = it.find("source")
        yield {"title": clean(it.findtext("title")), "text": clean(it.findtext("description")),
               "link": (it.findtext("link") or "").strip(),
               "source": (src.text if src is not None and src.text else default_source),
               "date": date, "engine": engine}


def google_news(q, d1, d2):
    params = {"q": f"{q} after:{d1} before:{d2}", "hl": "ar", "gl": "MA", "ceid": "MA:ar"}
    return rss_items(get("https://news.google.com/rss/search?" + urllib.parse.urlencode(params)),
                     "Google News", "Google News")


def bing_news(q, interval):
    params = {"q": q, "format": "rss", "setlang": "ar", "cc": "MA", "qft": f'interval="{interval}"'}
    for it in rss_items(get("https://www.bing.com/news/search?" + urllib.parse.urlencode(params)),
                        "Bing News", "Bing News"):
        real = urllib.parse.parse_qs(urllib.parse.urlparse(it["link"]).query).get("url")
        if real:
            it["link"] = real[0]
        yield it


def bing_web(q, ez, source="Bing"):
    params = {"q": q, "format": "rss", "setlang": "ar", "cc": "MA", "filters": f'ex1:"{ez}"'}
    for it in rss_items(get("https://www.bing.com/search?" + urllib.parse.urlencode(params)), "Bing", source):
        it["date"] = None
        yield it


def ddg_web(q, df):
    page = get("https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": q, "df": df, "kl": "ma-ar"})).decode("utf-8", "ignore")
    for blk in re.split(r'(?=<a[^>]+class="result__a")', page)[1:]:
        m = re.search(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', blk, re.S)
        if not m:
            continue
        href = html.unescape(m.group(1))
        real = urllib.parse.parse_qs(urllib.parse.urlparse(href).query).get("uddg")
        link = real[0] if real else ("https:" + href if href.startswith("//") else href)
        sn = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', blk, re.S)
        yield {"title": clean(m.group(2)), "text": clean(sn.group(1) if sn else ""), "link": link,
               "source": "DuckDuckGo", "date": None, "engine": "DuckDuckGo"}


def yahoo_web(q, btf):
    page = get("https://search.yahoo.com/search?" + urllib.parse.urlencode({"p": q, "btf": btf, "ei": "UTF-8"})).decode("utf-8", "ignore")
    for m in re.finditer(r'<h3[^>]*class="[^"]*title[^"]*"[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', page, re.S):
        link = html.unescape(m.group(1))
        ru = re.search(r"/RU=([^/]+)/R[KV]=", link)
        if ru:
            link = urllib.parse.unquote(ru.group(1))
        yield {"title": clean(m.group(2)), "text": clean(page[m.end():m.end() + 500]), "link": link,
               "source": "Yahoo", "date": None, "engine": "Yahoo"}


def youtube_search(q, start, end, key):
    params = {"part": "snippet", "q": q, "type": "video", "order": "date", "maxResults": 50, "key": key,
              "publishedAfter": start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
              "publishedBefore": end.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    data = json.loads(get("https://www.googleapis.com/youtube/v3/search?" + urllib.parse.urlencode(params)))
    for v in data.get("items", []):
        sn = v["snippet"]
        yield {"title": html.unescape(sn["title"]), "text": html.unescape(sn.get("description", "")),
               "link": "https://youtu.be/" + v["id"]["videoId"], "source": "YouTube: " + sn["channelTitle"],
               "date": datetime.fromisoformat(sn["publishedAt"].replace("Z", "+00:00")), "engine": "YouTube"}


# ---------------------------------------------------------------- البحث
JOBS = {}


def parse_dt(day, hm):
    return datetime.strptime(f"{day} {hm}", "%Y-%m-%d %H:%M").replace(tzinfo=TZ)


def build_tasks(p, start, end):
    kws = p["keywords"]
    use_var = p.get("variants", True)
    src = p.get("sources", {})
    qs = {k: (or_group(variants(k)) if use_var else f'"{k}"') for k in kws}
    now = datetime.now(TZ)
    age = (now - start).days
    tasks, notes = [], []

    if src.get("google"):
        first, last = (start - timedelta(days=1)).date(), (end + timedelta(days=1)).date()
        ndays = (last - first).days
        step = max(1, -(-ndays * len(kws) // 120))   # سقف تقريبي: 120 طلب
        if step > 1:
            notes.append(f"المدة طويلة مع بزاف ديال الكلمات: Google كيقلب كل {step} أيام فطلب وحد (ممكن تضيع نتائج).")
        for k in kws:
            d = first
            while d < last:
                d2 = min(d + timedelta(days=step), last)
                tasks.append((f"Google News · {k} · {d}", lambda q=qs[k], a=d, b=d2: google_news(q, a, b)))
                d = d2
    if src.get("bing_news"):
        iv = 7 if age <= 1 else 8 if age <= 7 else 9 if age <= 31 else None
        if iv is None:
            notes.append("Bing News كيقلب غير على آخر 30 يوم، تخطيتو.")
        else:
            for k in kws:
                tasks.append((f"Bing News · {k}", lambda q=qs[k].replace('"(', '(').replace(')"', ')'), i=iv: bing_news(q, i)))
    if src.get("youtube"):
        key = load_settings().get("youtube_key")
        if not key:
            notes.append("يوتيوب: حط مفتاح YouTube API فالإعدادات.")
        else:
            if len(kws) > 40:
                notes.append("يوتيوب: كل بحث كيخسر 100 وحدة من 10000 فاليوم، قلل الكلمات.")
            for k in kws:
                q = "|".join(f'"{v}"' for v in (variants(k) if use_var else [k]))
                tasks.append((f"YouTube · {k}", lambda q=q: youtube_search(q, start, end, key)))
    web_wanted = src.get("web") or src.get("social")
    if web_wanted:
        if age > 31:
            notes.append("بحث الويب (Bing/DuckDuckGo/Yahoo) كيقلب غير على آخر 30 يوم، تخطيتو.")
        else:
            ez, df, bt = ("ez1", "d", "d") if age <= 1 else ("ez2", "w", "w") if age <= 7 else ("ez3", "m", "m")
            for k in kws:
                if src.get("web"):
                    tasks.append((f"Bing ويب · {k}", lambda q=qs[k], e=ez: bing_web(q, e)))
                    tasks.append((f"DuckDuckGo · {k}", lambda q=qs[k], d=df: ddg_web(q, d)))
                    tasks.append((f"Yahoo · {k}", lambda q=qs[k], b=bt: yahoo_web(q, b)))
                if src.get("social"):
                    for site in SOCIAL_SITES:
                        tasks.append((f"{site} · {k}", lambda q=f"{qs[k]} site:{site}", e=ez, s=site: bing_web(q, e, s)))
            notes.append("نتائج بحث الويب ما فيهاش تاريخ دقيق، كتبان بعلامة «؟».")
    return tasks, notes


def run_job(job, p):
    start, end = job["start"], job["end"]
    kws = p["keywords"]
    strict = p.get("strict", True)
    keep_undated = bool(p["sources"].get("web") or p["sources"].get("social"))
    tasks, notes = build_tasks(p, start, end)
    job["log"].extend(notes)
    job["total"] = len(tasks)
    seen = set()
    for label, fn in tasks:
        if job["cancel"]:
            break
        try:
            for it in fn():
                link = it["link"]
                if not link or link in seen:
                    continue
                text = norm(it["title"] + " . " + it["text"])
                matched = next((k for k in kws if any(kw_in(v, text) for v in variants(k))), None)
                if strict and not matched:
                    continue
                d = it["date"]
                if d is not None:
                    if not (start <= d <= end):
                        continue
                elif not keep_undated:
                    continue
                seen.add(link)
                job["results"].append({
                    "title": it["title"], "link": link, "source": it["source"], "engine": it["engine"],
                    "kw": matched or "", "ts": d.timestamp() if d else 0,
                    "date": d.astimezone(TZ).strftime("%Y-%m-%d %H:%M") if d else "؟"})
        except Exception as e:
            job["log"].append(f"{label}: فشل ({type(e).__name__})")
        job["done"] += 1
        time.sleep(0.8)
    job["status"] = "cancelled" if job["cancel"] else "done"


def start_job(p):
    kws = [k.strip() for k in p.get("keywords", []) if k.strip()]
    if not kws:
        raise ValueError("كتب كلمة وحدة على الأقل")
    start, end = parse_dt(p["from_date"], p.get("from_time") or "00:00"), parse_dt(p["to_date"], p.get("to_time") or "23:59")
    if end < start:
        raise ValueError("تاريخ النهاية قبل البداية")
    if (end - start).days > MAX_DAYS:
        raise ValueError(f"المدة القصوى {MAX_DAYS} يوم")
    if not any((p.get("sources") or {}).values()):
        raise ValueError("اختار مصدر وحد على الأقل")
    p["keywords"] = kws
    jid = uuid.uuid4().hex[:8]
    job = {"id": jid, "status": "running", "done": 0, "total": 0, "results": [], "log": [], "cancel": False,
           "start": start, "end": end}
    JOBS[jid] = job
    threading.Thread(target=run_job, args=(job, p), daemon=True).start()
    return jid


def load_settings():
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    except Exception:
        return {}


def send_telegram(items):
    s = load_settings()
    token, chat = s.get("token"), s.get("chat_id")
    if not (token and chat):
        raise ValueError("حط التوكن و chat id فإعدادات تيليغرام")
    sent = 0
    for i in range(0, len(items), 8):
        text = "\n\n".join(f"📰 {x['title']}\n{x['source']} · {x['date']}\n{x['link']}" for x in items[i:i + 8])
        data = urllib.parse.urlencode({"chat_id": chat, "text": text[:4000], "disable_web_page_preview": "true"}).encode()
        get(f"https://api.telegram.org/bot{token}/sendMessage", data)
        sent += len(items[i:i + 8])
        time.sleep(1)
    return sent


# ---------------------------------------------------------------- الواجهة
PAGE = r"""<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>برنامج البحث - مديونة</title>
<style>
body{font-family:system-ui,Segoe UI,Tahoma,sans-serif;margin:0;background:#f4f6f5;color:#16201d}
header{background:#0f5c4a;color:#fff;padding:14px 20px}h1{margin:0;font-size:1.3rem}
main{max-width:1100px;margin:auto;padding:16px}
.card{background:#fff;border-radius:10px;padding:14px;margin-bottom:14px;box-shadow:0 1px 3px #0001}
.g{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px}
label{font-size:.85rem;display:block}input,textarea,select{width:100%;box-sizing:border-box;padding:8px;font:inherit;border:1px solid #b9c5c0;border-radius:6px}
textarea{min-height:80px}
button{padding:9px 16px;font:inherit;border:0;border-radius:6px;background:#0f5c4a;color:#fff;cursor:pointer}
button.s{background:#e3ebe8;color:#0f5c4a}button:disabled{opacity:.5}
.chk label{display:inline-block;margin:4px 0 4px 14px}.chk input{width:auto}
table{width:100%;border-collapse:collapse;background:#fff}th,td{padding:8px;border-bottom:1px solid #e5ebe8;text-align:right;vertical-align:top;font-size:.9rem}
th{background:#eef3f1;cursor:pointer;position:sticky;top:0}
a{color:#0f5c4a}a.btn{display:inline-block;margin:3px 0 3px 6px;padding:5px 12px;background:#e3ebe8;border-radius:6px;text-decoration:none}.bar{height:8px;background:#dde6e2;border-radius:4px;overflow:hidden;margin:8px 0}.bar i{display:block;height:100%;background:#0f5c4a;width:0}
.log{font-size:.8rem;color:#8a4b00}.mut{color:#5b6b66;font-size:.85rem}
</style></head><body>
<header><h1>🔎 برنامج البحث فأخبار مديونة</h1></header><main>
<div class="card">
<label>الكلمة ولا العبارة (وحدة فكل سطر، ولا بفاصلة)
<textarea id="kw" placeholder="مثال: تيط مليل&#10;حادثة سير"></textarea></label>
<p><button class="s" id="prov">حط كلمات الإقليم</button> <span class="mut">كيعمر الخانة بالكلمات القوية من keywords.txt</span></p>
<div class="g">
<label>من تاريخ<input type="date" id="fd"></label><label>من الساعة<input type="time" id="ft" value="00:00"></label>
<label>حتى تاريخ<input type="date" id="td"></label><label>حتى الساعة<input type="time" id="tt" value="23:59"></label></div>
<div class="chk"><b>المصادر:</b>
<label><input type="checkbox" id="s_google" checked> Google News</label>
<label><input type="checkbox" id="s_bing" checked> Bing News</label>
<label><input type="checkbox" id="s_web"> بحث الويب (Bing/DuckDuckGo/Yahoo)</label>
<label><input type="checkbox" id="s_social"> فيسبوك/إنستغرام/تيك توك/X/تيليغرام</label>
<label><input type="checkbox" id="s_yt"> يوتيوب (خاص مفتاح API)</label></div>
<div class="chk"><b>افتح البحث فحساباتك:</b> <span id="open"></span>
<span class="mut">(كتحل فالمتصفح ديالك وانت داخل لحساباتك، بالكلمة الأولى والتاريخ)</span></div>
<div class="chk"><label><input type="checkbox" id="var" checked> كل الصيغ (مديونة، بمديونة، لمديونة، ومديونة)</label>
<label><input type="checkbox" id="strict" checked> صارم: الكلمة خاصها تبان فالعنوان ولا الوصف</label></div>
<p><button id="go">قلب</button> <button class="s" id="stop" disabled>وقف</button>
<span class="mut" id="msg"></span></p>
<div class="bar"><i id="pb"></i></div><div class="log" id="log"></div></div>
<div class="card"><div class="g">
<label>فلتر فالنتائج<input id="flt" placeholder="كلمة فالعنوان ولا المصدر"></label>
<div><br><button class="s" id="csv">تصدير Excel (CSV)</button> <button class="s" id="cp">نسخ الروابط</button></div></div>
<p class="mut" id="cnt">ما كاين حتى نتيجة بعد</p>
<details><summary>إعدادات تيليغرام ويوتيوب (اختياري)</summary><div class="g">
<label>Token<input id="tk" type="password" autocomplete="off"></label><label>Chat ID<input id="ci"></label><label>مفتاح YouTube API<input id="yk" type="password" autocomplete="off"></label>
<div><br><button class="s" id="sv">حفظ</button> <button class="s" id="tg">صيفط النتائج لتيليغرام</button></div></div>
<p class="mut">كيتحفظو فملف settings.json فهاد المجلد وحدو، ما كيخرجو منو.</p></details></div>
<table><thead><tr><th data-k="ts">التاريخ</th><th data-k="title">العنوان</th><th data-k="source">المصدر</th><th data-k="kw">الكلمة</th></tr></thead><tbody id="rows"></tbody></table>
</main><script>
const T="__TOKEN__",$=id=>document.getElementById(id);let rows=[],jid=null,since=0,timer=null,sort={k:"ts",d:-1};
const pad=n=>String(n).padStart(2,"0"),ymd=d=>d.getFullYear()+"-"+pad(d.getMonth()+1)+"-"+pad(d.getDate());
const today=new Date();$("td").value=ymd(today);$("fd").value=ymd(new Date(today-864e5));
async function api(p,b){const r=await fetch(p,{method:b?"POST":"GET",headers:{"X-Token":T,"Content-Type":"application/json"},body:b?JSON.stringify(b):undefined});
  const j=await r.json();if(!r.ok)throw new Error(j.error||"خطأ");return j}
function render(){const f=$("flt").value.toLowerCase();
  const out=rows.filter(r=>(r.title+" "+r.source).toLowerCase().includes(f)).sort((a,b)=>{const x=a[sort.k],y=b[sort.k];return(x>y?1:x<y?-1:0)*sort.d});
  $("cnt").textContent=out.length+" نتيجة"+(out.length!==rows.length?" (من "+rows.length+")":"");
  $("rows").replaceChildren(...out.map(r=>{const tr=document.createElement("tr"),a=document.createElement("a");a.textContent=r.title;
    if(/^https?:/.test(r.link))a.href=r.link;a.target="_blank";a.rel="noopener";
    for(const c of [r.date,null,r.source+" · "+r.engine,r.kw]){const td=document.createElement("td");if(c===null)td.append(a);else td.textContent=c;tr.append(td)}return tr}));}
document.querySelectorAll("th").forEach(th=>th.onclick=()=>{const k=th.dataset.k;sort={k,d:sort.k===k?-sort.d:-1};render()});
$("flt").oninput=render;
$("prov").onclick=async()=>{try{$("kw").value=(await api("/api/keywords")).keywords.join("\n")}catch(e){alert(e.message)}};
$("go").onclick=async()=>{rows=[];since=0;render();$("log").textContent="";$("msg").textContent="";
  const kws=$("kw").value.split(/[\n,،]+/).map(s=>s.trim()).filter(Boolean);
  try{const j=await api("/api/start",{keywords:kws,from_date:$("fd").value,from_time:$("ft").value,to_date:$("td").value,to_time:$("tt").value,
    variants:$("var").checked,strict:$("strict").checked,sources:{google:$("s_google").checked,bing_news:$("s_bing").checked,web:$("s_web").checked,social:$("s_social").checked,youtube:$("s_yt").checked}});
    jid=j.id;$("go").disabled=true;$("stop").disabled=false;timer=setInterval(poll,1200);poll()}catch(e){$("msg").textContent="⚠️ "+e.message}};
$("stop").onclick=()=>api("/api/cancel",{id:jid});
async function poll(){try{const j=await api("/api/status?id="+jid+"&since="+since);since=j.next;rows.push(...j.results);
  $("pb").style.width=(j.total?100*j.done/j.total:0)+"%";$("log").textContent=j.log.join(" | ");render();
  $("msg").textContent=j.status==="running"?"كنقلب... "+j.done+"/"+j.total:(j.status==="done"?"سالات ✅":"تأوقفات");
  if(j.status!=="running"){clearInterval(timer);$("go").disabled=false;$("stop").disabled=true}}catch(e){clearInterval(timer);$("msg").textContent="⚠️ "+e.message}}
$("csv").onclick=()=>{const q=s=>'"'+String(s).replace(/"/g,'""')+'"';
  const t="\ufeff"+["التاريخ,العنوان,المصدر,الكلمة,الرابط"].concat(rows.map(r=>[r.date,r.title,r.source,r.kw,r.link].map(q).join(","))).join("\r\n");
  const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([t],{type:"text/csv;charset=utf-8"}));a.download="resultats.csv";a.click()};
$("cp").onclick=async()=>{await navigator.clipboard.writeText(rows.map(r=>r.link).join("\n"));$("msg").textContent="تنسخات "+rows.length+" رابط"};
$("sv").onclick=async()=>{try{await api("/api/settings",{token:$("tk").value,chat_id:$("ci").value,youtube_key:$("yk").value});$("msg").textContent="تحفظات ✅"}catch(e){alert(e.message)}};
$("tg").onclick=async()=>{try{const j=await api("/api/telegram",{id:jid});$("msg").textContent="تبعتات "+j.sent+" نتيجة لتيليغرام ✅"}catch(e){alert(e.message)}};
function links(){const k=encodeURIComponent(($("kw").value.split(/[\n,،]+/).map(s=>s.trim()).find(Boolean))||"مديونة");
  const g=v=>{const[y,m,d]=v.split("-");return m+"/"+d+"/"+y},cd=$("fd").value&&$("td").value?"&tbs=cdr:1,cd_min:"+g($("fd").value)+",cd_max:"+g($("td").value):"";
  const L=[["فيسبوك","https://www.facebook.com/search/posts?q="+k],["إنستغرام","https://www.instagram.com/explore/search/keyword/?q="+k],
   ["يوتيوب","https://www.youtube.com/results?search_query="+k+"&sp=CAI%253D"],["Google أخبار","https://www.google.com/search?tbm=nws&q="+k+cd],
   ["Google","https://www.google.com/search?q="+k+cd],["X","https://x.com/search?q="+k+"&f=live"],["تيك توك","https://www.tiktok.com/search?q="+k]];
  $("open").replaceChildren(...L.map(([n,u])=>{const a=document.createElement("a");a.textContent=n;a.href=u;a.target="_blank";a.rel="noopener";a.className="btn";return a}))}
["kw","fd","td"].forEach(i=>$(i).addEventListener("input",links));links();
api("/api/settings").then(s=>{$("ci").value=s.chat_id||"";$("tk").placeholder=s.has_token?"(محفوظ)":"";$("yk").placeholder=s.has_youtube?"(محفوظ)":""}).catch(()=>{});
</script></body></html>"""


def province_keywords():
    path = ROOT / "keywords.txt"
    out = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith(("#", "?")):
                out.append(line.lstrip("@").strip())
    return out


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, obj, ctype="application/json; charset=utf-8"):
        body = obj.encode() if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def host_ok(self):
        return self.headers.get("Host", "").split(":")[0] in ("127.0.0.1", "localhost")

    def handle_any(self, method):
        if not self.host_ok():
            return self.reply(403, {"error": "forbidden"})
        u = urllib.parse.urlparse(self.path)
        if method == "GET" and u.path == "/":
            return self.reply(200, PAGE.replace("__TOKEN__", TOKEN), "text/html; charset=utf-8")
        if self.headers.get("X-Token") != TOKEN:
            return self.reply(403, {"error": "forbidden"})
        try:
            body = {}
            if method == "POST":
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
            q = urllib.parse.parse_qs(u.query)
            if u.path == "/api/keywords":
                return self.reply(200, {"keywords": province_keywords()})
            if u.path == "/api/start" and method == "POST":
                return self.reply(200, {"id": start_job(body)})
            if u.path == "/api/status":
                job = JOBS.get(q.get("id", [""])[0])
                if not job:
                    return self.reply(404, {"error": "بحث غير موجود"})
                since = int(q.get("since", ["0"])[0])
                res = job["results"][since:]
                return self.reply(200, {"status": job["status"], "done": job["done"], "total": job["total"],
                                        "log": job["log"][-6:], "results": res, "next": since + len(res)})
            if u.path == "/api/cancel" and method == "POST":
                if body.get("id") in JOBS:
                    JOBS[body["id"]]["cancel"] = True
                return self.reply(200, {"ok": True})
            if u.path == "/api/settings":
                if method == "POST":
                    s = load_settings()
                    if body.get("token"):
                        s["token"] = body["token"].strip()
                    if body.get("youtube_key"):
                        s["youtube_key"] = body["youtube_key"].strip()
                    s["chat_id"] = str(body.get("chat_id", "")).strip()
                    SETTINGS.write_text(json.dumps(s), encoding="utf-8")
                s = load_settings()
                return self.reply(200, {"chat_id": s.get("chat_id", ""), "has_token": bool(s.get("token")), "has_youtube": bool(s.get("youtube_key"))})
            if u.path == "/api/telegram" and method == "POST":
                job = JOBS.get(body.get("id"))
                if not job:
                    return self.reply(404, {"error": "بحث غير موجود"})
                items = sorted(job["results"], key=lambda r: -r["ts"])[:40]
                return self.reply(200, {"sent": send_telegram(items)})
            return self.reply(404, {"error": "not found"})
        except ValueError as e:
            return self.reply(400, {"error": str(e)})
        except Exception as e:
            return self.reply(500, {"error": f"{type(e).__name__}: {e}"})

    def do_GET(self):
        self.handle_any("GET")

    def do_POST(self):
        self.handle_any("POST")


def main():
    port = 8765
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError:
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    print(f"البرنامج خدام: {url}\nما تسدش هاد النافذة ما دمتي كتقلب. (Ctrl+C باش توقف)")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
