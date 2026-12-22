# بوت أخبار إقليم مديونة (تيليغرام)

كيقلب على الكلمات اللي فـ `keywords.txt` وكيصيفط ليك النتائج الجديدة فقط فـ تيليغرام (بلا تكرار).

## المصادر
| المصدر | كيفاش | محتاج مفتاح؟ |
|---|---|---|
| Google News + Bing News | RSS لكل كلمة (مع صيغ بمديونة/لمديونة/ومديونة)، آخر 3 أيام | لا |
| مواقع RSS | `feeds.txt`: خاصك تزيد المواقع اللي كتتبع | لا |
| قنوات تيليغرام عمومية | قراءة `t.me/s/<channel>` وفلترة بالكلمات | لا (خاصك تحدد القنوات فـ `TELEGRAM_CHANNELS`) |
| فيسبوك / إنستغرام / تيليغرام عبر Google | `site:facebook.com` ... عبر Google Programmable Search | نعم (مجاني حتى 100 طلب فاليوم) |

> فيسبوك وإنستغرام ما عندهمش API مفتوح للبحث فـ المنشورات العمومية. لهذا السبب البحث فيهم كيتدار عبر Google، وكيلقط غير الصفحات/المنشورات العمومية اللي Google فهرسها. ما غاديش يجيب كلشي ولا المجموعات الخاصة.

## التركيب
1. فتح `@BotFather` فـ تيليغرام ← `/newbot` ← خود التوكن.
2. `pip install -r requirements.txt` (Python 3.10+).
3. `cp .env.example .env` وحط التوكن.
4. `python bot.py` ثم صيفط `/start` للبوت.

## تفعيل البحث فـ فيسبوك/إنستغرام/تيليغرام (اختياري)
1. https://programmablesearchengine.google.com ← أنشئ محرك بحث وفعّل **Search the entire web** ← خود `Search engine ID` (هو `GOOGLE_CSE_ID`).
2. https://console.cloud.google.com ← فعّل **Custom Search API** ← أنشئ API key (هو `GOOGLE_API_KEY`).
3. الحصة المجانية 100 طلب فاليوم؛ الإعداد الافتراضي (كل 8 ساعات) كيبقى داخلها.

## الأوامر
`/start` `/now` (قلب دابا) `/debug` (شحال كيجيب كل مصدر بلا إرسال) `/keywords` `/status`

## الكلمات المفتاحية
- كلمة عادية = قوية. `@كلمة` = اسم منطقة. `?كلمة` = ضعيفة (كتتبعت غير إلا كان معاها اسم منطقة)، مثل: البساتين، الليمونة، الرشاد.
- ما خاصكش تزيد صيغ "ب" (بمديونة، بالهراويين...) حيت كتتلقط أوتوماتيكيا.
- بدل الملف وما كاين حتى حاجة تعاود تشغل: كيتقرا فكل دورة.

## تشغيل دائم (VPS / Raspberry Pi)
```
[Unit]
Description=Mediouna bot
After=network.target

[Service]
WorkingDirectory=/opt/mediouna-bot
ExecStart=/usr/bin/python3 bot.py
Restart=always

[Install]
WantedBy=multi-user.target
```
