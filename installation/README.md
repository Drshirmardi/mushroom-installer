# نصب و مدیریت سرور Mushroom

نصاب مستقل برای **Ubuntu Server 24.04 LTS (Noble) و 26.04 LTS (Resolute) روی x86_64/amd64**، محیط توسعهٔ مشترک و production واقعی است. به clone ریپوی خصوصی، Node روی host یا توکن دائمی GitHub نیاز ندارد. نصب، سرور را آماده می‌کند؛ اولین اجرای پروژه از GitHub Actions انجام می‌شود. نصب تازهٔ Docker از مخزن رسمی با نام انتشار همان میزبان انجام می‌شود. نصاب Engine موجود را طبق مسیر سازگاری Compose حفظ می‌کند. ARM در این نسخه پشتیبانی نمی‌شود، چون pipeline فعلی ایمیج‌ها را روی runner استاندارد amd64 می‌سازد.

## دریافت و به‌روزرسانی عمومی

روش اصلی نصب یا جایگزینی ابزار قدیمی، فرمان کوتاه [صفحهٔ اصلی](../README.md) است. این مسیر فایل‌های نصاب را به نسخهٔ مشخص منتقل می‌کند و روی سرور نصب‌شده پنل را باز می‌کند. برای دریافت ابزار بدون اجرای پنل یا راه‌اندازی از `--no-run` استفاده کنید.

فرمان‌های `sudo mushroom --version`، `sudo mushroom update --check`، `sudo mushroom update` و `sudo mushroom update --version v1.0.12` نسخهٔ ابزار را مدیریت می‌کنند. برگشت به نسخهٔ قدیمی‌تر تأیید صریح می‌خواهد؛ برای اجرای غیرتعاملیِ همین انتخاب، `--yes` را اضافه کنید. قطع اینترنت مانع کار پنل و عملیات معمول نیست. آپدیت ابزار باعث استقرار مجدد برنامه یا تغییر سکرت‌های محیط نمی‌شود.

## ساخت و انتقال دستی بسته

در ریشهٔ همین repository روی سیستم خودتان:

```console
python installation/build.py --version v1.0.1
```

برای بستهٔ قابل نصب، شمارهٔ نسخهٔ صریح و یکتا انتخاب کنید؛ خروجی پیش‌فرض `development` فقط برای بررسی ساخت است.

دو فایل اصلی در `installation/dist/` تولید می‌شود: `mushroom-installer.tar.gz` و checksum آن با پسوند `.sha256`. هر دو را با روش امن به سرور منتقل کنید. آرشیو با فهرست مجاز صریح ساخته می‌شود؛ `.env`ها، سورس خصوصی برنامه‌ها، کلیدها و فایل‌های خروجی داخل آن نیستند. checksum را از همین کانال معتبر دریافت کنید.

روی سرور:

```bash
sha256sum --check mushroom-installer.tar.gz.sha256
tar -xzf mushroom-installer.tar.gz
cd mushroom-installer
sudo bash installation/install.sh
```

برای آزمون نسخهٔ PR، بستهٔ `installer-candidate` را از اجرای **Installer checks** دریافت و استخراج کنید. فایل `install.sh` همراه بسته همان bootstrap انتشار است و checksum را قبل از نصب بررسی می‌کند:

```bash
sudo bash ./install.sh --archive ./mushroom-installer.tar.gz --no-run
sudo mushroom
```

در Termius و سایر کلاینت‌های SSH از encoding برابر **UTF-8** استفاده کنید. نسخهٔ فعلی ورودی ناخوانا را
بدون نمایش مقدارش رد می‌کند و همان سؤال را دوباره می‌پرسد؛ رمزها نیز همین کنترل را دارند و بایت خراب
به کاراکتر جایگزین تبدیل نمی‌شود. مقدار را دوباره تایپ کنید. در صورت قطع ورودی، اتصال SSH را باز کرده
و نصب را دوباره اجرا کنید. خطاهای غیرمنتظره فقط نوع، شماره خط و در خطاهای سیستم شمارهٔ errno را گزارش
می‌کنند؛ برای عیب‌یابی همان کد را ارسال کنید، نه سکرت یا فایل تنظیمات کامل.

برای جایگزینی بستهٔ قدیمی روی سرور، دو فایل تازهٔ آرشیو/checksum را در `/root` بارگذاری کنید و اجرا کنید:

```bash
cd /root
sha256sum --check mushroom-installer.tar.gz.sha256 &&
tar -xzf mushroom-installer.tar.gz &&
bash /root/mushroom-installer/installation/install.sh
```

فایل‌های وضعیت و سکرت‌های موجود بیرون از پوشهٔ آرشیو هستند؛ برای رفع خطای ورودی آن‌ها را حذف نکنید.

اگر نسخهٔ قبلی بعد از نصب Docker در `allocate_networks` با `NoneType` متوقف شد، علت تنظیمات خالی
شبکه‌های پیش‌فرض `host` و `none` است. نسخهٔ فعلی این حالت را پوشش می‌دهد. برای همین اصلاح می‌توانید
فقط فایل تازهٔ `installation/manager.py` را روی فایل هم‌نام داخل بستهٔ سرور جایگزین و همان launcher را
دوباره اجرا کنید. مرحلهٔ پکیج‌ها در وضعیت ذخیره شده و تکرار نمی‌شود؛ شبکه‌ها یا سکرت‌ها را حذف نکنید.

برای VPS انتشار، **Production** فقط محیط production را آماده می‌کند. برای VPS آزمایش، **Testing** محیط‌های dev و staging را با دیتابیس‌ها و تنظیمات مستقل آماده می‌کند. گزینه‌های **Dev** و **Staging** هر محیط را جدا نصب می‌کنند. با گزینهٔ افزودن محیط در پنل می‌توانید محیط آزمایشی دوم را روی همان VPS تکمیل کنید. نصب‌های ترکیبی موجود قابل ادامه‌اند و افزودن محیط میان دو نقش روی VPS موجود رد می‌شود. در Production پیش‌فرض PostgreSQL خارجی نسخهٔ ۱۶ یا بالاتر با TLS است. PostgreSQL خصوصی Docker روی همان VPS نیز قابل انتخاب است.

## سؤال‌ها و خروجی‌ها

نصاب محیط، دامنه‌ها، IP عمومی IPv4، پورت SSH فعلی، مخزن خصوصی، نام کاربری GitHub تأییدکننده، ایمیل گواهی، حالت پیامک/پرداخت، بکاپ و نسخهٔ PostgreSQL را می‌پرسد. سپس برای هر محیط مشخصات کلینیک و مدیر اولیه را می‌گیرد. production علاوه بر این به URL مخفی PostgreSQL و مسیر سند رضایت تأییدشده نیاز دارد. رمز مدیر حداقل ۱۵ و حداکثر ۱۲۸ نویسه است و در اولین استقرار با سیاست واقعی برنامه کنترل می‌شود.

پیش‌فرض دامنه‌ها برای `example.com`:

| محیط | وب | اپ | داشبورد | API |
|---|---|---|---|---|
| production | example.com | app.example.com | dashboard.example.com | api.example.com |
| staging | staging.example.com | staging-app.example.com | staging-dashboard.example.com | staging-api.example.com |
| dev | dev.example.com | dev-app.example.com | dev-dashboard.example.com | dev-api.example.com |

همه قابل تغییر هستند. این نسخه مستقیماً با A record و IPv4 کار می‌کند: رکوردها باید DNS-only باشند و AAAA ناسازگار نداشته باشند. کنترل‌پنل DNS بیرون از سرور است؛ نصاب رکوردهای لازم را اعلام می‌کند، صحت آن‌ها را بررسی می‌کند و تا آماده‌شدنشان موفقیت اعلام نمی‌کند. بعد از تنظیم DNS دوباره همان فرمان نصب را اجرا کنید. Caddy صدور/تمدید گواهی و WebSocket را مدیریت می‌کند. برای CDN، DNS API، wildcard و DNS challenge پروفایل جدا لازم است.

پورت‌های برنامه و subnetهای Docker پیش از نصب بررسی می‌شوند؛ در نصب جدید در صورت تداخل، بلوک آزاد انتخاب و
در تنظیمات همان محیط ثبت می‌شود. سرویس یا شبکهٔ پروژهٔ دیگری متوقف یا حذف نمی‌شود.

بررسی اولیهٔ منابع، برای پروفایل دارای dev سرور کلاس ۴ GiB و برای پروفایل بدون dev کلاس ۲ GiB در نظر می‌گیرد.
برای تفاوت واحد ظرفیت و حافظهٔ رزروشده، حداقل رم قابل مشاهدهٔ Linux برابر ۹۰٪ این مقدار است؛ بنابراین
نمایش ۳٫۸ GiB روی سرور کلاس ۴ گیگ مانع نصب نیست. معیار `MemTotal` است و swap جایگزین آن نمی‌شود.
حداقل فضای خالی دیسک همچنان ۱۰ GiB است.

اگر Docker را همین نصاب نصب کند، `/etc/docker/daemon.json` با `max-size=10m` و `max-file=5` نوشته و Docker
یک بار ری‌استارت می‌شود تا لاگ کانتینرها روی دیسک ۱۰ گیگی جمع نشود. اگر `daemon.json` از قبل وجود داشته
باشد بازنویسی نمی‌شود؛ روی سروری که موتور Docker آن قبلاً نصب شده، تنظیم چرخش لاگ به اپراتور واگذار
می‌شود و نصاب پیام یادآوری چاپ می‌کند.
 عبور از این بررسی، تضمین ظرفیت زیر بار یا اجرای هم‌زمان همهٔ محیط‌ها نیست.

نصاب سرویس‌های موجود روی ۸۰/۴۴۳ و Caddyfile سفارشی را بازنویسی نمی‌کند. اگر Caddy از قبل دارید، import اعلام‌شده را در فایل خود وارد کنید و سپس نصب را ادامه دهید. پورت SSH تغییر نمی‌کند؛ پیش از فعال‌شدن firewall، گوش‌دادن پورت انتخاب‌شده بررسی می‌شود و قانون همان پورت اضافه می‌شود. قوانین موجود firewall حذف نمی‌شوند. محدودیت شبکهٔ پنل VPS هم باید SSH و ۸۰/۴۴۳ را اجازه دهد.

ابزار و templateهای لازم در `/opt/mushroom-installer/` نصب می‌شوند و پس از نصب می‌توان از `sudo mushroom ...` استفاده کرد. وضعیت مراحل در `/etc/mushroom/installation.json` است. اجرای مجدد سکرت، رمز مدیر یا تنظیمات موجود را جایگزین نمی‌کند؛ فایل مفقود یا نامعتبر باید بررسی شود. برای تغییر تنظیمات runtime موجود، فایل عمومی همان محیط را اصلاح کنید و workflow مربوط را اجرا کنید؛ تغییر کلید رمزنگاری از مسیر rotation مستند انجام شود.

## راه‌اندازی ارتباطات و ارتقای نصب قبلی

راه‌اندازی MiroTalk اختیاری است. برای پیکربندی ارتباطات، یک فایل profile خصوصی با مقادیر `CHAT_*` بسازید و فرمان زیر را اجرا کنید:

```bash
sudo mushroom setup-chat --environment dev --communications-env /secure/path/communications.env
```

نصاب فایل `communications.compose.yaml`، دیتابیس اختصاصی ارتباطات و تنظیمات proxy مربوط به MiroTalk را آماده می‌کند. برای تنظیم تعاملی، `sudo mushroom setup-chat --environment dev` را اجرا کنید. پس از deploy، وضعیت را با `sudo mushroom doctor` بررسی کنید.

ارتقای نصاب دیگر سرویس یا compose قدیمی چت را آماده نمی‌کند. داده‌ها و credentialهای موجود در فایل‌های محیط حفظ می‌شوند؛ برای راه‌اندازی مجدد MiroTalk، profile ارتباطات را بررسی و فرمان بالا را اجرا کنید.

## فایل‌های هر محیط

```text
/home/mushroom-deploy/mushroom/dev/
/home/mushroom-deploy/mushroom/staging/
/home/mushroom-prod/mushroom/production/
  runtime.env                 تنظیمات عمومی
  network.yaml                شبکهٔ اختصاصی و gateway مشخص proxy
  secrets/                    سکرت‌های محیط
  bootstrap/first-run.json    فقط تا اولین ساخت موفق مدیر
  bootstrap/complete          نشانگر موفقیت bootstrap
  consent-policy.json         فقط production، سند تأییدشدهٔ مالک
  releases/                   نسخه‌های immutable؛ پس از CD
  state/                      نسخهٔ جاری/قبلی؛ پس از CD
```

سکرت‌ها با دسترسی 0600 ساخته می‌شوند. helper انتشار برای Distroless، فقط گروه runtime لازم را با 0640 مجاز می‌کند؛ مقادیر world-readable نمی‌شوند. رمز مدیر فقط به helper یک‌باره mount می‌شود، وارد runtime عادی API، GitHub یا log نمی‌شود و پس از ساخت موفق از سرور حذف می‌شود. bootstrap کلینیک/مدیر را transactionally ایجاد می‌کند؛ retry رمز را عوض نمی‌کند و وجود کاربر قبلی یا مدیر متفاوت را رد می‌کند. دادهٔ پزشکی/فروشگاهی یا رضایت‌نامهٔ ساختگی production seed نمی‌شود. دادهٔ نمونه فقط در dev باقی می‌ماند.

مدیر اولیه با شمارهٔ واردشده هنگام نصب ساخته می‌شود و هم‌زمان عضویت همان کلینیک را برای دسترسی‌های محدود به کلینیک، از جمله کنترل کیف پول، دریافت می‌کند. حساب، نقش، عضویت و audit در یک تراکنش ثبت می‌شوند؛ هیچ شماره یا شناسهٔ مدیر ثابتی وجود ندارد. اجرای مجدد روی حساب موجود، رمز یا عضویت‌های بعداً تغییرکرده را بازنویسی نمی‌کند؛ اصلاح دسترسی حساب‌های نصب‌شدهٔ قبلی باید جداگانه و با تأیید مالک انجام شود.

سند رضایت production باید دقیقاً قرارداد `apps/api/prisma/manage-consent-policy.mjs` را داشته باشد: `schemaVersion: 1`، `policyKey: MEDICAL_INTAKE_PROCESSING`، `versionNumber` مثبت، `locale: fa-IR`، عنوان و body تأییدشده، `contentHash` برابر SHA-256 بایت‌های UTF-8 خود body و `allowedEnvironments` شامل `production`. فایل rehearsal قابل استفادهٔ production نیست. این سند را مالک پیش از نصب آماده و جداگانه منتقل می‌کند؛ نصاب متن حقوقی تولید نمی‌کند. دیگر رضایت‌ها و تنظیمات محتوایی محصول همچنان از مسیرهای مدیریتی مربوط منتشر می‌شوند.

## اتصال دستی GitHub

بعد از آماده‌شدن DNS/TLS روی همان VPS:

```bash
sudo mushroom doctor
sudo mushroom github
```

گزارش `/etc/mushroom/github/GITHUB-SETUP.txt` فقط تنظیمات محیط‌های همین VPS را نشان می‌دهد. خود نصاب در GitHub چیزی نمی‌نویسد. کلید خصوصی چاپ نمی‌شود و کلید میزبان از همان سرور تهیه می‌شود. fingerprint را قبل از ثبت در GitHub از کانال معتبر تطبیق دهید.

Repository Secrets برای dev/staging:

- `VPS_HOST`
- `VPS_USER`
- `VPS_SSH_PRIVATE_KEY`
- `VPS_KNOWN_HOSTS`

Secrets محیط محافظت‌شدهٔ `production` در GitHub:

- `PRODUCTION_VPS_HOST`
- `PRODUCTION_VPS_USER`
- `PRODUCTION_VPS_SSH_PRIVATE_KEY`
- `PRODUCTION_VPS_KNOWN_HOSTS`

پورت SSH در Repository Variables با `VPS_PORT` برای Testing و `PRODUCTION_VPS_PORT` برای Production ثبت می‌شود. `RELEASE_APPROVER` مربوط به Staging است. برای Production، متغیر `PRODUCTION_OWNER_ID` را با شناسهٔ عددی تأییدشدهٔ مالک در Environment `production` تنظیم کنید. مالک پس از آزمون دسترسی و سلامت مقصد تصمیم می‌گیرد `VPS_DEV_CD_ENABLED`، `VPS_CD_ENABLED` یا `PRODUCTION_CD_ENABLED` و `PRODUCTION_APPROVAL_DEPLOY_ENABLED` برای همان مسیر فعال شوند. مقدارهای VPS دیگر را حفظ کنید.

نصب Production مستقل از همان `deploy/vps/install-production-command.sh` مخزن اصلی استفاده می‌کند. کاربر CI، `mushroom-prod-ci`، با کلید اختصاصی فقط فرمان اجباری استقرار را دارد. `mushroom-prod` کاربر runtime برای عملیات محلی باقی می‌ماند. ارتقای ابزار کلیدها و دسترسی موجود را جابه‌جا نمی‌کند. اگر قبلاً فرمان محدود با کلید اپراتور نصب شده، نصاب آن را حفظ می‌کند. بعد از نصب، ممنوعیت Shell، SCP و دسترسی Docker را روی حساب CI بررسی کنید و پیش از فعال‌سازی Production، کلیدهای قدیمی Actions را از حساب runtime بازنشسته کنید. روی میزبان ترکیبی قدیمی، اول محیط Testing را جدا کنید. نصب کلید اختیاری Production Preflight مرحلهٔ مستقل قرارداد مخزن اصلی است.

پرچم‌ها را بعد از موفقیت `doctor` فعال کنید. GitHub Actions برای checkout ریپوی خصوصی و pull ایمیج‌های خصوصی از `GITHUB_TOKEN` کوتاه‌عمر با permission لازم استفاده می‌کند؛ PAT دائمی روی VPS قرار نمی‌گیرد. packageهای GHCR خصوصی و قابل دسترسی از Actions همین repository باشند. مقدارهای برنامه مانند JWT، رمز دیتابیس و کلیدهای پیامک/پرداخت روی سرور باقی می‌مانند. دسترسی نوشتن به branch/workflow و مقدار `RELEASE_APPROVER` را فقط به افراد مجاز بدهید.

پس از ثبت مقادیر:

1. dev: در Actions، `Sync shared dev VPS` را روی branch `dev` اجرا کنید؛ pushهای بعدی همان branch sync می‌شوند.
2. staging: merge/push روی `main`، سپس CI موفق و `Release and stage`؛ چهار ایمیج ساخته و بررسی می‌شوند و manifest ثبت می‌شود.
3. production: در حالت پیش‌فرض، `Deploy production` را اجرا و `release_run_id` همان اجرای موفق staging را وارد کنید. فقط `RELEASE_APPROVER` می‌تواند دستی منتشر کند. در صورت انتخاب صریح حالت automatic و تنظیم متغیر مربوط، هر staging موفق روی main خودکار همان digestها را به production می‌فرستد؛ staging ناموفق یا خارج از مخزن/branch مجاز منتشر نمی‌شود.
4. پس از استقرار: `sudo mushroom verify` سلامت بیرونی HTTPS را بررسی می‌کند. آزمون واقعی ورود، providerها و پذیرش محصول همچنان جداست.

ثبت Secret به‌تنهایی workflow را اجرا نمی‌کند. انتشار production به‌صورت پیش‌فرض تأیید دستی دارد و حالت خودکار باید هنگام نصب و در GitHub صریحاً فعال شود. rollback از workflow `Production rollback` برای production و `Application rollback` برای rehearsal انجام می‌شود؛ فقط برنامه به ایمیج قبلی برمی‌گردد و دیتابیس reset نمی‌شود. در این توپولوژی تک‌میزبان، zero-downtime تضمین نشده است.

زنجیرهٔ خودکار `CI → Release and stage → Deploy production` از رویداد رسمی
[`workflow_run`](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_run)
استفاده می‌کند؛ فایل workflow باید در branch پیش‌فرض وجود داشته باشد.

بعد از تست دسترسی Actions، کپی خصوصی تحویل را از مسیر اعلام‌شده حذف کنید؛ فایل `.pub` را نگه دارید. نصب مجدد کلید عمومی موجود را حفظ می‌کند و کلید تازه‌ای برای آن حساب نمی‌سازد. تعویض عمدی کلید SSH/رمزنگاری باید با مسیر rotation و به‌روزرسانی هماهنگ GitHub انجام شود.

## پنل تعاملی

اگر نصب قبلاً انجام شده باشد، اجرای ابزار **بدون آرگومان** یک پنل متنی کوتاه باز می‌کند:

```bash
sudo mushroom
```

روی سرور تازه که `/etc/mushroom/installation.json` ندارد، همین فرمان همان نصب اولیه را شروع می‌کند.
پنل منطق تازه‌ای ندارد؛ هر گزینه فقط زیرفرمان موجود را صدا می‌زند، پس رفتار CLI و پنل یکی است:

| کلید | عمل در پنل | برابر CLI |
|---|---|---|
| `1` | وضعیت کانتینرها | `sudo mushroom status --environment <env>` |
| `2` | ۱۰۰ خط آخر لاگ | `sudo mushroom logs --environment <env>` |
| `3` | بررسی‌های سلامت | `sudo mushroom doctor` |
| `4` | راه‌اندازی دوبارهٔ محیط | `sudo mushroom restart --environment <env>` |
| `5` | راه‌اندازی اختیاری MiroTalk | `sudo mushroom setup-chat --environment <env>` |
| `6` | تغییر دامنه/runtime | `sudo mushroom configure --environment <env>` |
| `7` | ذخیره‌سازی تصاویر محیط انتخاب‌شده | `sudo mushroom setup-storage --environment <environment>` |
| `8` | بکاپ رمزنگاری‌شدهٔ فوری | `sudo mushroom backup --environment <env>` |
| `9` | خلاصهٔ اتصال GitHub | `sudo mushroom github` |
| `10` | اعمال دوبارهٔ پروکسی/TLS | بازتولید `mushroom.caddy` و reload کدی |
| `11` | ادامهٔ نصب | `sudo mushroom install` |
| `12` | تنظیم GA4 محیط انتخاب‌شده | `sudo mushroom setup-analytics --environment <env>` |
| `13` | تنظیم ورود مینی‌اپ بله Dev | `sudo mushroom setup-bale --environment dev` |
| `14` | ثبت Webhook بله پس از استقرار | `sudo mushroom register-bale-webhook --environment dev` |
| `q` | خروج | — |

قواعد ایمنی پنل:

- فقط در ترمینال واقعی (TTY) بالا می‌آید؛ در اجرای غیرتعاملی/اسکریپتی با پیام روشن رد می‌شود و باید
  از زیرفرمان استفاده کنید.
- گزینه‌های `4`، `5`، `10` و `11` پیش از اجرا **تأیید تایپی** نام محیط (یا عبارت `install` برای
  نصب کامل) می‌خواهند؛ تأیید اشتباه هیچ تغییری ایجاد نمی‌کند.
- هر انتخاب با زمان، شناسهٔ گزینه و محیط در `/etc/mushroom/panel.log` با دسترسی `0600` ثبت می‌شود.
  هیچ مقدار سکرت نوشته یا روی صفحه نمایش داده نمی‌شود؛ پنل فقط نشانگرهای آماده‌سازی و استقرار
  (`runtime.env`، `state/current`، `state/chat.initialized`، `bootstrap/first-run.json`) و حالت
  ذخیره‌سازی را می‌خواند.
- برچسب‌ها انگلیسی و ASCII هستند تا در ترمینال‌های بدون پشتیبانی راست‌به‌چپ سالم بمانند؛ توضیح فارسی
  همین بخش است.

## مدیریت و بکاپ

```bash
sudo mushroom status --environment dev
sudo mushroom logs --environment production
sudo mushroom restart --environment production
sudo mushroom configure --environment dev
sudo mushroom setup-storage --environment dev
sudo mushroom setup-analytics --environment dev
sudo mushroom setup-bale --environment dev
sudo mushroom register-bale-webhook --environment dev
sudo mushroom backup --environment production
sudo mushroom restore --environment production --archive /var/backups/mushroom/production/BACKUP.dump.age --target-url-file /root/restore-test-url
```

فرمان `configure` اتصال SSH، دامنه‌ها و حالت‌های runtime را تعاملی تنظیم می‌کند؛ برای اصلاح فقط اطلاعات اتصال،
آن را بدون `--environment` اجرا کنید. تنظیمات دامنه پیش از ذخیره با DNS بررسی می‌شود. در dev، انتخاب فضای
ذخیره‌سازی و دریافت مخفی کلیدهای آن هم در همین فرمان است. پس از تغییر runtime، workflow همان محیط را
اجرا کنید تا کانتینرها تنظیم تازه را بگیرند.

## تنظیم امن GA4 برای هر محیط

پس از نصب نسخهٔ به‌روز نصاب، محیط آماده را انتخاب کنید؛ مثلاً
`sudo mushroom setup-analytics --environment production` یا گزینهٔ ۱۲ پنل. برای هر محیط
جداگانه `disabled`، `browser` یا `server` را انتخاب کنید. Measurement ID و API Secret باید
متعلق به همان محیط باشند؛ استریم Dev را برای Production استفاده نکنید. DebugView هم جداگانه
پرسیده می‌شود و به‌صورت پیش‌فرض خاموش است.

در حالت `server`، API Secret همان استریم از ورودی مخفی دریافت می‌شود و در فایل
`<ENV_ROOT>/secrets/ga4_api_secret` با دسترسی خصوصی ذخیره می‌شود.
Secret در `runtime.env`، وضعیت نصاب، آرگومان فرمان، Git یا خروجی نوشته نمی‌شود.
Secret موجود بدون انتخاب صریح جایگزین نمی‌شود؛ غیرفعال‌کردن آنالیتیکس فایل را حذف نمی‌کند.

در حالت `server`، هر انتشار یک کپی خصوصی مخصوص همان نسخه می‌سازد تا rollback هم Secret
همان نسخه را داشته باشد. در حالت `browser` فقط Measurement ID عمومی منتشر می‌شود.
پس از ذخیره، workflow انتشار همان محیط را دوباره اجرا کنید؛ برای Production از workflow
انتشار Production استفاده کنید. صرفاً `restart` تنظیمات Compose جدید را وارد کانتینر موجود
نمی‌کند. دریافت واقعی رویدادها را در property همان محیط بررسی کنید؛ موفقیت نصاب به‌تنهایی
دریافت در GA4 را ثابت نمی‌کند.

## فعال‌سازی امن Bale Mini App در محیط Dev

این قابلیت **فقط برای Dev** است و در زمان نصب اولیه به‌صورت پیش‌فرض خاموش باقی می‌ماند.
کاربر بله مستقیماً وارد `apps/app/bale` می‌شود؛ `apps/web` در مسیر ورود نیست.
ابتدا باید نسخهٔ اپلیکیشن شامل Bale Auth و مهاجرت مربوطه روی Dev مستقر شده باشد.

پس از انتشار و نصب نسخهٔ جدید همین Installer:

```bash
sudo mushroom update --check
sudo mushroom update
sudo mushroom setup-bale --environment dev
```

یا در پنل `sudo mushroom` گزینهٔ ۱۳ را انتخاب کنید. پنل این مقادیر را دریافت می‌کند:
حالت `disabled/enabled`، نام کاربری عمومی بازو و **توکن بازو از ورودی مخفی**.
یک Secret مستقلِ Webhook را خودش با تصادف امن می‌سازد و بدون تأیید صریح
توکن قبلی را جایگزین نمی‌کند. مقادیر خصوصی در
`<DEV_ROOT>/secrets/bale_bot_token` و
`<DEV_ROOT>/secrets/bale_webhook_secret`
با مجوز `0600` ذخیره می‌شوند؛ فقط نام عمومی بازو، فلگ و مسیر فایل‌ها در
`runtime.env` قرار دارند و هیچ Secretای وارد `installation.json` نمی‌شود.

در BotFather بله، آدرس **مینی‌اپ اصلی** را
`https://<public-dev-app-host>/bale` تنظیم کنید.
سپس workflow **Sync shared dev VPS** را مجدداً اجرا کنید؛ تغییر فلگ یا فایل Secret
باید باعث بازآفرینی کانتینر API شود. `docker compose restart` به‌تنهایی
برای اعمال environment جدید کافی نیست.

پس از آماده‌بودن API و HTTPS، با فرمان زیر Webhook را ثبت کنید:

```bash
sudo mushroom register-bale-webhook --environment dev
```

یا در پنل گزینهٔ ۱۴ را با تأیید صریح انتخاب کنید. Installer ابتدا
`getWebhookInfo` بله را بررسی می‌کند. اگر Webhook فعلی به مسیر دیگری وصل باشد،
**بدون جایگزینی** متوقف می‌شود؛ برای بازوی مشترک باید ابتدا مسیر دریافت پیام
و forwarding طراحی شود. اگر Webhookی ثبت نشده باشد، با رضایت صریح `setWebhook`
را اجرا و وضعیت جدید را دوباره بررسی می‌کند. آدرس کامل Webhook حاوی Secret است
و در خروجی پنل، فایل‌های لاگ یا state نشان داده نمی‌شود.

فرمان `sudo mushroom doctor` در صورت فعال بودن بله، تنظیمات HTTPS، Origin مجاز، مسیر فایل‌ها، فرمت Secretها و مجوز `0600` را به‌صورت محلی بررسی می‌کند؛ این بررسی به‌معنای تأیید ثبت واقعی Webhook نیست.

در نسخهٔ وب بله، مینی‌اپ در iframe اجرا می‌شود و Cookie فعلی API با
`SameSite=Lax` ممکن است برای Refresh ماندگار نباشد. تا پیش از آزمایش
روی **بله اندروید و بله وب**، موفقیت ورود/تمدید نشست را تأیید نکنید.
همچنین Secret URL نباید در لاگ‌های Caddy، CDN و پروکسی منتشر شود.

برای خاموش‌کردن، `setup-bale` را دوباره اجرا و `disabled` انتخاب کنید
و Dev را مجدداً deploy کنید. این کار **کلیدها را پاک نمی‌کند** و
Webhook راه‌دور را هم حذف نمی‌کند؛ اگر قبلاً ثبت شده، دریافت پیام‌های آن
باید جداگانه مدیریت شود. بازویی که با `getUpdates` کار می‌کند نیز
نباید بدون هماهنگی به Webhook منتقل شود.

**تست پذیرش:** امضای `initData`، تأیید `requestContact` توسط سرور،
ورود کاربر جدید، اتصال امن کاربر قبلی با OTP، اجرای مجدد در وب و اندروید،
تمدید نشست، مسیرهای رزرو و پرداخت. این تنظیمات به‌خودی‌خود اثبات
کارکرد عملی Mini App نیستند.

## انتخاب Cloudflare یا آروان برای تصاویر

نصب اولیهٔ dev و `configure --environment dev` اکنون این سه انتخاب را می‌پرسند:

| انتخاب | سرویس | تنظیمات و فایل کلید |
| --- | --- | --- |
| `disabled` | غیرفعال | پیش‌فرض؛ فایل‌های قبلی حفظ می‌شوند |
| `r2` | Cloudflare R2 | `R2_*` و `secrets/r2_access_key_id`، `secrets/r2_secret_access_key` |
| `arvancloud` | Object Storage آروان | `ARVAN_*` و `secrets/arvan_access_key_id`، `secrets/arvan_secret_access_key` |

برای تغییر فقط ذخیره‌سازی، بدون پرسش دوباره دربارهٔ SSH، دامنه‌ها و DNS، از `setup-storage` استفاده کنید.
endpoint منطقهٔ bucket خصوصی، نام bucket، region و timeout پرسیده می‌شوند. region برای R2 برابر `auto`
و پیش‌فرض آروان `default` است. کلیدها با ورودی مخفی دریافت و با دسترسی `0600` و مالک محیط ذخیره می‌شوند؛
در `runtime.env` یا `installation.json` نوشته نمی‌شوند. جایگزینی هر کلید موجود تأیید جداگانه می‌خواهد؛
تنظیمات و کلیدهای سرویس غیرفعال حذف نمی‌شوند. نصب مجدد، تنظیمات ذخیره‌شده را بدون درخواست تغییر نمی‌دهد.

برای سروری که منیجر قدیمی دارد، بستهٔ جدید را بسازید و دو فایل آرشیو و checksum را منتقل کنید. پس از
بررسی checksum و استخراج، از پوشهٔ بسته اجرا کنید:

```bash
sudo bash installation/install.sh setup-storage --environment dev
```

این فرمان نسخهٔ نصب‌شدهٔ ابزار را هم به‌روز می‌کند. برای دفعات بعد:

```bash
sudo mushroom setup-storage --environment dev
```

این مرحله فقط تنظیمات را ذخیره می‌کند؛ برنامه را deploy نمی‌کند و موفقیت اتصال S3 را تأیید نمی‌کند.
کد پشتیبانی از provider انتخاب‌شده باید روی dev مستقر شود؛ سپس workflow `Sync shared dev VPS` را اجرا
کنید تا API تنظیمات را بگیرد. restart ساده برای تغییر environment کافی نیست.

برای staging و production، پس از آماده شدن محیط، از `sudo mushroom setup-storage --environment staging`
یا `sudo mushroom setup-storage --environment production` استفاده کنید. گزینه‌های این دو محیط
`disabled` و `arvancloud` هستند. برای هر محیط باکت خصوصی و کلید مخصوص همان باکت را وارد کنید.
نسخهٔ سازگار برنامه، قبل از تعویض API یک فایل موقت در باکت می‌نویسد، می‌خواند و حذف می‌کند.
ابتدا همین مسیر را روی staging طی کنید و سپس نسخهٔ پذیرفته‌شده را برای production مستقر کنید.

تعویض بین دو سرویس فعال فایل‌ها را منتقل نمی‌کند. منیجر پیش از تعویض، تأیید انتقال فایل‌ها با همان
object key و توقف موقت نوشتن/پاک‌سازی، یا خالی‌بودن محیط را می‌گیرد. جزئیات انتقال و تست واقعی در
[راهنمای ذخیره‌سازی](../deploy/vps/OBJECT-STORAGE.md) است. این قابلیت فعلاً برای dev است؛ محدودیت قبلی
غیرفعال‌بودن ذخیره‌سازی در production حفظ می‌شود.

### بکاپ و بازیابی از پنل

در نصب تازه بکاپ روزانه پیش‌فرض است. برای نصب موجود از **16**، محیط و سپس دیتابیس برنامه (`app`) یا آرشیو چت (`chat`) را انتخاب کنید. **8** بکاپ فوری می‌گیرد و در اولین استفاده پوشه و کلید را آماده می‌کند. timer در صورت آماده نبودن دیتابیس در نوبت بعد دوباره تلاش می‌کند. بکاپ‌های برنامه در `/var/backups/mushroom/<environment>/` و بکاپ‌های چت در زیرپوشهٔ `chat/` هستند. نگهداری محلی پیش‌فرض ۱۴ روز است. کلیدهای age در `/etc/mushroom/backup-keys/` هستند. نسخهٔ جدا از کلید را در محلی امن خارج از سرور نگه دارید.

**18** تنظیم S3 یا SFTP را مرحله‌به‌مرحله می‌پرسد. اگر از قبل تنظیم rclone دارید، می‌توانید فایل آن را با مالک root و مجوز 0600 بدهید. فایل فقط یک بخش `[backup]` داشته باشد. برای S3، نوع `s3` و endpoint صریح HTTPS و اعتبارنامهٔ bucket خصوصی را تنظیم کنید. برای SFTP، نوع `sftp`، `key_file` با مجوز 0600، `known_hosts_file` معتبر و `shell_type = none` را تعیین کنید. دسترسی را به مسیر بکاپ محدود کنید و نگهداری نسخهٔ بیرونی را در مقصد روی ۳۰ روز تنظیم کنید. پس از آپلود، نصاب فایل رمز شده را دوباره می‌خواند و SHA-256 آن را تطبیق می‌دهد. **19** انتقال یک بکاپ قبلی را تکرار می‌کند.

**17** فایل رمز شده را از فهرست محلی، مسیر فایل یا مقصد بیرونی در PostgreSQL ایزوله با شبکهٔ بسته وارد می‌کند. اگر کلید بکاپ از نصب قدیمی است، فایل خصوصی کلید اصلی را بدهید. بعد از بررسی، می‌توانید کانتینر آزمایشی معرفی‌شده در خروجی را همراه volume موقت پاک کنید.

**20** یک webhook هشدار و یک endpoint بیرونی heartbeat می‌گیرد. هر دو باید درخواست POST با JSON شامل `environment` و `event` را قبول کنند. دریافت هشدار آزمایشی را تأیید کنید و مهلت قطع heartbeat را سمت سرویس بیرونی تنظیم کنید. **21** بستهٔ رمزگذاری‌شدهٔ تنظیمات، سکرت‌های ضروری و مشخصات نسخهٔ برنامه را می‌سازد. این بسته را همراه آرشیوهای دیتابیس خارج سرور کپی کنید و کلید رمزگشایی را جدا نگه دارید.

### افزودن محیط و تعویض دیتابیس برنامه

گزینهٔ **15** یک محیط جدید اضافه می‌کند یا آماده‌سازی همان محیط را ادامه می‌دهد. production می‌تواند PostgreSQL بیرونی با TLS یا PostgreSQL خصوصی Docker روی همان VPS داشته باشد. برای حالت محلی از workflow به‌روز مخزن برنامه استفاده کنید. در هر دو حالت فایل رضایت معتبر production و انتشار اولیهٔ GitHub Actions لازم است.

گزینهٔ **22** برای بازیابی واقعی دیتابیس برنامه است. ابتدا یک بار workflow به‌روز همان محیط را اجرا کنید تا استقرار و تعویض دیتابیس از قفل مشترک استفاده کنند. در `prepare`، نصاب برای PostgreSQL محلی یک دیتابیس تازه می‌سازد. برای سرویس بیرونی، دیتابیس خالی و کاربر مناسب را در provider ایجاد کنید و URL با TLS را در فایل خصوصی بدهید. `switch` با تأیید نام محیط API را موقتاً پشت پاسخ 503 می‌گذارد، سازگاری migration را می‌سنجد و در صورت سلامت API اتصال را فعال می‌کند. دیتابیس قبلی حفظ می‌شود. `rollback` قبل از تعویض به داده‌های ثبت‌شده پس از تعویض هشدار می‌دهد. اگر عملیات قطع شد، `resume` اتصال ذخیره‌شدهٔ قبلی را بازیابی می‌کند.

برای تمرین staging، بکاپ بیرونی را با **17** بازیابی کنید. با دو نسخهٔ شناخته‌شده از release در محیط تمرین، migration نسخهٔ جدید و سلامت API را روی کپی داده بررسی کنید. سپس workflow **Application rollback** را روی staging اجرا کنید و سلامت نسخهٔ قبلی روی schema جدید را بسنجید. برای production، تست دانلود بکاپ برنامه و چت، دسترسی مستقل به کلید، دریافت هشدار آزمایشی و اعتبار سند رضایت را ثبت کنید.

SMS و سداد به‌صورت پیش‌فرض disabled هستند. انتخاب live فقط کنترل runtime را آماده می‌کند؛ credentialهای provider و enable/default از تنظیمات امن Dashboard انجام می‌شوند. پذیرندگی سداد، ثبت callback، IP خروجی ثابت و تراکنش پذیرش خودکار جعل نمی‌شوند. تصاویر R2 در production مطابق policy فعلی برنامه غیرفعال می‌مانند.

## بررسی تنظیمات پروژه و تست نصاب

```console
python -B installation/manager.py audit-env --current
python -B -m unittest discover -s installation -p "test_*.py" -v
```

Audit فقط نام کلیدهای غایب/نامعتبر را گزارش می‌کند و فایل‌های واقعی `.env` را تغییر نمی‌دهد. نصاب به `.env`های لپ‌تاپ وابسته نیست. تطبیق با schema واقعی API و Composeها در تست کنترل می‌شود. اجرای آزمایشی روی VPS خالی، دو انتشار متوالی، بازیابی بکاپ و پذیرش providerها پیش از دادهٔ واقعی الزامی است؛ تست‌های fixture معادل پذیرش سرور واقعی نیستند.
# Preparing a MiroTalk environment

Run `sudo mushroom setup-chat --environment dev` or select **Communications management**
in the main panel. The guide reads the selected environment, suggests its existing
storage endpoint and region, and asks for a dedicated private communications bucket
and credentials. It saves an incomplete profile privately so an interrupted setup
can resume. Secrets are retained during repeated setup. Use **Change configuration**
for deliberate edits.

The dev default builds the application's MiroTalk image on the VPS during the next
GitHub dev deployment. You do not need to publish an image manually. Other environments
and existing profiles can use an immutable registry digest. The installer prepares
configuration and proxy settings; GitHub CD builds and starts the application services.

Managed Coturn runs on the same VPS using an available listener and relay port range.
Confirm the public IPv4 address, including any provider NAT mapping. The panel prints
the required provider firewall ports. The default offers TURN over UDP and TCP without
advertising TURN TLS. Create the call domain's DNS record on this VPS before checking HTTPS.

After deployment, **Diagnose** separately checks DNS, HTTPS, Socket.IO signaling,
chat database health and a real private S3 put/get/delete roundtrip. Configuration
success alone does not mark these checks passed. The communications submenu also
offers service status, recent redacted logs, per-service restart and call configuration.
Keep the legacy engine and its volumes available until the new services pass acceptance.

Under **Calls**, choose **trial** after automatic checks pass and run the environment
deployment promptly. The API allows test calls until the stored UTC deadline, at most
30 minutes, while permanent call activation remains off. Test two browsers on different
networks with relay-only ICE. Return to **Calls**, select **enabled**, and confirm the
successful two-party test. The panel checks that the deployed trial is active and that
the tested configuration matches the current profile. Run deployment to apply permanent
activation. Choosing **disabled** or cancelling browser confirmation saves a disabled
setting for the next deployment. The panel distinguishes saved settings from running API
state. Configuration edits invalidate acceptance and save calls as disabled.

For unattended setup, the existing private profile interface remains available.

For a Mushroom release using MiroTalk, create a root-readable private file with mode `0600`.
Set `CHAT_VIDEO_IMAGE` to the published image digest and `CHAT_VIDEO_ORIGIN` to its dedicated
HTTPS origin with DNS pointing to this server. Supply `CHAT_STUN_URL`, `CHAT_TURN_URLS`
and the Coturn shared `CHAT_TURN_SECRET`. Supply the communications bucket's
`CHAT_S3_ENDPOINT`, `CHAT_S3_BUCKET`, `CHAT_S3_ACCESS_KEY`, and `CHAT_S3_SECRET_KEY`.
`CHAT_S3_REGION` defaults to `us-east-1`.

Run `sudo mushroom setup-chat --environment dev --communications-env /root/communications.env`.
For a fresh install pass the same options to `install`. Select the environment corresponding
to the profile and use a separate bucket and credentials for each environment.
The installer retains existing credentials, writes the communications Compose overlay, and
configures the HTTPS proxy. GitHub deployment starts the services and applies the independent
chat database migration. Calls start disabled. Enable them after checking signaling, TURN,
and both participants, following the application's MiroTalk runbook.
