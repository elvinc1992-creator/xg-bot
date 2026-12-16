"""Parametrlər — .env faylından (və ya mühit dəyişənlərindən) oxunur."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()

DEFAULT_EXCLUDE = "U17,U18,U19,U20,U21,U23,Youth,Amateur,Friendl"


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name).lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on", "bəli", "beli", "hə", "he"}


def _env_list(name: str, default: str = "") -> list[str]:
    raw = _env(name)
    if raw.lower() in {"none", "-", "yox"}:
        return []
    raw = raw or default
    return [x.strip() for x in raw.split(",") if x.strip()]


@dataclass
class StreakCfg:
    """Seriya ekranının parametrləri (us = 2.5 alt, bs = qol/qol)."""
    key: str
    metric: str            # under | over | btts | no_btts
    window: int
    current_min: int
    prev_max: int
    max_goals: int         # under: cəmi ≤ max_goals; over: cəmi > max_goals
    min_matches: int
    side: str              # any | home | away | both

    @property
    def min_needed(self) -> int:
        return max(1, min(self.min_matches, self.window))


@dataclass
class Settings:
    # --- Telegram -----------------------------------------------------------
    bot_token: str = field(default_factory=lambda: _env("TELEGRAM_BOT_TOKEN"))
    # Gündəlik hesabat / --once rejimi üçün əsas chat (boş ola bilər, /abune ilə də olur)
    chat_id: str = field(default_factory=lambda: _env("TELEGRAM_CHAT_ID"))
    # Boşdursa hamı istifadə edə bilər; doludursa yalnız bu user ID-lər
    allowed_user_ids: set[int] = field(
        default_factory=lambda: {int(x) for x in _env_list("ALLOWED_USER_IDS")}
    )
    # "09:00" kimi; boşdursa gündəlik avtomatik hesabat söndürülür
    daily_time: str = field(default_factory=lambda: _env("DAILY_TIME"))
    timezone: str = field(default_factory=lambda: _env("TIMEZONE", "Asia/Baku"))

    # --- Hansı günlər analiz olunsun ---------------------------------------------
    #   week    = bugündən bu həftənin bazar gününə qədər (daxil)
    #   weekend = bugün + sabah + bazar
    #   7       = bugündən 7 gün
    #   2026-12-13 = bugündən həmin tarixə qədər (daxil)
    target_days: str = field(default_factory=lambda: _env("TARGET_DAYS", "week"))

    # --- Ekranlar ----------------------------------------------------------------
    screen_us: bool = field(default_factory=lambda: _env_bool("SCREEN_US", True))
    screen_bs: bool = field(default_factory=lambda: _env_bool("SCREEN_BS", True))
    screen_tb: bool = field(default_factory=lambda: _env_bool("SCREEN_TB", False))
    screen_gg: bool = field(default_factory=lambda: _env_bool("SCREEN_GG", False))
    screen_var: bool = field(default_factory=lambda: _env_bool("SCREEN_VAR", False))
    screen_hb: bool = field(default_factory=lambda: _env_bool("SCREEN_HB", False))
    screen_pr: bool = field(default_factory=lambda: _env_bool("SCREEN_PR", False))
    screen_yc: bool = field(default_factory=lambda: _env_bool("SCREEN_YC", False))
    screen_o35: bool = field(default_factory=lambda: _env_bool("SCREEN_O35", False))
    screen_o25: bool = field(default_factory=lambda: _env_bool("SCREEN_O25", False))
    screen_ht: bool = field(default_factory=lambda: _env_bool("SCREEN_HT", False))
    screen_btts: bool = field(default_factory=lambda: _env_bool("SCREEN_BTTS", False))
    screen_xg: bool = field(default_factory=lambda: _env_bool("SCREEN_XG", False))
    screen_streak: bool = field(default_factory=lambda: _env_bool("SCREEN_STREAK", False))

    # --- "2.5 alt seriya" ekranı -------------------------------------------------------------
    # Komandanın son WINDOW oyununa (bütün turnirlər) baxılır: hazırkı ardıcıl "≤ MAX_GOALS qol" seriyası
    # ≥ CURRENT_MIN olmalı, həmin pəncərədə ondan əvvəlki ən uzun belə seriya ≤ PREV_MAX olmalıdır.
    # SIDE: "any" — ev sahibi və ya qonaq (biri ödəsə kifayətdir), "home" / "away" / "both".
    us_metric: str = field(default_factory=lambda: _env("US_METRIC", "under").strip().lower())
    us_window: int = field(default_factory=lambda: int(_env("US_WINDOW", "25")))
    us_current_min: int = field(default_factory=lambda: int(_env("US_CURRENT_MIN", "5")))
    us_prev_max: int = field(default_factory=lambda: int(_env("US_PREV_MAX", "4")))
    us_max_goals: int = field(default_factory=lambda: int(_env("US_MAX_GOALS", "2")))
    us_min_matches: int = field(default_factory=lambda: int(_env("US_MIN_MATCHES", "25")))
    us_side: str = field(default_factory=lambda: _env("US_SIDE", "any").strip().lower())
    # --- "Qol/qol seriya" ekranı — eyni məntiq, meyar: oyunda hər iki komanda qol vurub (BS_METRIC: btts | no_btts |
    # under | over). Hər iki seriya ekranı eyni anda açıq ola bilər (ayrıca mesaj).
    bs_metric: str = field(default_factory=lambda: _env("BS_METRIC", "btts").strip().lower())
    bs_window: int = field(default_factory=lambda: int(_env("BS_WINDOW", "25")))
    bs_current_min: int = field(default_factory=lambda: int(_env("BS_CURRENT_MIN", "5")))
    bs_prev_max: int = field(default_factory=lambda: int(_env("BS_PREV_MAX", "4")))
    bs_max_goals: int = field(default_factory=lambda: int(_env("BS_MAX_GOALS", "2")))
    bs_min_matches: int = field(default_factory=lambda: int(_env("BS_MIN_MATCHES", "25")))
    bs_side: str = field(default_factory=lambda: _env("BS_SIDE", "any").strip().lower())

    def streak_cfg(self, key: str) -> "StreakCfg":
        """Seriya ekranının parametrləri: key = "us" (2.5 alt) və ya "bs" (qol/qol)."""
        g = lambda name: getattr(self, f"{key}_{name}")  # noqa: E731
        return StreakCfg(key=key, metric=g("metric"), window=g("window"), current_min=g("current_min"),
                         prev_max=g("prev_max"), max_goals=g("max_goals"), min_matches=g("min_matches"), side=g("side"))

    # --- "Cədvəl" ekranı --------------------------------------------------------------------
    # Ev sahibi son HOME_SCORELESS oyunda qol vurmayıb, son HOME_LOST oyunda məğlub; qonaq son AWAY_SCORELESS oyunda
    # qol vurmayıb, son AWAY_LOST oyunda məğlub. Cədvəl: TOP_SIDE ("away" | "home") tərəf ilk TOP_N-dədir, digər tərəf
    # TOP_N-dən aşağıdadır. H2H: son H2H_LAST oyunun ən azı H2H_BTTS_MIN-i qol/qol.
    tb_home_scoreless: int = field(default_factory=lambda: int(_env("TB_HOME_SCORELESS", "3")))
    tb_home_lost: int = field(default_factory=lambda: int(_env("TB_HOME_LOST", "1")))
    tb_away_scoreless: int = field(default_factory=lambda: int(_env("TB_AWAY_SCORELESS", "1")))
    tb_away_lost: int = field(default_factory=lambda: int(_env("TB_AWAY_LOST", "1")))
    tb_top_side: str = field(default_factory=lambda: _env("TB_TOP_SIDE", "away").strip().lower())
    tb_top_n: int = field(default_factory=lambda: int(_env("TB_TOP_N", "6")))
    tb_h2h_last: int = field(default_factory=lambda: int(_env("TB_H2H_LAST", "5")))
    tb_h2h_btts_min: int = field(default_factory=lambda: int(_env("TB_H2H_BTTS_MIN", "2")))

    # --- "H2H BTTS" ekranı ------------------------------------------------------------------
    # Ev sahibi son HOME_SCORELESS, qonaq son AWAY_SCORELESS oyunda qol vurmayıb; aralarındakı son H2H_LAST oyundan
    # sonuncusu qol/qol olmayıb (H2H_LAST_NO_BTTS), ondan əvvəlkilərin ən azı H2H_BTTS_MIN-i qol/qol olub.
    gg_home_scoreless: int = field(default_factory=lambda: int(_env("GG_HOME_SCORELESS", "1")))
    gg_away_scoreless: int = field(default_factory=lambda: int(_env("GG_AWAY_SCORELESS", "1")))
    gg_h2h_last: int = field(default_factory=lambda: int(_env("GG_H2H_LAST", "5")))
    gg_h2h_last_no_btts: bool = field(default_factory=lambda: _env_bool("GG_H2H_LAST_NO_BTTS", True))
    gg_h2h_btts_min: int = field(default_factory=lambda: int(_env("GG_H2H_BTTS_MIN", "4")))

    # --- "VAR" ekranı -----------------------------------------------------------------------
    # Ev sahibi son HOME_LOST oyunda məğlub; qonaq son AWAY_LOST oyunda məğlub; hər iki komandanın son NO_VAR_N
    # oyununun heç birində VAR baxışı olmayıb; aralarındakı son H2H_LAST oyunun ən azı H2H_MIN-ində VAR baxışı olub.
    var_home_lost: int = field(default_factory=lambda: int(_env("VAR_HOME_LOST", "2")))
    var_away_lost: int = field(default_factory=lambda: int(_env("VAR_AWAY_LOST", "1")))
    var_no_var_n: int = field(default_factory=lambda: int(_env("VAR_NO_VAR_N", "2")))
    var_h2h_last: int = field(default_factory=lambda: int(_env("VAR_H2H_LAST", "5")))
    var_h2h_min: int = field(default_factory=lambda: int(_env("VAR_H2H_MIN", "1")))

    # --- "HT BTTS" ekranı -------------------------------------------------------------------
    # Ev sahibi: son HOME_SCORELESS oyunda qol vurmayıb, son HOME_LOST oyunda məğlub. Qonaq: son AWAY_SCORELESS oyunda
    # qol vurmayıb, son AWAY_LOST oyunda məğlub. Hər iki komanda: son HT_NO_BTTS_N oyunda 1-ci hissə qol/qol olmayıb;
    # son HT_BTTS_OF oyunun ən azı HT_BTTS_MIN-ində 1-ci hissə qol/qol olub. H2H: son H2H_LAST oyunun ən azı
    # H2H_OVER35_MIN-i 3.5 üst və ən azı H2H_OVER25_MIN-i 2.5 üst (3.5 üst oyun 2.5 üst kimi də sayılır).
    hb_home_scoreless: int = field(default_factory=lambda: int(_env("HB_HOME_SCORELESS", "1")))
    hb_home_lost: int = field(default_factory=lambda: int(_env("HB_HOME_LOST", "1")))
    hb_away_scoreless: int = field(default_factory=lambda: int(_env("HB_AWAY_SCORELESS", "1")))
    hb_away_lost: int = field(default_factory=lambda: int(_env("HB_AWAY_LOST", "1")))
    hb_ht_no_btts_n: int = field(default_factory=lambda: int(_env("HB_HT_NO_BTTS_N", "3")))
    hb_ht_btts_of: int = field(default_factory=lambda: int(_env("HB_HT_BTTS_OF", "10")))
    hb_ht_btts_min: int = field(default_factory=lambda: int(_env("HB_HT_BTTS_MIN", "2")))
    hb_h2h_last: int = field(default_factory=lambda: int(_env("HB_H2H_LAST", "6")))
    hb_h2h_over35_min: int = field(default_factory=lambda: int(_env("HB_H2H_OVER35_MIN", "1")))
    hb_h2h_over25_min: int = field(default_factory=lambda: int(_env("HB_H2H_OVER25_MIN", "1")))

    # --- "Penalty & Red" ekranı -------------------------------------------------------------
    # Hər iki komanda: son NO_RED_N oyunda qırmızı vərəqə olmasın; ondan əvvəlki RED_NEXT_N oyunun ən azı
    # RED_NEXT_MIN-ində qırmızı olsun. Aralarındakı (h2h) son H2H_LAST oyun: sonuncuda nə qırmızı, nə penalti
    # (H2H_LAST_CLEAN); ən azı H2H_RED_PEN_MIN oyunda həm qırmızı, həm penalti (H2H_RED_PEN_SAME: eyni oyunda);
    # ən azı H2H_OVER35_MIN oyun 3.5 üst. PR_COUNT: "total" — oyundakı hər iki komanda; "own" — yalnız komandanın özü
    pr_count: str = field(default_factory=lambda: _env("PR_COUNT", "total").strip().lower())
    pr_no_red_n: int = field(default_factory=lambda: int(_env("PR_NO_RED_N", "4")))
    pr_red_next_n: int = field(default_factory=lambda: int(_env("PR_RED_NEXT_N", "4")))
    pr_red_next_min: int = field(default_factory=lambda: int(_env("PR_RED_NEXT_MIN", "1")))
    pr_h2h_last: int = field(default_factory=lambda: int(_env("PR_H2H_LAST", "5")))
    pr_h2h_last_clean: bool = field(default_factory=lambda: _env_bool("PR_H2H_LAST_CLEAN", True))
    pr_h2h_red_pen_min: int = field(default_factory=lambda: int(_env("PR_H2H_RED_PEN_MIN", "1")))
    pr_h2h_red_pen_same: bool = field(default_factory=lambda: _env_bool("PR_H2H_RED_PEN_SAME", True))
    pr_h2h_over35_min: int = field(default_factory=lambda: int(_env("PR_H2H_OVER35_MIN", "1")))

    # --- "Yellow Card" ekranı ---------------------------------------------------------------
    # Hər iki komanda: son N oyunda sarı vərəqə ≤ UNDER_MAX ("2.5 alt"); OVER_POSITIONS-dakı oyunlardan
    # (3 = sondan 3-cü) ən azı birində ≥ OVER_MIN ("3.5 üst"); cədvəldə xal fərqi < POINTS_DIFF_MAX.
    # YC_COUNT: "total" — oyundakı bütün sarı vərəqələr (hər iki komanda birlikdə); "own" — yalnız komandanın özü
    yc_count: str = field(default_factory=lambda: _env("YC_COUNT", "total").strip().lower())
    yc_under_n: int = field(default_factory=lambda: int(_env("YC_UNDER_N", "2")))
    yc_under_max: int = field(default_factory=lambda: int(_env("YC_UNDER_MAX", "2")))
    yc_over_positions: list[int] = field(
        default_factory=lambda: [int(x) for x in _env_list("YC_OVER_POSITIONS", "3,4")]
    )
    yc_over_min: int = field(default_factory=lambda: int(_env("YC_OVER_MIN", "4")))
    yc_points_diff_max: int = field(default_factory=lambda: int(_env("YC_POINTS_DIFF_MAX", "6")))

    # --- "Over 3.5" ekranı -------------------------------------------------------------------
    # Hər şərt üçün 0 = şərt yoxdur (O35_AWAY_MAX_GOALS üçün -1).
    # Ev sahibi: son SCORELESS oyunda qol vurmayıb; son UNDER25 oyun 2.5 alt; son UNDER35 oyun 3.5 alt (≤ 3 qol);
    # son OVER25_OF oyunun ən azı OVER25_MIN-i 2.5 üst (tam 3 qol); son OVER35_OF oyunun ən azı OVER35_MIN-i 3.5 üst
    o35_home_scoreless: int = field(default_factory=lambda: int(_env("O35_HOME_SCORELESS", "1")))
    o35_home_under25: int = field(default_factory=lambda: int(_env("O35_HOME_UNDER25", "0")))
    o35_home_under35: int = field(default_factory=lambda: int(_env("O35_HOME_UNDER35", "2")))
    o35_home_over25_of: int = field(default_factory=lambda: int(_env("O35_HOME_OVER25_OF", "0")))
    o35_home_over25_min: int = field(default_factory=lambda: int(_env("O35_HOME_OVER25_MIN", "0")))
    o35_home_over35_of: int = field(default_factory=lambda: int(_env("O35_HOME_OVER35_OF", "10")))
    o35_home_over35_min: int = field(default_factory=lambda: int(_env("O35_HOME_OVER35_MIN", "3")))
    # Qonaq: son LOST oyunda məğlub; son oyunda vurduğu qol ≤ MAX_GOALS; son UNDER25 oyun 2.5 alt; son UNDER35 oyun
    # 3.5 alt; son OVER35_OF oyunun ən azı OVER35_MIN-i 3.5 üst
    o35_away_lost: int = field(default_factory=lambda: int(_env("O35_AWAY_LOST", "1")))
    o35_away_max_goals: int = field(default_factory=lambda: int(_env("O35_AWAY_MAX_GOALS", "1")))
    o35_away_under25: int = field(default_factory=lambda: int(_env("O35_AWAY_UNDER25", "0")))
    o35_away_under35: int = field(default_factory=lambda: int(_env("O35_AWAY_UNDER35", "2")))
    o35_away_over35_of: int = field(default_factory=lambda: int(_env("O35_AWAY_OVER35_OF", "10")))
    o35_away_over35_min: int = field(default_factory=lambda: int(_env("O35_AWAY_OVER35_MIN", "3")))
    # Qarşılıqlı son N oyunun ən azı M-i 3.5 üst
    o35_h2h_last: int = field(default_factory=lambda: int(_env("O35_H2H_LAST", "6")))
    o35_h2h_over35_min: int = field(default_factory=lambda: int(_env("O35_H2H_OVER35_MIN", "2")))

    # --- "Over 2.5" ekranı -------------------------------------------------------------------
    # Ev sahibi: son N oyun 2.5 alt (N = MIN..MAX, tam olaraq), seriyadan dərhal əvvəlki K oyun 2.5 üst
    o25_home_under_min: int = field(default_factory=lambda: int(_env("O25_HOME_UNDER_MIN", "4")))
    o25_home_under_max: int = field(default_factory=lambda: int(_env("O25_HOME_UNDER_MAX", "5")))
    o25_home_over_before: int = field(default_factory=lambda: int(_env("O25_HOME_OVER_BEFORE", "2")))
    # Qonaq: son N oyunda qol vurmayıb və son M oyunda məğlub (0 = şərt yoxdur)
    o25_away_scoreless: int = field(default_factory=lambda: int(_env("O25_AWAY_SCORELESS", "1")))
    o25_away_lost: int = field(default_factory=lambda: int(_env("O25_AWAY_LOST", "1")))
    # Qarşılıqlı son N oyunun ən azı A-sı 2.5 üst və ən azı B-si 3.5 üst
    o25_h2h_last: int = field(default_factory=lambda: int(_env("O25_H2H_LAST", "5")))
    o25_h2h_over25_min: int = field(default_factory=lambda: int(_env("O25_H2H_OVER25_MIN", "1")))
    o25_h2h_over35_min: int = field(default_factory=lambda: int(_env("O25_H2H_OVER35_MIN", "1")))

    # --- "HT 0.5+" ekranı (1-ci hissədə qol) -------------------------------------------
    # Forma qaydaları "ev-qonaq" cütləri kimi, vergüllə: "3-0" = ev sahibi son 3 oyunda 1-ci hissə 0.5 alt;
    # "0-1" = qonaq son oyunda 1-ci hissə 0.5 alt; "3-1" = hər ikisi eyni anda. Qaydalardan BİRİ ödənsə kifayətdir.
    ht_form_rules: list[str] = field(default_factory=lambda: _env_list("HT_FORM_RULES", "3-0"))
    # Əlavə (VƏ) şərt: ev sahibi / qonaq son N oyunda tam oyun 1.5 alt (cəmi ≤ 1 qol); 0 = şərt yoxdur
    ht_home_under15: int = field(default_factory=lambda: int(_env("HT_HOME_UNDER15", "0")))
    ht_away_under15: int = field(default_factory=lambda: int(_env("HT_AWAY_UNDER15", "2")))
    # Qarşılıqlı son N oyunun ən azı M-i 1.5 üst (cəmi ≥ 2 qol)
    ht_h2h_last: int = field(default_factory=lambda: int(_env("HT_H2H_LAST", "5")))
    ht_h2h_over15_min: int = field(default_factory=lambda: int(_env("HT_H2H_OVER15_MIN", "3")))
    # Qarşılıqlı SON oyunun 1-ci hissəsi 0.5 üst olmalıdır
    ht_h2h_last_ht_over: bool = field(default_factory=lambda: _env_bool("HT_H2H_LAST_HT_OVER", False))

    # --- "BTTS nəticələri" ekranı ----------------------------------------------------
    # Hər şərt üçün 0 = şərt tətbiq olunmur.
    # Ev sahibi: son N oyunda qol vurmayıb / son N oyunda qol-qol olmayıb / son M oyunda məğlub / qələbə əmsalı < X
    btts_home_scoreless: int = field(default_factory=lambda: int(_env("BTTS_HOME_SCORELESS", "2")))
    btts_home_no_btts: int = field(default_factory=lambda: int(_env("BTTS_HOME_NO_BTTS", "0")))
    btts_home_lost: int = field(default_factory=lambda: int(_env("BTTS_HOME_LOST", "2")))          # son M oyunun HAMISINDA məğlub
    btts_home_lost_of: int = field(default_factory=lambda: int(_env("BTTS_HOME_LOST_OF", "0")))    # son N oyunun ...
    btts_home_lost_min: int = field(default_factory=lambda: int(_env("BTTS_HOME_LOST_MIN", "0")))  # ... ən azı K-sında məğlub
    btts_home_max_odds: float = field(default_factory=lambda: float(_env("BTTS_HOME_MAX_ODDS", "0")))
    btts_home_min_xg: float = field(default_factory=lambda: float(_env("BTTS_HOME_MIN_XG", "0")))
    # Qonaq: eyni şərtlər
    btts_away_scoreless: int = field(default_factory=lambda: int(_env("BTTS_AWAY_SCORELESS", "0")))
    btts_away_no_btts: int = field(default_factory=lambda: int(_env("BTTS_AWAY_NO_BTTS", "4")))
    btts_away_lost: int = field(default_factory=lambda: int(_env("BTTS_AWAY_LOST", "0")))
    btts_away_lost_of: int = field(default_factory=lambda: int(_env("BTTS_AWAY_LOST_OF", "4")))
    btts_away_lost_min: int = field(default_factory=lambda: int(_env("BTTS_AWAY_LOST_MIN", "2")))
    btts_away_max_odds: float = field(default_factory=lambda: float(_env("BTTS_AWAY_MAX_ODDS", "0")))
    btts_away_min_xg: float = field(default_factory=lambda: float(_env("BTTS_AWAY_MIN_XG", "0")))
    # Qarşılıqlı son N oyunun ən azı M-i qol-qol ilə bitib
    btts_h2h_last: int = field(default_factory=lambda: int(_env("BTTS_H2H_LAST", "5")))
    btts_h2h_min: int = field(default_factory=lambda: int(_env("BTTS_H2H_MIN", "2")))
    # Əmsal üçün bukmeker üstünlük sırası (API-Football id-ləri): 8=Bet365, 11=1xBet, 4=Pinnacle, 6=Bwin, 16=Unibet.
    # Heç biri yoxdursa, mövcud bukmekerlərin ortalaması götürülür.
    odds_bookmakers: list[int] = field(
        default_factory=lambda: [int(x) for x in _env_list("ODDS_BOOKMAKERS", "8,11,4,6,16")]
    )

    # --- Seriya ekranı: son N oyun ardıcıl "qol-qol yox" və bu, son K oyundakı maksimumdur ---
    streak_min: int = field(default_factory=lambda: int(_env("STREAK_MIN", "3")))
    streak_lookback: int = field(default_factory=lambda: int(_env("STREAK_LOOKBACK", "30")))
    # Seriyanı qiymətləndirmək üçün komandanın ən azı neçə oyunu olmalıdır
    streak_min_matches: int = field(default_factory=lambda: int(_env("STREAK_MIN_MATCHES", "10")))
    # true olsa: əvvəl də eyni uzunluqda (bitmiş) seriya olmalıdır — "tavan" artıq görünüb
    streak_require_previous: bool = field(
        default_factory=lambda: _env_bool("STREAK_REQUIRE_PREVIOUS", False)
    )

    # --- xG ekranı meyarları ---------------------------------------------------
    xg_threshold: float = field(default_factory=lambda: float(_env("XG_THRESHOLD", "1.0")))
    scoreless_matches: int = field(default_factory=lambda: int(_env("SCORELESS_MATCHES", "2")))
    ignore_friendlies: bool = field(default_factory=lambda: _env_bool("IGNORE_FRIENDLIES", False))
    # Yalnız ətraflı statistikası (deməli xG-si) olan liqalar yoxlanılsın
    only_leagues_with_stats: bool = field(
        default_factory=lambda: _env_bool("ONLY_LEAGUES_WITH_STATS", True)
    )
    # Bu sözlərdən biri ölkə/liqa/komanda adında varsa oyun kənara qoyulur
    exclude_keywords: list[str] = field(
        default_factory=lambda: _env_list("EXCLUDE_KEYWORDS", DEFAULT_EXCLUDE)
    )
    # Doludursa yalnız bu sözlərdən biri keçən liqalar/ölkələr yoxlanılır
    include_keywords: list[str] = field(default_factory=lambda: _env_list("INCLUDE_KEYWORDS"))

    # --- Məlumat mənbəyi -----------------------------------------------------
    # "apifootball" (rəsmi API, serverdən/GitHub-dan işləyir) və ya "sofascore" (pulsuz, yalnız ev internetindən)
    data_provider: str = field(default_factory=lambda: _env("DATA_PROVIDER", "apifootball").lower())
    api_football_key: str = field(default_factory=lambda: _env("API_FOOTBALL_KEY"))
    # Sorğular arası fasilə (san). Pulsuz planın dəqiqəlik limiti var; Pro planda 0.5 etmək olar
    api_football_interval: float = field(
        default_factory=lambda: float(_env("API_FOOTBALL_INTERVAL", "3.0"))
    )
    # Komandaların son oyunlarını tapmaq üçün neçə günün nəticələri çəkilsin (1 sorğu / gün)
    past_days: int = field(default_factory=lambda: int(_env("PAST_DAYS", "21")))
    # Bir işləmədə ən çox neçə sorğu (pulsuz plan: gündə 100)
    max_requests_per_run: int = field(default_factory=lambda: int(_env("MAX_REQUESTS_PER_RUN", "90")))

    # --- SofaScore sorğuları -------------------------------------------------
    workers: int = field(default_factory=lambda: int(_env("WORKERS", "2")))
    min_request_interval: float = field(
        default_factory=lambda: float(_env("MIN_REQUEST_INTERVAL", "1.0"))
    )
    data_dir: str = field(default_factory=lambda: _env("DATA_DIR", "data"))


settings = Settings()
