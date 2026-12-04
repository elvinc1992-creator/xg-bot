# ⚽ xG Telegram botu

Bugün, sabah və bazar günü oynanacaq futbol oyunlarını (bütün liqalar, SofaScore məlumatı ilə)
analiz edir və bu meyara uyğun komandaların siyahısını Telegram-a göndərir:

> **son 2 oyunda qol vurmayıb** və **son oyunda xG (expected goals) > 1.0**

Nümunə hesabat:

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

---

## 1. Telegram-ın özündə işləmir — kod harada işləyəcək?

Telegram botun yalnız "qabığını" (token) verir; məntiq həmişə kənarda işləməlidir.
Üç variant var, hamısı eyni kodla:

| Variant | Necə | Üstünlük / çatışmazlıq |
|---|---|---|
| **Öz kompüteriniz** | `python bot.py` | Ən sadə; kompüter söndürüləndə bot da dayanır |
| **VPS / server** (Oracle Cloud "always free", Hetzner ~4 €/ay və s.) | `python bot.py` (systemd/pm2 ilə) | 24/7 işləyir, `/analiz` komandası həmişə cavab verir |
| **GitHub Actions** (pulsuz, serversiz) | `.github/workflows/daily.yml` hər gün `python bot.py --once` işlədir | Yalnız gündəlik hesabat (komanda ilə sorğu yoxdur); SofaScore datacenter IP-lərini bəzən bloklayır — işləməsə VPS-ə keçin |

> PythonAnywhere-in pulsuz planı işləməyəcək — kənar saytlara (sofascore.com) sorğuya icazə vermir.

## 2. Quraşdırma

1. Telegram-da **@BotFather** → `/newbot` → tokeni götürün.
2. Python 3.10+ lazımdır.

```bash
cd xg_bot
python -m venv .venv
# Windows:  .venv\Scripts\activate      Linux/macOS:  source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env     # Linux/macOS: cp .env.example .env
```

3. `.env` faylında ən azı `TELEGRAM_BOT_TOKEN` yazın.
4. İşə salın:

```bash
python bot.py
```

5. Bota `/start` yazın — kömək mətni ilə birlikdə **chat ID-nizi** göstərəcək. Gündəlik
   hesabat üçün ya həmin ID-ni `.env`-də `TELEGRAM_CHAT_ID`-yə yazın, ya da sadəcə `/abune` yazın.

## 3. Komandalar

| Komanda | Nə edir |
|---|---|
| `/analiz` | bugün + sabah + bazar günü |
| `/analiz bugun` / `sabah` / `bazar` | ayrı-ayrılıqda (birləşdirmək olar: `/analiz sabah bazar`) |
| `/analiz 2026-12-06 2026-12-07` | konkret tarixlər |
| `/analiz 3` | növbəti 3 gün |
| `/abune` / `/abune_legv` | gündəlik hesabata abunə ol / çıx (`DAILY_TIME` vaxtında gəlir) |
| `/ayarlar` | cari parametrlər |
| `/kes_temizle` | keşi təmizlə — komandaların son oyunları 6 saat keşdə qalır, təzə nəticə lazımdırsa |

Analiz bir neçə dəqiqə çəkə bilər (aşağıya bax) — bot status mesajını hər 15 saniyədən bir yeniləyir.

## 4. Gündəlik avtomatik hesabat

**a) Bot daim işləyirsə** — `.env`-də `DAILY_TIME=09:00` yazın (Bakı vaxtı), abunəçilərə və
`TELEGRAM_CHAT_ID`-yə hər gün göndəriləcək.

**b) Bot daim işləmirsə** — `--once` rejimi bir dəfə analiz edib göndərir və çıxır:

```bash
python bot.py --once
python bot.py --once --tarix 2026-12-06      # konkret tarix
```

Bunu cron / Windows Task Scheduler / GitHub Actions ilə planlaşdırın. Linux cron nümunəsi (09:00 Bakı):

```
0 9 * * * cd /home/user/xg_bot && .venv/bin/python bot.py --once >> data/once.log 2>&1
```

GitHub Actions üçün hazır fayl var: `.github/workflows/daily.yml` (repo → Settings → Secrets → Actions
bölməsinə `TELEGRAM_BOT_TOKEN` və `TELEGRAM_CHAT_ID` əlavə edin).

## 5. Parametrlər (`.env`)

| Parametr | Standart | İzah |
|---|---|---|
| `XG_THRESHOLD` | `1.0` | son oyunda xG bu həddən **böyük** olmalıdır |
| `SCORELESS_MATCHES` | `2` | neçə ardıcıl oyunda 0 qol |
| `IGNORE_FRIENDLIES` | `false` | `true` olsa yoldaşlıq oyunları "son oyunlar" sayılmır |
| `ONLY_LEAGUES_WITH_STATS` | `true` | yalnız ətraflı statistikası (deməli xG-si) olan liqalar yoxlanılır — sorğu sayını 3–5 dəfə azaldır |
| `EXCLUDE_KEYWORDS` | `U17,…,U23,Youth,Amateur,Friendl` | adında bu sözlər olan liqa/komandalar kənarda qalır; `Women` əlavə etmək olar; `none` = filtr yoxdur |
| `INCLUDE_KEYWORDS` | boş | doludursa **yalnız** bu ölkə/liqalar: `England,Spain,Italy,Germany,France,Turkey` |
| `DAILY_TIME` | boş | gündəlik hesabat saatı, məs. `09:00` |
| `ALLOWED_USER_IDS` | boş | botu yalnız bu istifadəçilər işlədə bilsin |
| `WORKERS` / `MIN_REQUEST_INTERVAL` | `2` / `1.0` | paralel sorğu sayı və sorğular arası fasilə (san). Sürət limitini fasilə müəyyən edir |

## 6. Necə işləyir və nə qədər çəkir

1. Hədəf günlərin bütün oyunları çəkilir (`scheduled-events`, 3 gün üçün ~10 sorğu).
2. Başlamamış, filtrdən keçən oyunlardakı hər komanda üçün son oyunlar çəkilir (**1 sorğu / komanda**).
3. Son N oyunu qolsuz olan komandalar üçün son oyunun statistikası çəkilir (**1 sorğu**) və xG oxunur;
   uyğun gələnlərin əvvəlki qolsuz oyunlarının xG-si də göstərmək üçün çəkilir.
4. Nəticə tarixə → liqaya görə qruplaşdırılıb göndərilir (4096 simvol limitinə görə lazım olsa bir neçə mesaj).

Sorğular arası ~1 saniyə fasilə ilə **1000 komanda ≈ 17 dəqiqə** çəkir. Cavablar keşlənir:
cədvəl 1 saat, komandanın son oyunları 6 saat, bitmiş oyunun statistikası 30 gün — eyni gün ikinci
analiz çox sürətli olur. Analizi sürətləndirmək üçün `INCLUDE_KEYWORDS` ilə liqaları məhdudlaşdırın.

## 7. SofaScore barədə vacib qeydlər

* Bu **rəsmi API deyil** — SofaScore formatı dəyişə və ya bloklaya bilər. Kod buna hazırdır:
  `curl_cffi` ilə brauzer TLS-imzası, alternativ domen (`api.` ↔ `www.`), 403/429-da gözləyib
  yenidən cəhd, 429-da 30 san-dan başlayan artan gözləmə.
* Davamlı 403 alırsınızsa: `MIN_REQUEST_INTERVAL`-ı artırın (2.0), `WORKERS=1` edin, `/kes_temizle` etməyin
  (keş sorğuya qənaət edir). Datacenter IP-dən (GitHub Actions, bəzi VPS-lər) blok ehtimalı ev internetindən çoxdur.
* xG yalnız SofaScore-un ətraflı statistika verdiyi liqalarda var (Avropanın əsas liqaları, bir çox 2-ci divizion
  və s.). xG-si olmayan qolsuz komandalar hesabatda ayrıca sayla göstərilir — hansı liqaların əhatə olunduğunu
  ilk bir-iki hesabatdan görəcəksiniz.
* Format dəyişsə, sahə adlarını yoxlamaq üçün:

```bash
python sofascore.py gun 2026-12-05      # günün oyunları + bir oyunun bütün sahələri
python sofascore.py komanda 38          # komandanın son oyunları (team id)
python sofascore.py xg 12345678         # oyunun xG-si (event id)
```

Kod bu sahələrə əsaslanır: `events[].status.type`, `startTimestamp`, `homeTeam/awayTeam.id,name`,
`homeScore/awayScore.current`, `tournament.uniqueTournament.hasEventPlayerStatistics`, `hasXg`,
statistikada `period="ALL"` → `statisticsItems[].key="expectedGoals"` → `homeValue/awayValue`.

## 8. Testlər

Məntiq saxta SofaScore məlumatı ilə yoxlanılır (şəbəkə lazım deyil):

```bash
pip install pytest
python -m pytest -q tests
```

## Fayl strukturu

```
bot.py          Telegram botu: komandalar, gündəlik planlayıcı, --once rejimi
analyzer.py     meyar məntiqi (son N oyun qolsuz + son oyun xG > hədd)
sofascore.py    SofaScore müştərisi: sürət limiti, retry, keş, xG oxunması, probe CLI
formatter.py    Telegram HTML mesajı və 4096 limitinə bölmə
config.py       .env parametrləri
cache.py        SQLite keşi
tests/          pytest testləri və saxta məlumat
.github/workflows/daily.yml   serversiz gündəlik variant
```
