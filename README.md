# أخبار إقليم مديونة : طريقة التشغيل (مرة وحدة)

1. دير حساب فـ github.com، ومن بعد New repository (خليه Public).
2. حط فيه الملفات كاملين بنفس الترتيب. انتبه: المجلد `.github` كيكون مخبي فالحاسوب؛ إلا ما طلعش، دير Add file > Create new file وسميه `.github/workflows/veille.yml` ولصق المحتوى.
3. الإشعارات: فتيليغرام قلب على @BotFather، صيفط /newbot وخود الـ token. صيفط أي ميساج للبوت ديالك، ومن بعد حل
   `https://api.telegram.org/bot<TOKEN>/getUpdates` وخود الرقم اللي فـ `chat` > `id`.
4. فـ Settings > Secrets and variables > Actions زيد: `TELEGRAM_TOKEN` و `TELEGRAM_CHAT_ID`.
   (اختياري) `YOUTUBE_API_KEY` من console.cloud.google.com بعد تفعيل YouTube Data API v3.
5. فـ Settings > Pages: Source = Deploy from a branch، الفرع main والمجلد /docs.
6. فـ Actions: فعّل الـ workflows، اختار veille ثم Run workflow.
7. حل الرابط اللي عطاك Pages. فالتيليفون: القائمة > Add to Home screen. فالحاسوب: Install.

## زيادة مصادر
فـ `config.json`: زيد روابط RSS ديال الجرائد فـ `rss`، وأسماء قنوات تيليغرام العمومية (بلا @) فـ `telegram_channels`.

ما تحط حتى كلمة سر ولا token وسط الملفات، غير فـ Secrets.

## الكلمات المفتاحية (keywords.txt)
- البحث كيعتمد على `keywords.txt`: سطر لكل كلمة. كلمة عادية = قوية، `@كلمة` = اسم منطقة، `?كلمة` = ضعيفة (ما كتقبلش غير مع اسم منطقة).
- كل كلمة كتقلب عليها Google News و Bing News بجميع الصيغ (مديونة، بمديونة، لمديونة، ومديونة).
- نفس الخبر من مصادر مختلفة كيتبعت كلو؛ غير نفس الرابط كيتحيد.
- الحد الأقصى 40 إشعار فكل دورة، والباقي كيتبعت فالدورة الجاية.

## مصادر البحث
Google News، Bing News، بحث الويب (Bing وDuckDuckGo وYahoo)، بحث على فيسبوك/إنستغرام/تيك توك/X/تيليغرام عبر `site:`، مواقع RSS فـ `config.json`، قنوات تيليغرام، YouTube، وGoogle CSE (اختياري: Secrets `GOOGLE_API_KEY` و`GOOGLE_CSE_ID`).
المصادر اللي كتفشل كتتكتب فسجل الـ workflow بعبارة "مشكل فالمصدر".
