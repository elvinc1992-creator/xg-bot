# ⚽ Futbol analiz Telegram botu

Qarşıdakı günlərin (standart: bugündən bu həftənin bazar gününə qədər) futbol oyunlarını (bütün liqalar)
analiz edir və aktiv "ekran"ların nəticəsini Telegram-a göndərir (hər ekran ayrıca mesaj). Yeddi ekran var,
hər biri `.env` / `daily.yml`-də açılıb-bağlanır:

0000. **Yellow Card nəticələri** (standart açıq) — oyun siyahıya düşür, əgər:
   * **hər iki komanda** son 2 oyunda öz sarı vərəqəsi 2.5 alt (≤ 2) oynayıb **və** sondan 3-cü **və ya** 4-cü oyunda
     3.5 üst (≥ 4 sarı) oynayıb;
   * **turnir cədvəlində** iki komandanın xal fərqi < 6 (hansının öndə olması fərq etmir).
   Sarı vərəqələr oyun statistikasından (`/fixtures` statistikası, 20 oyun = 1 sorğu, 30 gün keşlənir), cədvəl
   `/standings`-dən (liqa başına 1 sorğu, 12 saat keşlənir) gəlir. Cədvəli olmayan oyunlar (kubok, yoldaşlıq)
   yoxlanılmır; statistikası olmayan liqalarda şərt ödənmir — hər ikisi başlıqda sayla görünür.
000. **Over 3.5 nəticələri** (standart bağlı) — oyun siyahıya düşür, əgər:
   * **ev sahibi** son 2 oyun 2.5 alt (≤ 2 qol), son 6 oyun 3.5 alt (hər biri ≤ 3 qol) **və** son 6 oyunun ən azı
     2-si 2.5 üst (= tam 3 qol) oynayıb;
   * **qonaq** son 2 oyun 2.5 alt **və** son 6 oyunun ən azı 1-i 3.5 üst (≥ 4 qol) oynayıb;
   * **aralarındakı son 5 oyunun** ən azı 2-si 3.5 üst olub.
00. **Over 2.5 nəticələri** (standart bağlı) — oyun siyahıya düşür, əgər:
   * **ev sahibi** son 4 və ya 5 oyunda 2.5 alt oynayıb (cəmi ≤ 2 qol) — tam olaraq: 4-dürsə 5-ci və 6-cı oyun,
     5-dirsə 6-cı və 7-ci oyun 2.5 üst olmalıdır (seriya 6+ olsa keçmir) — `O25_HOME_UNDER_MIN/MAX`, `O25_HOME_OVER_BEFORE`;
   * **qonaq** son oyunda qol vurmayıb və məğlub olub;
   * **aralarındakı son 5 oyunun** ən azı 1-i 2.5 üst (≥ 3 qol) **və** ən azı 1-i 3.5 üst (≥ 4 qol; belə oyun
     hər iki şərtə sayılır).
0. **HT 0.5+ nəticələri** (standart bağlı) — 1-ci hissədə qol gözlənilən oyunlar. Oyun siyahıya düşür, əgər:
   * **ev sahibi** son 3 oyunda 1-ci hissə 0.5 alt oynayıb (HT 0:0) — `HT_FORM_RULES="3-0"`; "ev-qonaq" cütləri:
     `0-1` = qonaq son oyunda, `3-1` = ev sahibi 3 **və** qonaq 1; vergüllə bir neçəsi yazılsa biri kifayətdir;
   * **qonaq** son 2 oyunda tam oyun 1.5 alt oynayıb (cəmi ≤ 1 qol) — `HT_AWAY_UNDER15=2` (ev sahibi üçün `HT_HOME_UNDER15`);
   * **aralarındakı son 5 oyunun** ən azı 3-ü 1.5 üst olub (cəmi ≥ 2 qol);
   * istəyə görə: son qarşılıqlı oyunun 1-ci hissəsində qol olub (`HT_H2H_LAST_HT_OVER=true`).
   1-ci hissə hesabları API-Football-un `score.halftime` sahəsindən gəlir; tapılmayan oyunlar şərti ödəmir.
1. **BTTS nəticələri** (standart bağlı) — oyun siyahıya düşür, əgər:
   * **ev sahibi** son 2 oyunda qol vurmayıb və məğlub olub;
   * **qonaq** son 4 oyunda qol-qol oynamayıb **və** son 4 oyunun ən azı 2-sində məğlub olub;
   * **aralarındakı son 5 oyunun** ən azı 2-si qol-qol ilə bitib.
   Komanda forması bütün turnirlər üzrədir; əmsallar API-Football-un `/odds` endpoint-indən (Bet365, yoxdursa
   növbəti bukmeker, heç biri yoxdursa ortalama); xG oyun statistikasından. Rəqəmlərin hamısı parametrdir, hər
   tərəf üçün "qolsuz", "qol-qol yox", "ardıcıl məğlub", "son N-in ən azı K-sında məğlub", "əmsal" və "xG" şərtləri
   var (0 = tətbiq olunmur).
2. **xG ekranı** (standart bağlı) — komanda **son 2 oyunda qol vurmayıb** və **son oyunda xG > 1.0**.
3. **Seriya ekranı** (standart bağlı) — ardıcıl **"qol-qol yox"** seriyası **≥ 3** və komandanın **son 30 oyundakı
   maksimumuna bərabərdir** ("tavan"dadır).

Nümunə (Yellow Card):

```
🟨 Yellow Card nəticələri — 10.12 Cümə axşamı – 13.12 Bazar
Meyar: hər iki komanda son 2 oyunda sarı vərəqə 2.5 alt (≤2) və 3-cü və ya 4-cü oyunda 3.5 üst (≥4) · cədvəldə xal fərqi < 6
Yoxlanıldı: 1 240 oyun · cədvəl şərtini keçən: 410 · uyğun: 6

⚽ 18:00  Everton — Fulham
   📋 Cədvəl: Everton 24 xal, 9-ci · Fulham 21 xal, 12-ci → fərq 3
   🏠 Everton: son 2 oyun 2.5 alt, 3-cü və ya 4-cü oyun 3.5 üst
      • 05.12  Everton 1:0 Palace  🟨 1  2.5 alt ✔
      • 02.12  Brighton 2:0 Everton  🟨 2  2.5 alt ✔
      • 29.11  Everton 1:1 Burnley  🟨 4  3.5 üst ✔
      • 26.11  Leeds 0:2 Everton  🟨 0  3.5 üst ✖
   🚌 Fulham: ...
```

Nümunə (Over 3.5):

```
📊 Over 3.5 nəticələri — 10.12 Cümə axşamı – 13.12 Bazar
Meyar: ev sahibi son 2 oyun 2.5 alt, son 6 oyun 3.5 alt, son 6 oyunun ən azı 2-si 2.5 üst · qonaq son 2 oyun 2.5 alt, son 6 oyunun ən azı 1-i 3.5 üst · aralarındakı son 5 oyunun ən azı 2-si 3.5 üst
Yoxlanıldı: 1 240 oyun · forma şərtini keçən: 11 · uyğun: 3

⚽ 18:00  Everton — Fulham
   🏠 Everton: son 2 oyun 2.5 alt, son 6 oyun 3.5 alt, son 6 oyunda 2 dəfə 2.5 üst
      • 05.12  Everton 1:0 Palace  2.5✖
      • ... (6 oyun)
   🚌 Fulham: son 2 oyun 2.5 alt, son 6 oyunda 1 dəfə 3.5 üst
      • ... (6 oyun)
   🔄 Qarşılıqlı son 5 oyun: 3 dəfə 3.5 üst
      • ... (5 oyun)
```

Nümunə (Over 2.5):

```
📈 Over 2.5 nəticələri — 10.12 Cümə axşamı – 13.12 Bazar
Meyar: ev sahibi son 4–5 oyun 2.5 alt və seriyadan əvvəlki 2 oyun 2.5 üst · qonaq son 1 oyunda qolsuz, son 1 oyunda məğlub · aralarındakı son 5 oyunun ən azı 1-i 2.5 üst və ən azı 1-i 3.5 üst
Yoxlanıldı: 1 240 oyun · forma şərtini keçən: 9 · uyğun: 4

⚽ 18:00  Everton — Fulham
   🏠 Everton: son 4 oyun 2.5 alt, ondan əvvəlki 2 oyun 2.5 üst
      • 05.12  Everton 1:0 Palace  2.5✖
      • 02.12  Brighton 2:0 Everton  2.5✖
      • 29.11  Everton 1:1 Burnley  2.5✖
      • 26.11  Leeds 0:2 Everton  2.5✖
      • 22.11  Everton 2:1 Wolves  2.5✔
      • 19.11  Villa 3:1 Everton  3.5✔
   🚌 Fulham: son 1 oyunda qolsuz, son 1 oyunda məğlub
      • 05.12  Fulham 0:1 Tottenham
   🔄 Qarşılıqlı son 5 oyun: 2 dəfə 2.5 üst, 1 dəfə 3.5 üst
      • 01.03.2026  Everton 2:1 Fulham  2.5✔
      ...
```

Nümunə (HT 0.5+):

```
⏱ HT 0.5+ nəticələri — 10.12 Cümə axşamı – 13.12 Bazar
Meyar: ev sahibi son 3 oyunda 1-ci hissə 0.5 alt · qonaq son 2 oyunda 1.5 alt · aralarındakı son 5 oyunun ən azı 3-ü 1.5 üst
Yoxlanıldı: 1 240 oyun · forma şərtini keçən: 212 · uyğun: 18

📅 Şənbə, 12.12.2026

🏆 England · Premier League
⚽ 18:00  Everton — Fulham
   ✅ Forma: ev sahibi son 3 oyunda 1-ci hissə 0.5 alt · qonaq son 2 oyunda 1.5 alt
   🏠 Everton:
      • 05.12  Everton 0:2 Palace (HT 0:0)  HT✖
      • 02.12  Brighton 1:1 Everton (HT 0:0)  HT✖
      • 29.11  Everton 0:0 Burnley (HT 0:0)  HT✖
   🚌 Fulham:
      • 05.12  Fulham 0:1 Tottenham (HT 0:1)  1.5✖
      • 02.12  Forest 0:0 Fulham (HT 0:0)  1.5✖
   🔄 Qarşılıqlı son 5 oyun: 4 dəfə 1.5 üst
      • 01.03.2026  Everton 2:1 Fulham (HT 1:0)  HT✔  1.5✔
      ...
```

Nümunə (BTTS nəticələri):

```
🎯 BTTS nəticələri — 07.12 Bazar ertəsi – 13.12 Bazar
Meyar: ev sahibi son 2 oyunda qolsuz, son 2 oyunda məğlub · qonaq son 4 oyunda qol-qol yox, son 4 oyunun ən azı 2-sində məğlub · aralarındakı son 5 oyunun ən azı 2-si qol-qol
Yoxlanıldı: 1 840 oyun · forma şərtini keçən: 7 · uyğun: 3

📅 Şənbə, 12.12.2026

🏆 England · Premier League
⚽ 18:00  Everton — Fulham
   🏠 Everton: son 2 oyunda qolsuz, son 2 oyunda məğlub
      • 05.12  Everton 0:2 Palace
      • 02.12  Brighton 1:0 Everton
   🚌 Fulham: son 4 oyunda qol-qol yox, son 4 oyunun ən azı 2-sində məğlub
      • 05.12  Fulham 0:1 Tottenham  ✖
      • 02.12  Forest 2:0 Fulham  ✖
      • 29.11  Fulham 1:0 Burnley  ✖
      • 26.11  Fulham 0:0 Leeds  ✖
   🔄 Qarşılıqlı son 5 oyun: 3 dəfə qol-qol
      • 01.03  Everton 1:1 Fulham  ✔
      ...
```

Nümunə (xG ekranı):

```
📊 xG analizi — 04.12 Cümə, 05.12 Şənbə, 06.12 Bazar
Meyar: son 2 oyunda 0 qol  +  son oyunda xG > 1.0
Yoxlanıldı: 812 oyun, 1531 komanda · qolsuz: 97 · uyğun: 14

📅 Cümə, 04.12.2026

🏆 England · Premier League
⚽ 23:00  Chelsea — Arsenal
   🎯 Chelsea — son 2 oyunda qolsuz, son oyunda xG 1.45
      • 30.11  Chelsea 0:1 Liverpool  ·  xG 1.45
      • 26.11  Tottenham 0:0 Chelsea  ·  xG 1.10
```

Seriya ekranı:

```
🔁 Seriya analizi (qol-qol yox) — 04.12 Cümə, 05.12 Şənbə, 06.12 Bazar
Meyar: son ≥3 oyun ardıcıl qol-qol olmayıb və bu seriya komandanın son 30 oyundakı maksimumuna bərabərdir
Yoxlanıldı: 812 oyun, 1402 komanda · uyğun: 9

📅 Şənbə, 05.12.2026

🏆 England · Premier League
⚽ 18:00  Arsenal — Chelsea
   🔁 Arsenal — 3 oyun ardıcıl qol-qol yox (son 30 oyunda maksimum 3, əvvəl 1 dəfə)
      • 30.11  Arsenal 2:0 Wolves  ✖
      • 26.11  Villa 0:0 Arsenal  ✖
      • 22.11  Arsenal 1:0 Tottenham  ✖
```

---

## 1. Məlumat mənbəyi: iki seçim

| | **API-Football** (`DATA_PROVIDER=apifootball`) | **SofaScore** (`DATA_PROVIDER=sofascore`) |
|---|---|---|
| Nədir | Rəsmi API (dashboard.api-football.com), açar lazımdır | Saytın qeyri-rəsmi API-si, açar lazım deyil |
| Haradan işləyir | Hər yerdən — GitHub Actions, VPS, ev | **Yalnız ev internetindən**; server IP-lərini (GitHub, VPS) bloklayır |
| Qiymət | Pulsuz plan: 100 sorğu/gün (ilk analiz ≈ 25 + hər qolsuz komanda üçün 1; sonrakı günlər keşlə 10–30). Pro ~$19/ay: 7 500/gün | Pulsuz |
| xG əhatəsi | Əsas liqalar; kiçik liqalarda ola bilməz | Geniş |
| Sürət | ~2–3 dəqiqə (sorğu sayı azdır) | 5–20 dəqiqə (hər komanda üçün ayrı sorğu) |

Standart seçim **API-Football**-dur: bot serversiz, hər səhər özü işləyir. Pulsuz açar:
dashboard.api-football.com → qeydiyyat → dashboard-dakı **API key**.

## 2. Ən asan yol: GitHub Actions (serversiz, pulsuz)

1. GitHub-da repo yaradın, bu qovluğun fayllarını yükləyin. **`.github/workflows/daily.yml` mütləq olmalıdır**
   (veb yükləyici gizli `.github` qovluğunu atır — "Add file → Create new file", ad: `.github/workflows/daily.yml`).
2. Telegram: **@BotFather** → `/newbot` → token. Öz botunuzu açıb **Start** basın (yoxsa bot sizə yaza bilmir).
   Chat ID üçün **@userinfobot**-a Start basın.
3. Repo → **Settings → Secrets and variables → Actions → New repository secret**, üç dəfə:
   `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `API_FOOTBALL_KEY`.
4. **Actions → "Gündəlik xG hesabatı" → Run workflow**. Rejim seçimi var:
   * `status` — açar işləyirmi, bu gün neçə sorğu qalıb (1 sorğu)
   * `xg` — dünənki oyunlarda hansı liqalarda xG var (2 sorğu)
   * `analiz` — əsl hesabat, Telegram-a gəlir (~30 sorğu)
5. Yaşıl ✓ = hesabat göndərildi. Qırmızı ✗ = xəta; "Run python bot.py --once" addımının logunda səbəb yazılır
   (və eyni mətn Telegram-a da gəlir). Bundan sonra hər gün 09:00-da (Bakı) özü işləyir.

Parametrləri dəyişmək üçün `daily.yml`-dəki `env` bölməsini redaktə edin (xG həddi, oyun sayı, `INCLUDE_KEYWORDS` və s.).

## 3. Öz kompüterinizdə / VPS-də

Telegram botun məntiqini özündə işlətmir; bot kodu bir yerdə işləməlidir. Lokal variant `/analiz`
komandasını da verir (GitHub variantında yalnız gündəlik hesabat var).

```bash
cd xg_bot
python -m venv .venv
# Windows:  .venv\Scripts\activate      Linux/macOS:  source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env     # Linux/macOS: cp .env.example .env
```

`.env`-də `TELEGRAM_BOT_TOKEN` və `API_FOOTBALL_KEY` yazın (SofaScore ilə işlətmək üçün `DATA_PROVIDER=sofascore`),
sonra:

```bash
python apifootball.py status      # açarı yoxlayın
python bot.py                     # bot işə düşür; Telegram-da /start → /analiz
```

Gündəlik hesabat: `.env`-də `DAILY_TIME=09:00` (bot daim işləyirsə) **və ya** `python bot.py --once` komandasını
cron / Windows Task Scheduler ilə planlaşdırın (bir dəfə işləyib çıxır; uğursuz olsa exit code 1).

> Kompüterdə Telegram və ya api-sports.io açılmırsa (iş şəbəkəsi), bot da orada işləməz — GitHub variantına keçin.

## 4. Komandalar (lokal bot)

| Komanda | Nə edir |
|---|---|
| `/analiz` | `TARGET_DAYS` rejiminə görə (standart: bu həftənin bazar gününə qədər) |
| `/analiz bugun` / `sabah` / `bazar` / `hefte` | ayrı-ayrılıqda (birləşdirmək olar) |
| `/analiz 2026-12-06 2026-12-07` | konkret tarixlər |
| `/analiz 3` | növbəti 3 gün |
| `/abune` / `/abune_legv` | gündəlik hesabata abunə ol / çıx |
| `/ayarlar` | cari parametrlər |
| `/kes_temizle` | keşi təmizlə |

## 5. Parametrlər

| Parametr | Standart | İzah |
|---|---|---|
| `DATA_PROVIDER` | `apifootball` | `apifootball` və ya `sofascore` |
| `API_FOOTBALL_KEY` | — | dashboard.api-football.com açarı |
| `API_FOOTBALL_INTERVAL` | `0.4` (yml) | sorğular arası fasilə (san); pulsuz planda `3.0` |
| `PAST_DAYS` | `120` (yml) | son oyunları tapmaq üçün neçə günün nəticələri çəkilsin (gün = 1 sorğu, keşlənir); seriya ekranı üçün ~120, yalnız xG üçün 21 |
| `MAX_REQUESTS_PER_RUN` | `3000` (yml) | bir işləmədə xG sorğu həddi (pulsuz planda 90) |
| `TARGET_DAYS` | `week` | hansı günlər: `week` (bu həftənin bazar gününə qədər), `weekend` (bugün+sabah+bazar), `7` (gün sayı), `2026-12-13` (tarixə qədər) |
| `SCREEN_YC` / `SCREEN_O35` / `SCREEN_O25` / `SCREEN_HT` / `SCREEN_BTTS` / `SCREEN_XG` / `SCREEN_STREAK` | `true` / `false` / … | ekranları açıb-bağlamaq |
| `YC_UNDER_N` / `YC_UNDER_MAX` | `2` / `2` | hər iki komanda: son N oyunda sarı vərəqə ≤ MAX |
| `YC_OVER_POSITIONS` / `YC_OVER_MIN` | `3,4` / `4` | sondan bu mövqelərdəki oyunlardan ən azı birində sarı ≥ MIN |
| `YC_POINTS_DIFF_MAX` | `6` | cədvəldə xal fərqi bu rəqəmdən kiçik olmalıdır |
| `O35_HOME_UNDER25` / `O35_HOME_UNDER35` | `2` / `6` | ev sahibi: son N oyun 2.5 alt / son K oyun 3.5 alt |
| `O35_HOME_OVER25_OF` / `O35_HOME_OVER25_MIN` | `6` / `2` | ev sahibi: son K oyunun ən azı M-i 2.5 üst |
| `O35_AWAY_UNDER25` / `O35_AWAY_OVER35_OF` / `O35_AWAY_OVER35_MIN` | `2` / `6` / `1` | qonaq: son N oyun 2.5 alt; son K oyunun ən azı M-i 3.5 üst |
| `O35_H2H_LAST` / `O35_H2H_OVER35_MIN` | `5` / `2` | qarşılıqlı son N oyunun ən azı M-i 3.5 üst |
| `O25_HOME_UNDER_MIN` / `O25_HOME_UNDER_MAX` / `O25_HOME_OVER_BEFORE` | `4` / `5` / `2` | ev sahibi: son N oyun (N = MIN..MAX, tam olaraq) 2.5 alt, seriyadan əvvəlki K oyun 2.5 üst |
| `O25_AWAY_SCORELESS` / `O25_AWAY_LOST` | `1` / `1` | qonaq: son N oyunda qolsuz / son M oyunda məğlub |
| `O25_H2H_LAST` / `O25_H2H_OVER25_MIN` / `O25_H2H_OVER35_MIN` | `5` / `1` / `1` | qarşılıqlı son N oyunun ən azı A-sı 2.5 üst, ən azı B-si 3.5 üst |
| `HT_FORM_RULES` | `3-0` | HT forma qaydaları ("ev-qonaq": son N / son M oyunda 1-ci hissə 0.5 alt); bir neçəsi vergüllə → biri kifayətdir |
| `HT_HOME_UNDER15` / `HT_AWAY_UNDER15` | `0` / `2` | əlavə şərt: ev sahibi / qonaq son N oyunda tam oyun 1.5 alt (0 = yoxdur) |
| `HT_H2H_LAST` / `HT_H2H_OVER15_MIN` | `5` / `3` | qarşılıqlı son N oyunun ən azı M-i 1.5 üst |
| `HT_H2H_LAST_HT_OVER` | `false` | `true`: son qarşılıqlı oyunun 1-ci hissəsi 0.5 üst olmalıdır |
| `BTTS_HOME_SCORELESS` / `BTTS_HOME_NO_BTTS` / `BTTS_HOME_LOST` | `2` / `0` / `2` | ev sahibi: son N oyunda qolsuz / qol-qol yox / hamısında məğlub (0 = şərt yoxdur) |
| `BTTS_HOME_LOST_OF` / `BTTS_HOME_LOST_MIN` | `0` / `0` | ev sahibi: son N oyunun ən azı K-sında məğlub |
| `BTTS_HOME_MAX_ODDS` / `BTTS_HOME_MIN_XG` | `0` / `0` | ev sahibi: qələbə əmsalı < X / son oyunda xG > Y (0 = şərt yoxdur) |
| `BTTS_AWAY_SCORELESS` / `BTTS_AWAY_NO_BTTS` / `BTTS_AWAY_LOST` | `0` / `4` / `0` | qonaq: eyni şərtlər |
| `BTTS_AWAY_LOST_OF` / `BTTS_AWAY_LOST_MIN` | `4` / `2` | qonaq: son N oyunun ən azı K-sında məğlub |
| `BTTS_AWAY_MAX_ODDS` / `BTTS_AWAY_MIN_XG` | `0` / `0` | qonaq: qələbə əmsalı < X / son oyunda xG > Y |
| `BTTS_H2H_LAST` / `BTTS_H2H_MIN` | `5` / `2` | qarşılıqlı son N oyunun ən azı M-i qol-qol |
| `ODDS_BOOKMAKERS` | `8,11,4,6,16` | əmsal üçün bukmeker sırası (API-Football id); heç biri yoxdursa ortalama |
| `STREAK_MIN` | `3` | seriya ekranı: hazırkı ardıcıl "qol-qol yox" sayı ən azı bu qədər |
| `STREAK_LOOKBACK` | `30` | seriya ekranı: maksimum son neçə oyunda hesablansın (bütün turnirlər) |
| `STREAK_MIN_MATCHES` | `10` | bundan az oyunu olan komanda seriya ekranında qiymətləndirilmir |
| `STREAK_REQUIRE_PREVIOUS` | `false` | `true`: əvvəl də eyni uzunluqda bitmiş seriya olmalıdır |
| `XG_THRESHOLD` | `1.0` | son oyunda xG bu həddən **böyük** olmalıdır |
| `SCORELESS_MATCHES` | `2` | neçə ardıcıl oyunda 0 qol |
| `IGNORE_FRIENDLIES` | `false` | `true` olsa yoldaşlıq oyunları sayılmır |
| `EXCLUDE_KEYWORDS` | `U17,…,U23,Youth,Amateur,Friendl` | adında bu sözlər olan liqa/komandalar kənarda; `Women` əlavə etmək olar; `none` = filtr yoxdur |
| `INCLUDE_KEYWORDS` | boş | doludursa **yalnız** bu ölkə/liqalar: `England,Spain,Italy,Germany,France,Turkey` |
| `DAILY_TIME` | boş | lokal botda gündəlik hesabat saatı |
| `ALLOWED_USER_IDS` | boş | botu yalnız bu istifadəçilər işlədə bilsin |

## 6. Necə işləyir (API-Football)

1. Hədəf günlərin oyunları: **gün başına 1 sorğu** (bütün liqalar bir cavabda).
2. Son `PAST_DAYS` günün nəticələri çəkilib yerli "hovuz" qurulur (gün başına 1 sorğu) — komandaların son
   oyunları buradan tapılır, komanda başına sorğu yoxdur.
3. Son 2 oyunu qolsuz komandaların son oyunlarının statistikası çəkilir, xG oxunur. Pro planda 20 oyun = 1 sorğu
   (`ids` parametri); **pulsuz planda `ids` yoxdur** — hər oyun 1 sorğudur. Ona görə:
   * sorğular ən yaxın oyunlardan başlayır;
   * hansı liqada xG olmadığı öyrənilir (2 ayrı oyunda tapılmayanda) və o liqalara 10 gün sorğu getmir;
   * `MAX_REQUESTS_PER_RUN` dolanda qalanlar soruşulmur (hesabatda "xG məlumatı yoxdur" sayı artır).
4. Uyğun gələnlərin əvvəlki qolsuz oyunlarının xG-si də (göstərmək üçün) eyni qayda ilə çəkilir.
5. Nəticə tarixə → liqaya görə qruplaşdırılıb göndərilir (4096 simvol limitinə görə lazım olsa bir neçə mesaj).

Keş (`data/cache.sqlite`) köhnə günlərin nəticələrini 7 gün, xG-ləri 30 gün saxlayır; GitHub Actions-da
`actions/cache` ilə işləmələr arasında qorunur. Nəticədə ilk gün ~25 + xG sorğuları, sonrakı günlər adətən 10–30.
Gündəlik limit bitəndə API xətanı 'requests' kimi qaytarır — bot bunu Telegram-a yazır.

### BTTS nəticələri ekranı necə hesablanır

Hər oyun üçün ev sahibinin və qonağın son oyunları (bütün turnirlər) götürülür. "Qolsuz" = komanda 0 vurub;
"məğlub" = vurduğu buraxdığından azdır (əlavə vaxt daxil, penaltilər sayılmır); "qol-qol yox" = oyunda ən azı bir
tərəf 0 vurub. Yalnız hər iki komandanın forma şərti keçəndə əlavə sorğular gedir, ardıcıl: əmsallar (`/odds?fixture=&bet=1`,
Match Winner — ev sahibinin "Home", qonağın "Away" əmsalı), son oyunun xG-si (oyun statistikası) və qarşılıqlı
oyunlar (`/fixtures/headtohead`). Əmsalı və ya xG-si tapılmayan oyun (kiçik liqalar) siyahıya düşmür, hesabatın
başında sayı yazılır.

### Seriya ekranı necə hesablanır

Komandanın son `STREAK_LOOKBACK` (30) bitmiş oyunu (liqa, kubok, Avropa — hamısı) götürülür. Hər oyun üçün
"qol-qol yox" = ən azı bir tərəf 0 vurub (2:0, 0:0, 0:1 — bəli; 1:1, 2:1 — xeyr). Hazırkı seriya (ən son oyundan
geriyə ardıcıl "qol-qol yox" sayı) və pəncərədəki ən uzun seriya hesablanır. Şərt: hazırkı seriya ≥ `STREAK_MIN`
**və** ən uzun seriyaya bərabərdir. Hesabatda əvvəl neçə dəfə eyni uzunluqda seriya olduğu da yazılır
("əvvəl 2 dəfə" — tavan artıq iki dəfə görünüb; "ilk dəfə" — bu, pəncərədəki ilk belə seriyadır).

## 7. Testlər

```bash
pip install pytest
python -m pytest -q tests
```

Məntiq hər iki mənbənin cavab formatını təqlid edən saxta məlumatla yoxlanılır (şəbəkə lazım deyil).

## Fayl strukturu

```
bot.py            Telegram botu: komandalar, gündəlik planlayıcı, --once rejimi
analyzer.py       meyar məntiqi (son N oyun qolsuz + son oyun xG > hədd), 3 fazalı
apifootball.py    API-Football müştərisi: tarixə görə hovuz, 20-lik batch xG, limit qoruması, probe CLI
sofascore.py      SofaScore müştərisi (ev internetindən işləyən pulsuz alternativ)
formatter.py      Telegram HTML mesajı və 4096 limitinə bölmə
config.py         .env parametrləri
cache.py          SQLite keşi
tests/            pytest testləri və saxta məlumat
.github/workflows/daily.yml   serversiz gündəlik variant (+ status / xg yoxlama rejimləri)
```
