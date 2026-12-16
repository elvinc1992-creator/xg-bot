"""
Analiz məntiqi.

Hədəf günlərdə (standart: bugün, sabah və bazar günü) oynanacaq oyunlardakı hər
komanda üçün:
  1. son N bitmiş oyunu götürülür (standart N = 2, bütün turnirlər);
  2. hər ikisində komanda 0 qol vurubsa — "qolsuz" sayılır;
  3. qolsuz komandanın ƏN SON oyunundakı xG-si həddən (standart 1.0) böyükdürsə —
     komanda siyahıya düşür.
"""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable, Optional
from zoneinfo import ZoneInfo

from config import Settings

log = logging.getLogger(__name__)

ProgressFn = Callable[[int, int, str], None]


# ---- tarix köməkçiləri -------------------------------------------------------

def next_sunday(today: date) -> date:
    """Növbəti bazar günü (bugün bazardırsa — bugün)."""
    return today + timedelta(days=(6 - today.weekday()) % 7)


def target_dates(today: date) -> list[date]:
    """Bugün, sabah və bazar günü — təkrarsız, sıralanmış."""
    return sorted({today, today + timedelta(days=1), next_sunday(today)})


def target_dates_for(mode: Optional[str], today: date) -> list[date]:
    """
    TARGET_DAYS rejimi:
      week        -> bugündən bu həftənin bazar gününə qədər (daxil)
      weekend     -> bugün + sabah + bazar
      7           -> bugündən 7 gün
      2026-12-13  -> bugündən həmin tarixə qədər (daxil)
    """
    m = (mode or "week").strip().lower()
    if m in ("weekend", "bazar", "hefte-sonu", "həftə-sonu"):
        return target_dates(today)
    if m in ("week", "hefte", "həftə"):
        return [today + timedelta(days=i) for i in range((6 - today.weekday()) % 7 + 1)]
    if m.isdigit():
        return [today + timedelta(days=i) for i in range(max(1, min(int(m), 31)))]
    try:
        until = date.fromisoformat(m)
    except ValueError:
        log.warning("TARGET_DAYS tanınmadı: %r — 'week' götürülür", mode)
        return target_dates_for("week", today)
    if until < today:
        return [today]
    return [today + timedelta(days=i) for i in range((until - today).days + 1)]


def parse_date_args(args: Optional[str], today: date, default_mode: str = "week") -> list[date]:
    """
    /analiz komandasının arqumentlərini tarixlərə çevirir:
      (boş)            -> TARGET_DAYS rejiminə görə (standart: bu həftənin sonuna qədər)
      bugun sabah bazar
      hefte            -> bazar gününə qədər
      2026-12-06       -> konkret tarix (bir neçəsi ola bilər)
      3                -> növbəti 3 gün
    """
    if not args or not args.strip():
        return target_dates_for(default_mode, today)
    out: set[date] = set()
    for token in args.split():
        t = token.lower().replace("ü", "u").replace("ı", "i").replace("ə", "e")
        if t in ("bugun", "bu-gun", "today"):
            out.add(today)
        elif t in ("sabah", "tomorrow"):
            out.add(today + timedelta(days=1))
        elif t in ("bazar", "sunday"):
            out.add(next_sunday(today))
        elif t in ("hefte", "week"):
            out.update(target_dates_for("week", today))
        elif t.isdigit():
            n = int(t)
            if not 1 <= n <= 14:
                raise ValueError("Gün sayı 1–14 arasında olmalıdır.")
            out.update(today + timedelta(days=i) for i in range(n))
        else:
            try:
                out.add(date.fromisoformat(token))
            except ValueError:
                raise ValueError(
                    f"Tarixi başa düşmədim: {token}\n"
                    "Nümunə: /analiz bugun sabah bazar  və ya  /analiz 2026-12-06"
                ) from None
    return sorted(out)


# ---- məlumat strukturları ---------------------------------------------------

@dataclass
class PastMatch:
    event_id: int
    start: datetime
    home: str
    away: str
    home_goals: Optional[int]
    away_goals: Optional[int]
    tournament: str
    is_home: bool
    has_xg: Optional[bool] = None
    xg_for: Optional[float] = None
    xg_against: Optional[float] = None
    home_ht: Optional[int] = None     # 1-ci hissənin hesabı
    away_ht: Optional[int] = None
    yellow_for: Optional[int] = None  # komandanın bu oyundakı sarı vərəqəsi
    yellow_against: Optional[int] = None
    red_for: Optional[int] = None     # qırmızı vərəqə (komandanın özü / rəqib)
    red_against: Optional[int] = None
    pen_for: Optional[int] = None     # penalti — vurulan + vurulmayan (komandanın lehinə / rəqibin lehinə)
    pen_against: Optional[int] = None
    var_for: Optional[int] = None     # VAR baxışı (komandaya aid / rəqibə aid)
    var_against: Optional[int] = None

    @property
    def yellow_total(self) -> Optional[int]:
        """Oyundakı bütün sarı vərəqələr (hər iki komanda)."""
        if self.yellow_for is None or self.yellow_against is None:
            return None
        return self.yellow_for + self.yellow_against

    @property
    def yellow_home(self) -> Optional[int]:
        return self.yellow_for if self.is_home else self.yellow_against

    @property
    def yellow_away(self) -> Optional[int]:
        return self.yellow_against if self.is_home else self.yellow_for

    @property
    def red_total(self) -> Optional[int]:
        if self.red_for is None or self.red_against is None:
            return None
        return self.red_for + self.red_against

    @property
    def pen_total(self) -> Optional[int]:
        if self.pen_for is None or self.pen_against is None:
            return None
        return self.pen_for + self.pen_against

    @property
    def var_total(self) -> Optional[int]:
        if self.var_for is None or self.var_against is None:
            return None
        return self.var_for + self.var_against

    def home_away(self, kind: str) -> tuple[Optional[int], Optional[int]]:
        """kind: "red" | "pen" | "yellow" — (ev sahibi, qonaq) sırası ilə."""
        own, opp = getattr(self, f"{kind}_for"), getattr(self, f"{kind}_against")
        return (own, opp) if self.is_home else (opp, own)

    @property
    def goals_for(self) -> Optional[int]:
        return self.home_goals if self.is_home else self.away_goals

    @property
    def total_goals(self) -> Optional[int]:
        if self.home_goals is None or self.away_goals is None:
            return None
        return self.home_goals + self.away_goals

    @property
    def ht_total(self) -> Optional[int]:
        if self.home_ht is None or self.away_ht is None:
            return None
        return self.home_ht + self.away_ht

    @property
    def goals_against(self) -> Optional[int]:
        return self.away_goals if self.is_home else self.home_goals

    @property
    def lost(self) -> Optional[bool]:
        if self.goals_for is None or self.goals_against is None:
            return None
        return self.goals_for < self.goals_against


@dataclass
class TeamCheck:
    team_id: int
    team_name: str
    last_matches: list[PastMatch]
    scoreless: bool = False          # son N oyunda 0 qol
    last_xg: Optional[float] = None  # son oyundakı xG
    flagged: bool = False            # meyara uyğundur
    error: Optional[str] = None


@dataclass
class StreakCheck:
    """Seriya ekranı: komandanın son oyunlarında ardıcıl 'qol-qol yox' seriyası."""
    team_id: int
    team_name: str
    matches: list[PastMatch]          # ən yenisi birinci, ən çox lookback qədər
    evaluated: int = 0                # hesabı bilinən oyun sayı
    current: int = 0                  # hazırkı ardıcıl qol-qol-yox sayı
    longest: int = 0                  # pəncərədəki ən uzun seriya
    previous_at_max: int = 0          # əvvəl neçə dəfə eyni uzunluqda seriya olub
    flagged: bool = False
    error: Optional[str] = None


@dataclass
class Odds:
    home: float
    draw: Optional[float]
    away: float
    bookmaker: str = ""


@dataclass
class BttsCheck:
    """'BTTS nəticələri' ekranı: ev sahibi / qonaq forması, qələbə əmsalları və qarşılıqlı oyunlar."""
    home_matches: list[PastMatch] = field(default_factory=list)   # ev sahibinin son oyunları (yenisi birinci)
    away_matches: list[PastMatch] = field(default_factory=list)
    h2h: list[PastMatch] = field(default_factory=list)            # qarşılıqlı son oyunlar (ev sahibi baxımından)
    odds: Optional[Odds] = None
    home_ok: bool = False
    away_ok: bool = False
    odds_ok: bool = False
    odds_missing: bool = False       # forma keçib, amma əmsal tapılmayıb
    xg_ok: bool = False
    xg_missing: bool = False         # forma + əmsal keçib, amma son oyunun xG-si tapılmayıb
    h2h_ok: bool = False
    h2h_btts: int = 0
    flagged: bool = False
    error: Optional[str] = None


@dataclass
class HtCheck:
    """'HT 0.5+' ekranı: 1-ci hissə forması və qarşılıqlı oyunlar."""
    home_matches: list[PastMatch] = field(default_factory=list)
    away_matches: list[PastMatch] = field(default_factory=list)
    h2h: list[PastMatch] = field(default_factory=list)
    rule: Optional[tuple[int, int]] = None     # ödənən forma qaydası (ev N, qonaq M)
    under15_ok: bool = True                    # əlavə "son N oyun 1.5 alt" şərtləri
    form_ok: bool = False
    ht_missing: bool = False                   # 1-ci hissə hesabı tapılmayan oyun var
    h2h_over15: int = 0
    h2h_ok: bool = False
    last_h2h_ht_over: Optional[bool] = None
    flagged: bool = False
    error: Optional[str] = None


@dataclass
class O25Check:
    """'Over 2.5' ekranı: ev sahibinin 2.5 alt seriyası, qonağın son oyunu, qarşılıqlı oyunlar."""
    home_matches: list[PastMatch] = field(default_factory=list)
    away_matches: list[PastMatch] = field(default_factory=list)
    h2h: list[PastMatch] = field(default_factory=list)
    under_streak: int = 0            # ev sahibinin son ardıcıl 2.5 alt oyunlarının sayı
    home_ok: bool = False
    away_ok: bool = False
    h2h_over25: int = 0
    h2h_over35: int = 0
    h2h_ok: bool = False
    flagged: bool = False
    error: Optional[str] = None


@dataclass
class O35Check:
    """'Over 3.5' ekranı."""
    home_matches: list[PastMatch] = field(default_factory=list)
    away_matches: list[PastMatch] = field(default_factory=list)
    h2h: list[PastMatch] = field(default_factory=list)
    home_over25_count: int = 0       # ev sahibinin son K oyununda 2.5 üst sayı
    home_over35_count: int = 0       # ev sahibinin son K oyununda 3.5 üst sayı
    away_over35_count: int = 0       # qonağın son K oyununda 3.5 üst sayı
    home_ok: bool = False
    away_ok: bool = False
    h2h_over35: int = 0
    h2h_ok: bool = False
    flagged: bool = False
    error: Optional[str] = None


@dataclass
class UsTeam:
    """Bir komandanın '≤ N qol' seriya mənzərəsi (son WINDOW oyun)."""
    matches: list[PastMatch] = field(default_factory=list)
    current: int = 0                  # hazırkı ardıcıl seriya (ən son oyundan geriyə)
    prev_max: int = 0                 # pəncərədə hazırkı seriyadan əvvəlki ən uzun seriya
    ok: bool = False


@dataclass
class UsCheck:
    """'2.5 alt seriya' ekranı: hazırkı seriya pəncərədəki əvvəlki ən uzun seriyadan uzundur."""
    home: UsTeam = field(default_factory=UsTeam)
    away: UsTeam = field(default_factory=UsTeam)
    flagged: bool = False
    error: Optional[str] = None


@dataclass
class TbCheck:
    """'Cədvəl' ekranı: qolsuz/məğlub forma + cədvəl mövqeyi (biri ilk N-də, digəri aşağıda) + h2h qol/qol."""
    home_matches: list[PastMatch] = field(default_factory=list)
    away_matches: list[PastMatch] = field(default_factory=list)
    h2h: list[PastMatch] = field(default_factory=list)
    home_ok: bool = False
    away_ok: bool = False
    standings: Optional[dict] = None      # {"home": (xal, yer), "away": (xal, yer), "group": ad}
    table_ok: bool = False
    h2h_btts: int = 0
    h2h_ok: bool = False
    flagged: bool = False
    error: Optional[str] = None


@dataclass
class GgCheck:
    """'H2H BTTS' ekranı: hər iki komanda son oyunda qolsuz; aralarında sonuncu qol/qol yox, ondan əvvəlkilər qol/qol."""
    home_matches: list[PastMatch] = field(default_factory=list)
    away_matches: list[PastMatch] = field(default_factory=list)
    h2h: list[PastMatch] = field(default_factory=list)
    home_ok: bool = False
    away_ok: bool = False
    h2h_last_no_btts: Optional[bool] = None   # aralarındakı son oyun qol/qol olmayıb
    h2h_btts: int = 0                         # sonuncudan əvvəlki oyunlarda qol/qol sayı
    h2h_ok: bool = False
    flagged: bool = False
    error: Optional[str] = None


@dataclass
class VarCheck:
    """'VAR' ekranı: məğlub forma + son oyunlarda VAR yoxluğu + qarşılıqlı oyunlarda VAR."""
    home_matches: list[PastMatch] = field(default_factory=list)
    away_matches: list[PastMatch] = field(default_factory=list)
    h2h: list[PastMatch] = field(default_factory=list)
    home_ok: bool = False                 # məğlub şərti
    away_ok: bool = False
    home_var_ok: bool = False             # son N oyunda VAR baxışı olmayıb
    away_var_ok: bool = False
    var_missing: bool = False             # komandaların oyunlarında hadisə məlumatı yoxdur
    h2h_var: int = 0                      # VAR baxışı olan h2h oyun sayı
    h2h_ok: bool = False
    h2h_missing: bool = False
    flagged: bool = False
    error: Optional[str] = None


@dataclass
class HbCheck:
    """'HT BTTS' ekranı: qolsuz/məğlub forma, 1-ci hissə qol/qol nümunəsi, qarşılıqlı oyunlarda qol."""
    home_matches: list[PastMatch] = field(default_factory=list)
    away_matches: list[PastMatch] = field(default_factory=list)
    h2h: list[PastMatch] = field(default_factory=list)
    home_ok: bool = False                 # qolsuz + məğlub
    away_ok: bool = False
    home_ht_btts: int = 0                 # son K oyunda 1-ci hissə qol/qol sayı
    away_ht_btts: int = 0
    home_ht_ok: bool = False              # son N oyunda 1-ci hissə qol/qol yox + son K-da ≥ M qol/qol
    away_ht_ok: bool = False
    ht_missing: bool = False
    h2h_over35: int = 0
    h2h_over25: int = 0
    h2h_ok: bool = False
    flagged: bool = False
    error: Optional[str] = None


@dataclass
class PrCheck:
    """'Penalty & Red' ekranı: qırmızı vərəqə forması + qarşılıqlı oyunlarda qırmızı/penalti/qol."""
    home_matches: list[PastMatch] = field(default_factory=list)
    away_matches: list[PastMatch] = field(default_factory=list)
    h2h: list[PastMatch] = field(default_factory=list)
    home_ok: bool = False
    away_ok: bool = False
    events_missing: bool = False          # komandaların oyunlarında qırmızı/penalti məlumatı tapılmayıb
    h2h_last_clean: Optional[bool] = None # aralarındakı son oyunda nə qırmızı, nə penalti
    h2h_red_pen: int = 0                  # həm qırmızı, həm penalti olan h2h oyun sayı
    h2h_over35: int = 0
    h2h_ok: bool = False
    h2h_missing: bool = False
    flagged: bool = False
    error: Optional[str] = None


@dataclass
class YcCheck:
    """'Yellow Card' ekranı: sarı vərəqə forması və cədvəldə xal fərqi."""
    home_matches: list[PastMatch] = field(default_factory=list)
    away_matches: list[PastMatch] = field(default_factory=list)
    standings: Optional[dict] = None       # {"home": (xal, yer), "away": (xal, yer), "group": ad}
    points_diff: Optional[int] = None
    table_ok: bool = False
    home_ok: bool = False
    away_ok: bool = False
    cards_missing: bool = False            # sarı vərəqə statistikası tapılmayan oyun var
    flagged: bool = False
    error: Optional[str] = None


@dataclass
class UpcomingMatch:
    event_id: int
    start: datetime
    country: str
    tournament: str
    home_id: int
    home_name: str
    away_id: int
    away_name: str
    league_id: Optional[int] = None
    season: Optional[int] = None
    raw: Optional[dict] = None
    flags: list[TeamCheck] = field(default_factory=list)
    streak_flags: list[StreakCheck] = field(default_factory=list)
    btts: Optional[BttsCheck] = None
    ht: Optional[HtCheck] = None
    o25: Optional[O25Check] = None
    o35: Optional[O35Check] = None
    yc: Optional[YcCheck] = None
    pr: Optional[PrCheck] = None
    hb: Optional[HbCheck] = None
    var: Optional[VarCheck] = None
    gg: Optional[GgCheck] = None
    tb: Optional[TbCheck] = None
    us: Optional[UsCheck] = None
    bs: Optional[UsCheck] = None


@dataclass
class AnalysisResult:
    dates: list[date]
    matches: list[UpcomingMatch]   # xG ekranı: meyara uyğun komandası olan oyunlar
    events_checked: int
    teams_checked: int
    scoreless_teams: int
    no_xg_teams: int
    errors: int
    xg_threshold: float
    scoreless_matches: int
    requests_made: int
    duration_sec: float
    # seriya ekranı
    streak_matches: list[UpcomingMatch] = field(default_factory=list)
    streak_teams_evaluated: int = 0
    streak_errors: int = 0
    streak_min: int = 0
    streak_lookback: int = 0
    screen_xg: bool = True
    screen_streak: bool = False
    # BTTS nəticələri ekranı
    btts_matches: list[UpcomingMatch] = field(default_factory=list)
    btts_candidates: int = 0          # ev sahibi + qonaq forma şərtləri keçən oyunlar
    btts_odds_missing: int = 0        # forma keçib, əmsal tapılmayıb
    btts_xg_missing: int = 0          # son oyunun xG-si tapılmayıb
    btts_errors: int = 0
    screen_btts: bool = False
    # HT 0.5+ ekranı
    ht_matches: list[UpcomingMatch] = field(default_factory=list)
    ht_candidates: int = 0            # forma şərtini keçən (h2h yoxlanılan) oyunlar
    ht_missing: int = 0               # 1-ci hissə hesabı tapılmayan oyunlar
    ht_errors: int = 0
    screen_ht: bool = False
    # Over 2.5 ekranı
    o25_matches: list[UpcomingMatch] = field(default_factory=list)
    o25_candidates: int = 0           # forma şərtini keçən (h2h yoxlanılan) oyunlar
    o25_errors: int = 0
    screen_o25: bool = False
    # Over 3.5 ekranı
    o35_matches: list[UpcomingMatch] = field(default_factory=list)
    o35_candidates: int = 0
    o35_errors: int = 0
    screen_o35: bool = False
    # Yellow Card ekranı
    yc_matches: list[UpcomingMatch] = field(default_factory=list)
    yc_candidates: int = 0            # cədvəl şərtini keçən oyunlar
    yc_no_table: int = 0              # cədvəli olmayan (kubok və s.) oyunlar
    yc_cards_missing: int = 0         # sarı vərəqə statistikası tapılmayan oyunlar
    yc_errors: int = 0
    screen_yc: bool = False
    # Penalty & Red ekranı
    pr_matches: list[UpcomingMatch] = field(default_factory=list)
    pr_candidates: int = 0            # hər iki komandanın forma şərtini keçən oyunlar
    pr_events_missing: int = 0        # qırmızı/penalti məlumatı tapılmayan oyunlar
    pr_errors: int = 0
    screen_pr: bool = False
    # HT BTTS ekranı
    hb_matches: list[UpcomingMatch] = field(default_factory=list)
    hb_candidates: int = 0            # forma + 1-ci hissə şərtlərini keçən oyunlar
    hb_ht_missing: int = 0            # 1-ci hissə hesabı tapılmayan oyunlar
    hb_errors: int = 0
    screen_hb: bool = False
    # VAR ekranı
    var_matches: list[UpcomingMatch] = field(default_factory=list)
    var_candidates: int = 0           # məğlub şərtini keçən oyunlar
    var_missing: int = 0              # VAR məlumatı tapılmayan oyunlar
    var_errors: int = 0
    screen_var: bool = False
    # H2H BTTS ekranı
    gg_matches: list[UpcomingMatch] = field(default_factory=list)
    gg_candidates: int = 0            # hər iki komanda son oyunda qolsuz
    gg_errors: int = 0
    screen_gg: bool = False
    # Cədvəl ekranı
    tb_matches: list[UpcomingMatch] = field(default_factory=list)
    tb_candidates: int = 0            # forma şərtini keçən oyunlar
    tb_no_table: int = 0              # forma şərtini keçib, cədvəli tapılmayan (kubok və s.)
    tb_errors: int = 0
    screen_tb: bool = False
    # 2.5 alt seriya ekranı
    us_matches: list[UpcomingMatch] = field(default_factory=list)
    us_teams: int = 0                 # şərti ödəyən komanda sayı (bir oyunda 2 ola bilər)
    us_short: int = 0                 # oyun sayı kifayət etməyən komandalar
    us_errors: int = 0
    screen_us: bool = False
    # Qol/qol seriya ekranı (eyni struktur)
    bs_matches: list[UpcomingMatch] = field(default_factory=list)
    bs_teams: int = 0
    bs_short: int = 0
    bs_errors: int = 0
    screen_bs: bool = False


def btts_no(p: PastMatch) -> Optional[bool]:
    """Oyunda qol-qol olmayıb? (ən azı bir tərəf 0 vurub). Hesab bilinmirsə None."""
    if p.home_goals is None or p.away_goals is None:
        return None
    return p.home_goals == 0 or p.away_goals == 0


def _form_ok(past: list[PastMatch], scoreless_n: int, no_btts_n: int, lost_n: int,
             lost_of: int = 0, lost_min: int = 0) -> bool:
    """
    Komandanın son oyunları (yenisi birinci) verilən forma şərtlərini ödəyir? 0 = şərt yoxdur.
      scoreless_n — son N oyunda 0 qol;  no_btts_n — son N oyunda qol-qol yox;
      lost_n — son N oyunun hamısında məğlub;  lost_of/lost_min — son N oyunun ən azı K-sında məğlub.
    """
    need = max(scoreless_n, no_btts_n, lost_n, lost_of if lost_min else 0)
    if len(past) < need:
        return False
    if scoreless_n and not all(p.goals_for == 0 for p in past[:scoreless_n]):
        return False
    if no_btts_n and not all(btts_no(p) is True for p in past[:no_btts_n]):
        return False
    if lost_n and not all(p.lost is True for p in past[:lost_n]):
        return False
    if lost_of and lost_min and sum(1 for p in past[:lost_of] if p.lost is True) < lost_min:
        return False
    return True


def parse_ht_rules(rules: list[str]) -> list[tuple[int, int]]:
    """["3-0", "0-1"] -> [(3, 0), (0, 1)]; səhv yazılanlar atılır; boşdursa [(1, 0), (0, 1)]."""
    out: list[tuple[int, int]] = []
    for r in rules:
        try:
            a, b = (int(x) for x in str(r).strip().split("-", 1))
        except ValueError:
            log.warning("HT_FORM_RULES qaydası tanınmadı: %r", r)
            continue
        if a >= 0 and b >= 0 and (a or b):
            out.append((a, b))
    return out or [(1, 0), (0, 1)]


def yellow_count(p: PastMatch, count: str = "total") -> Optional[int]:
    """count="total" — oyundakı bütün sarı vərəqələr (hər iki komanda); "own" — yalnız komandanın özü."""
    return p.yellow_for if count == "own" else p.yellow_total


def disc_count(p: PastMatch, kind: str, count: str = "total") -> Optional[int]:
    """kind: "red" | "pen"; count="total" — oyundakı hər iki komanda, "own" — yalnız komandanın özü."""
    if count == "own":
        return getattr(p, f"{kind}_for")
    return getattr(p, f"{kind}_total")


def red_form_ok(past: list[PastMatch], no_red_n: int, next_n: int, next_min: int, count: str = "total") -> bool:
    """
    past — ən yenisi birinci. Son no_red_n oyunda qırmızı vərəqə yoxdur VƏ ondan əvvəlki next_n oyunun
    ən azı next_min-ində qırmızı var. Məlumat bilinmirsə ödənmir.
    """
    need = no_red_n + (next_n if next_min > 0 else 0)
    if len(past) < need:
        return False
    recent = [disc_count(p, "red", count) for p in past[:no_red_n]]
    if any(v is None or v > 0 for v in recent):
        return False
    if next_min <= 0:
        return True
    nxt = [disc_count(p, "red", count) for p in past[no_red_n:no_red_n + next_n]]
    if any(v is None for v in nxt):
        return False
    return sum(1 for v in nxt if v > 0) >= next_min


def yellow_form_ok(past: list[PastMatch], under_n: int, under_max: int, over_positions: list[int], over_min: int,
                   count: str = "total") -> bool:
    """
    past — ən yenisi birinci. Son under_n oyunda sarı vərəqə ≤ under_max VƏ over_positions-dakı oyunlardan
    (1 = ən son) ən azı birində sarı vərəqə ≥ over_min. Sarı vərəqə sayı `count`-a görə oyunun cəmi və ya
    komandanın özü. Statistika bilinmirsə ödənmir.
    """
    need = max([under_n] + list(over_positions) + [1])
    if len(past) < need:
        return False
    vals = [yellow_count(p, count) for p in past]
    if any(v is None or v > under_max for v in vals[:under_n]):
        return False
    if not over_positions:
        return True
    return any(vals[pos - 1] is not None and vals[pos - 1] >= over_min
               for pos in over_positions if 1 <= pos <= len(past))


def o35_need(s) -> tuple[int, int]:
    """'Over 3.5' ekranında ev sahibi / qonaq üçün lazım olan son oyun sayı."""
    n_home = max(s.o35_home_scoreless, s.o35_home_under25, s.o35_home_under35,
                 s.o35_home_over25_of if s.o35_home_over25_min > 0 else 0,
                 s.o35_home_over35_of if s.o35_home_over35_min > 0 else 0, 1)
    n_away = max(s.o35_away_lost, 1 if s.o35_away_max_goals >= 0 else 0, s.o35_away_under25, s.o35_away_under35,
                 s.o35_away_over35_of if s.o35_away_over35_min > 0 else 0, 1)
    return n_home, n_away


def streak_goals_at_most(past: list[PastMatch], n: int, max_goals: int) -> bool:
    """Son n oyunun hər birində cəmi qol ≤ max_goals? (n = 0 -> şərt yoxdur; hesab bilinmirsə ödənmir)"""
    if n <= 0:
        return True
    if len(past) < n:
        return False
    return all(p.total_goals is not None and p.total_goals <= max_goals for p in past[:n])


def count_goals_at_least(past: list[PastMatch], of: int, min_goals: int) -> int:
    """Son `of` oyunda cəmi qolu ≥ min_goals olan oyunların sayı."""
    if of <= 0:
        return 0
    return sum(1 for p in past[:of] if p.total_goals is not None and p.total_goals >= min_goals)


def under25_pattern(past: list[PastMatch], under_min: int, under_max: int, over_before: int) -> tuple[int, bool]:
    """
    past — ən yenisi birinci. Son ardıcıl 2.5 alt (cəmi ≤ 2 qol) oyunların sayı N hesablanır.
    Şərt: under_min ≤ N ≤ under_max və seriyadan dərhal əvvəlki over_before oyunun hamısı 2.5 üst (cəmi ≥ 3).
    Qaytarır: (N, ödənir?)
    """
    n = 0
    for p in past:
        if p.total_goals is not None and p.total_goals <= 2:
            n += 1
        else:
            break
    if n < under_min or n > under_max:
        return n, False
    if n == len(past):                      # seriya məlumatın sonuna qədər gedir — bitdiyi bilinmir
        return n, False
    before = past[n:n + over_before]
    if len(before) < over_before:
        return n, False
    return n, all(p.total_goals is not None and p.total_goals >= 3 for p in before)


def _under15_streak(past: list[PastMatch], n: int) -> bool:
    """Son n oyunun hər birində tam oyun 1.5 alt (cəmi ≤ 1 qol)? n = 0 -> şərt yoxdur."""
    if n <= 0:
        return True
    if len(past) < n:
        return False
    return all(p.total_goals is not None and p.total_goals <= 1 for p in past[:n])


def streak_metric_label(cfg) -> str:
    """under -> "2.5 alt", over -> "2.5 üst", btts -> "qol/qol", no_btts -> "qol/qol yox"."""
    if cfg.metric == "btts":
        return "qol/qol"
    if cfg.metric == "no_btts":
        return "qol/qol yox"
    if cfg.metric == "over":
        return f"{cfg.max_goals}.5 üst"
    return f"{cfg.max_goals}.5 alt"


def streak_flags(past: list[PastMatch], metric: str, max_goals: int) -> list[Optional[bool]]:
    """Hər oyun üçün meyar ödənir? (None = hesab bilinmir). past — ən yenisi birinci."""
    out: list[Optional[bool]] = []
    for p in past:
        if metric in ("btts", "no_btts"):
            v = btts_no(p)
            out.append(None if v is None else (not v if metric == "btts" else v))
        else:
            t = p.total_goals
            out.append(None if t is None else (t <= max_goals if metric == "under" else t > max_goals))
    return out


def streaks(flags: list[Optional[bool]]) -> tuple[int, int]:
    """(hazırkı ardıcıl seriya, ondan əvvəlki ən uzun seriya). None seriyanı kəsir."""
    current = 0
    for f in flags:
        if not f:
            break
        current += 1
    prev_max = run = 0
    for f in flags[current:]:
        run = run + 1 if f else 0
        prev_max = max(prev_max, run)
    return current, prev_max


def goal_streaks(past: list[PastMatch], max_goals: int) -> tuple[int, int]:
    """'≤ max_goals qol' seriyası — streaks(streak_flags(..., "under", ...)) qısayolu."""
    return streaks(streak_flags(past, "under", max_goals))


def streak_summary(upcoming: list, key: str, cfg, sort_key) -> dict:
    """AnalysisResult üçün <key>_matches / _teams / _short / _errors sahələri."""
    checks = [(m, getattr(m, key)) for m in upcoming if getattr(m, key)]
    return {
        f"{key}_matches": sorted((m for m, c in checks if c.flagged), key=sort_key),
        f"{key}_teams": sum((1 if c.home.ok else 0) + (1 if c.away.ok else 0) for _, c in checks),
        f"{key}_short": sum((1 if len(c.home.matches) < cfg.min_needed else 0)
                            + (1 if len(c.away.matches) < cfg.min_needed else 0) for _, c in checks if not c.error),
        f"{key}_errors": sum(1 for _, c in checks if c.error),
    }


def table_split_ok(standings: dict, top_side: str, top_n: int) -> bool:
    """TOP_SIDE ("away" | "home") tərəfin yeri ≤ top_n, digər tərəfin yeri > top_n. Yer bilinmirsə ödənmir."""
    home_rank, away_rank = standings["home"][1], standings["away"][1]
    if home_rank is None or away_rank is None:
        return False
    top, low = (away_rank, home_rank) if top_side == "away" else (home_rank, away_rank)
    return top <= top_n < low


def ht_btts(p: PastMatch) -> Optional[bool]:
    """1-ci hissədə hər iki komanda qol vurub? Hesab bilinmirsə None."""
    if p.home_ht is None or p.away_ht is None:
        return None
    return p.home_ht > 0 and p.away_ht > 0


def ht_btts_pattern(past: list[PastMatch], no_n: int, of: int, min_count: int) -> tuple[bool, int]:
    """
    (ödənir?, son `of` oyunda 1-ci hissə qol/qol sayı). Son no_n oyunda 1-ci hissə qol/qol olmayıb VƏ son `of`
    oyunun ən azı min_count-unda olub. Hesab bilinməyən oyun şərti pozur (no_n hissəsində) / sayılmır (of hissəsində).
    """
    need = max(no_n, of if min_count > 0 else 0)
    count = sum(1 for p in past[:of] if ht_btts(p) is True)
    if len(past) < need:
        return False, count
    if no_n and not all(ht_btts(p) is False for p in past[:no_n]):
        return False, count
    if min_count > 0 and count < min_count:
        return False, count
    return True, count


def _ht_under_streak(past: list[PastMatch], n: int) -> bool:
    """Son n oyunun hər birində 1-ci hissə 0.5 alt (0:0) olub? n = 0 -> şərt yoxdur."""
    if n <= 0:
        return True
    if len(past) < n:
        return False
    return all(p.ht_total == 0 for p in past[:n])


def streak_stats(matches: list[PastMatch]) -> tuple[int, int, int, int]:
    """
    matches — ən yenisi birinci.
    Qaytarır: (hazırkı seriya, ən uzun seriya, əvvəlki eyni-uzunluqlu seriyaların sayı, qiymətləndirilən oyun sayı)
    """
    seq = [v for v in (btts_no(p) for p in matches) if v is not None]
    runs: list[int] = []
    run = 0
    for v in seq:
        if v:
            run += 1
        else:
            if run:
                runs.append(run)
            run = 0
    if run:
        runs.append(run)
    current = runs[0] if seq and seq[0] else 0
    longest = max(runs) if runs else 0
    previous = runs[1:] if current else runs
    previous_at_max = sum(1 for r in previous if r == longest) if longest else 0
    return current, longest, previous_at_max, len(seq)


# ---- köməkçilər ---------------------------------------------------------------

def _tournament_parts(ev: dict) -> tuple[str, str, dict]:
    t = ev.get("tournament") or {}
    ut = t.get("uniqueTournament") or {}
    country = (t.get("category") or {}).get("name") or ""
    name = ut.get("name") or t.get("name") or "?"
    return country, name, ut


def _is_friendly(ev: dict) -> bool:
    country, name, _ = _tournament_parts(ev)
    hay = f"{country} {name} {(ev.get('tournament') or {}).get('name', '')}".lower()
    return "friendl" in hay


def _period1(score: Optional[dict]) -> Optional[int]:
    g = (score or {}).get("period1")
    try:
        return None if g is None else int(g)
    except (TypeError, ValueError):
        return None


def _goals(score: Optional[dict]) -> Optional[int]:
    score = score or {}
    g = score.get("current")
    if g is None:
        g = score.get("display")
    try:
        return None if g is None else int(g)
    except (TypeError, ValueError):
        return None


# ---- analizator ---------------------------------------------------------------

class Analyzer:
    def __init__(self, client, settings: Settings, now_fn: Callable[[], float] = time.time) -> None:
        self.client = client
        self.settings = settings
        self.tz = ZoneInfo(settings.timezone)
        self.now_fn = now_fn

    # -- əsas giriş -------------------------------------------------------------

    def run(
        self,
        dates: Optional[list[date]] = None,
        progress: Optional[ProgressFn] = None,
    ) -> AnalysisResult:
        t0 = time.monotonic()
        req0 = getattr(self.client, "request_count", 0)
        now_ts = self.now_fn()
        today = datetime.fromtimestamp(now_ts, self.tz).date()
        dates = sorted(set(dates)) if dates else target_dates_for(self.settings.target_days, today)

        if progress:
            progress(0, 0, "Oyun cədvəli yüklənir")
        events = self._load_events(dates)
        upcoming, teams = self._select_upcoming(events, dates, now_ts)
        log.info("%d oyun seçildi, %d komanda yoxlanılacaq", len(upcoming), len(teams))

        s = self.settings
        sort_key = lambda m: (m.start, m.country, m.tournament)  # noqa: E731

        checks: dict[int, TeamCheck] = {}
        if s.screen_xg:
            checks = self._check_teams(teams, progress)
            for m in upcoming:
                for team_id in (m.home_id, m.away_id):
                    c = checks.get(team_id)
                    if c and c.flagged:
                        m.flags.append(c)

        streaks: dict[int, StreakCheck] = {}
        if s.screen_streak:
            streaks = self._check_streaks(teams, progress)
            for m in upcoming:
                for team_id in (m.home_id, m.away_id):
                    c = streaks.get(team_id)
                    if c and c.flagged:
                        m.streak_flags.append(c)

        if s.screen_btts:
            self._check_btts(upcoming, progress)
        if s.screen_ht:
            self._check_ht(upcoming, progress)
        if s.screen_o25:
            self._check_o25(upcoming, progress)
        if s.screen_o35:
            self._check_o35(upcoming, progress)
        if s.screen_yc:
            self._check_yc(upcoming, progress)
        if s.screen_pr:
            self._check_pr(upcoming, progress)
        if s.screen_hb:
            self._check_hb(upcoming, progress)
        if s.screen_var:
            self._check_var(upcoming, progress)
        if s.screen_gg:
            self._check_gg(upcoming, progress)
        if s.screen_tb:
            self._check_tb(upcoming, progress)
        if s.screen_us:
            self._check_streak_screen(upcoming, progress, s.streak_cfg("us"))
        if s.screen_bs:
            self._check_streak_screen(upcoming, progress, s.streak_cfg("bs"))

        return AnalysisResult(
            dates=dates,
            matches=sorted((m for m in upcoming if m.flags), key=sort_key),
            events_checked=len(upcoming),
            teams_checked=len(teams),
            scoreless_teams=sum(1 for c in checks.values() if c.scoreless),
            no_xg_teams=sum(1 for c in checks.values() if c.scoreless and c.last_xg is None),
            errors=sum(1 for c in checks.values() if c.error),
            xg_threshold=s.xg_threshold,
            scoreless_matches=s.scoreless_matches,
            requests_made=getattr(self.client, "request_count", 0) - req0,
            duration_sec=time.monotonic() - t0,
            streak_matches=sorted((m for m in upcoming if m.streak_flags), key=sort_key),
            streak_teams_evaluated=sum(1 for c in streaks.values() if c.evaluated >= s.streak_min_matches),
            streak_errors=sum(1 for c in streaks.values() if c.error),
            streak_min=s.streak_min,
            streak_lookback=s.streak_lookback,
            screen_xg=s.screen_xg,
            screen_streak=s.screen_streak,
            btts_matches=sorted((m for m in upcoming if m.btts and m.btts.flagged), key=sort_key),
            btts_candidates=sum(1 for m in upcoming if m.btts and m.btts.home_ok and m.btts.away_ok),
            btts_odds_missing=sum(1 for m in upcoming if m.btts and m.btts.odds_missing),
            btts_xg_missing=sum(1 for m in upcoming if m.btts and m.btts.xg_missing),
            btts_errors=sum(1 for m in upcoming if m.btts and m.btts.error),
            screen_btts=s.screen_btts,
            ht_matches=sorted((m for m in upcoming if m.ht and m.ht.flagged), key=sort_key),
            ht_candidates=sum(1 for m in upcoming if m.ht and m.ht.form_ok),
            ht_missing=sum(1 for m in upcoming if m.ht and m.ht.ht_missing),
            ht_errors=sum(1 for m in upcoming if m.ht and m.ht.error),
            screen_ht=s.screen_ht,
            o25_matches=sorted((m for m in upcoming if m.o25 and m.o25.flagged), key=sort_key),
            o25_candidates=sum(1 for m in upcoming if m.o25 and m.o25.home_ok and m.o25.away_ok),
            o25_errors=sum(1 for m in upcoming if m.o25 and m.o25.error),
            screen_o25=s.screen_o25,
            o35_matches=sorted((m for m in upcoming if m.o35 and m.o35.flagged), key=sort_key),
            o35_candidates=sum(1 for m in upcoming if m.o35 and m.o35.home_ok and m.o35.away_ok),
            o35_errors=sum(1 for m in upcoming if m.o35 and m.o35.error),
            screen_o35=s.screen_o35,
            yc_matches=sorted((m for m in upcoming if m.yc and m.yc.flagged), key=sort_key),
            yc_candidates=sum(1 for m in upcoming if m.yc and m.yc.table_ok),
            yc_no_table=sum(1 for m in upcoming if m.yc and m.yc.standings is None and not m.yc.error),
            yc_cards_missing=sum(1 for m in upcoming if m.yc and m.yc.cards_missing),
            yc_errors=sum(1 for m in upcoming if m.yc and m.yc.error),
            screen_yc=s.screen_yc,
            pr_matches=sorted((m for m in upcoming if m.pr and m.pr.flagged), key=sort_key),
            pr_candidates=sum(1 for m in upcoming if m.pr and m.pr.home_ok and m.pr.away_ok),
            pr_events_missing=sum(1 for m in upcoming if m.pr and (m.pr.events_missing or m.pr.h2h_missing)),
            pr_errors=sum(1 for m in upcoming if m.pr and m.pr.error),
            screen_pr=s.screen_pr,
            hb_matches=sorted((m for m in upcoming if m.hb and m.hb.flagged), key=sort_key),
            hb_candidates=sum(1 for m in upcoming if m.hb and m.hb.home_ok and m.hb.away_ok
                              and m.hb.home_ht_ok and m.hb.away_ht_ok),
            hb_ht_missing=sum(1 for m in upcoming if m.hb and m.hb.ht_missing),
            hb_errors=sum(1 for m in upcoming if m.hb and m.hb.error),
            screen_hb=s.screen_hb,
            var_matches=sorted((m for m in upcoming if m.var and m.var.flagged), key=sort_key),
            var_candidates=sum(1 for m in upcoming if m.var and m.var.home_ok and m.var.away_ok),
            var_missing=sum(1 for m in upcoming if m.var and (m.var.var_missing or m.var.h2h_missing)),
            var_errors=sum(1 for m in upcoming if m.var and m.var.error),
            screen_var=s.screen_var,
            gg_matches=sorted((m for m in upcoming if m.gg and m.gg.flagged), key=sort_key),
            gg_candidates=sum(1 for m in upcoming if m.gg and m.gg.home_ok and m.gg.away_ok),
            gg_errors=sum(1 for m in upcoming if m.gg and m.gg.error),
            screen_gg=s.screen_gg,
            tb_matches=sorted((m for m in upcoming if m.tb and m.tb.flagged), key=sort_key),
            tb_candidates=sum(1 for m in upcoming if m.tb and m.tb.home_ok and m.tb.away_ok),
            tb_no_table=sum(1 for m in upcoming if m.tb and m.tb.home_ok and m.tb.away_ok and not m.tb.error
                            and m.tb.standings is None),
            tb_errors=sum(1 for m in upcoming if m.tb and m.tb.error),
            screen_tb=s.screen_tb,
            **streak_summary(upcoming, "us", s.streak_cfg("us"), sort_key),
            screen_us=s.screen_us,
            **streak_summary(upcoming, "bs", s.streak_cfg("bs"), sort_key),
            screen_bs=s.screen_bs,
        )

    # -- Yellow Card ekranı ---------------------------------------------------------------

    def _check_yc(self, upcoming: list[UpcomingMatch], progress: Optional[ProgressFn]) -> None:
        if not upcoming:
            return
        s = self.settings
        n_need = max([s.yc_under_n] + list(s.yc_over_positions) + [1])

        # 1) cədvəllər: hər liqa-mövsüm üçün bir dəfə (keşlənir), paralel təkrar sorğu olmasın deyə ardıcıl
        seen: set[tuple] = set()
        for m in upcoming:
            key = (m.league_id, m.season)
            if key in seen or m.league_id is None:
                continue
            seen.add(key)
            try:
                self.client.standings_points(m.league_id, m.season, m.home_id, m.away_id, event=m.raw)
            except Exception as exc:
                log.warning("Cədvəl alınmadı (liqa %s, mövsüm %s): %s", m.league_id, m.season, exc)

        # 2) cədvəl şərti + son oyunlar (yerli)
        def table_job(m: UpcomingMatch) -> YcCheck:
            check = YcCheck()
            check.standings = self.client.standings_points(m.league_id, m.season, m.home_id, m.away_id, event=m.raw)
            if check.standings:
                check.points_diff = abs(check.standings["home"][0] - check.standings["away"][0])
                check.table_ok = check.points_diff < s.yc_points_diff_max
            if not check.table_ok:
                return check
            home_events = self.client.team_last_events(m.home_id, min_count=n_need)
            away_events = self.client.team_last_events(m.away_id, min_count=n_need)
            if s.ignore_friendlies:
                home_events = [ev for ev in home_events if not _is_friendly(ev)]
                away_events = [ev for ev in away_events if not _is_friendly(ev)]
            check.home_matches = [self._to_past(ev, m.home_id) for ev in home_events[:n_need]]
            check.away_matches = [self._to_past(ev, m.away_id) for ev in away_events[:n_need]]
            return check

        for m, result in self._parallel(table_job, upcoming, progress, "Cədvəl şərtləri yoxlanılır"):
            if isinstance(result, Exception):
                log.warning("Yellow Card yoxlanılmadı %s — %s: %s", m.home_name, m.away_name, result)
                m.yc = YcCheck(error=str(result))
            else:
                m.yc = result

        # 3) namizədlərin oyun statistikası toplu (20 oyun = 1 sorğu)
        candidates = [m for m in upcoming if m.yc and m.yc.table_ok]
        prefetch = getattr(self.client, "prefetch_stats", None)
        if prefetch and candidates:
            ids = [p.event_id for m in candidates for p in m.yc.home_matches + m.yc.away_matches]
            try:
                prefetch(list(dict.fromkeys(ids)))
            except Exception as exc:
                log.warning("Toplu statistika çəkilmədi: %s", exc)

        # 4) sarı vərəqə şərtləri
        def cards_job(m: UpcomingMatch) -> YcCheck:
            c = m.yc
            for p in c.home_matches + c.away_matches:
                self._fill_cards(p)
            c.cards_missing = any(p.yellow_for is None for p in c.home_matches[:n_need] + c.away_matches[:n_need])
            c.home_ok = yellow_form_ok(c.home_matches, s.yc_under_n, s.yc_under_max, s.yc_over_positions, s.yc_over_min,
                                       s.yc_count)
            c.away_ok = yellow_form_ok(c.away_matches, s.yc_under_n, s.yc_under_max, s.yc_over_positions, s.yc_over_min,
                                       s.yc_count)
            c.flagged = c.table_ok and c.home_ok and c.away_ok
            return c

        for m, result in self._parallel(cards_job, candidates, progress, "Sarı vərəqələr yoxlanılır"):
            if isinstance(result, Exception):
                log.warning("Sarı vərəqə yoxlanılmadı %s — %s: %s", m.home_name, m.away_name, result)
                m.yc.error = str(result)

    # -- HT BTTS ekranı -----------------------------------------------------------------

    def _check_hb(self, upcoming: list[UpcomingMatch], progress: Optional[ProgressFn]) -> None:
        if not upcoming:
            return
        for m, result in self._parallel(self.check_hb, upcoming, progress, "HT BTTS şərtləri yoxlanılır"):
            if isinstance(result, Exception):
                log.warning("HT BTTS yoxlanılmadı %s — %s: %s", m.home_name, m.away_name, result)
                m.hb = HbCheck(error=str(result))
            else:
                m.hb = result

    def check_hb(self, m: UpcomingMatch) -> HbCheck:
        """
        Ev sahibi: son N oyun qolsuz, son L oyun məğlub. Qonaq: son N oyun qolsuz, son L oyun məğlub.
        Hər ikisi: son A oyunda 1-ci hissə qol/qol yox; son B oyunun ən azı C-sində 1-ci hissə qol/qol.
        H2H: son K oyunun ən azı X-i 3.5 üst və ən azı Y-i 2.5 üst. Sorğu yalnız h2h üçün gedir (namizədlərə).
        """
        s = self.settings
        n_ht = max(s.hb_ht_no_btts_n, s.hb_ht_btts_of if s.hb_ht_btts_min > 0 else 0)
        n_home = max(s.hb_home_scoreless, s.hb_home_lost, n_ht, 1)
        n_away = max(s.hb_away_scoreless, s.hb_away_lost, n_ht, 1)
        home_events = self.client.team_last_events(m.home_id, min_count=n_home)
        away_events = self.client.team_last_events(m.away_id, min_count=n_away)
        if s.ignore_friendlies:
            home_events = [ev for ev in home_events if not _is_friendly(ev)]
            away_events = [ev for ev in away_events if not _is_friendly(ev)]
        home_past = [self._to_past(ev, m.home_id) for ev in home_events[:n_home]]
        away_past = [self._to_past(ev, m.away_id) for ev in away_events[:n_away]]
        check = HbCheck(home_matches=home_past, away_matches=away_past)

        check.home_ok = _form_ok(home_past, s.hb_home_scoreless, 0, s.hb_home_lost)
        check.away_ok = _form_ok(away_past, s.hb_away_scoreless, 0, s.hb_away_lost)
        check.home_ht_ok, check.home_ht_btts = ht_btts_pattern(home_past, s.hb_ht_no_btts_n, s.hb_ht_btts_of, s.hb_ht_btts_min)
        check.away_ht_ok, check.away_ht_btts = ht_btts_pattern(away_past, s.hb_ht_no_btts_n, s.hb_ht_btts_of, s.hb_ht_btts_min)
        check.ht_missing = any(ht_btts(p) is None for p in home_past[:n_ht] + away_past[:n_ht])
        if not (check.home_ok and check.away_ok and check.home_ht_ok and check.away_ht_ok):
            return check

        h2h_events = self.client.h2h_last(m.home_id, m.away_id, s.hb_h2h_last, event_id=m.event_id)
        check.h2h = [self._to_past(ev, m.home_id) for ev in h2h_events[:s.hb_h2h_last]]
        check.h2h_over35 = sum(1 for p in check.h2h if p.total_goals is not None and p.total_goals >= 4)
        check.h2h_over25 = sum(1 for p in check.h2h if p.total_goals is not None and p.total_goals >= 3)
        check.h2h_ok = check.h2h_over35 >= s.hb_h2h_over35_min and check.h2h_over25 >= s.hb_h2h_over25_min
        check.flagged = check.h2h_ok
        return check

    # -- Penalty & Red ekranı -----------------------------------------------------------

    def _check_pr(self, upcoming: list[UpcomingMatch], progress: Optional[ProgressFn]) -> None:
        if not upcoming:
            return
        s = self.settings
        n_need = s.pr_no_red_n + (s.pr_red_next_n if s.pr_red_next_min > 0 else 0)

        # 1) hər iki komandanın son oyunları (yerli, keşlənmiş hovuzdan)
        def form_job(m: UpcomingMatch) -> PrCheck:
            home_events = self.client.team_last_events(m.home_id, min_count=n_need)
            away_events = self.client.team_last_events(m.away_id, min_count=n_need)
            if s.ignore_friendlies:
                home_events = [ev for ev in home_events if not _is_friendly(ev)]
                away_events = [ev for ev in away_events if not _is_friendly(ev)]
            return PrCheck(home_matches=[self._to_past(ev, m.home_id) for ev in home_events[:n_need]],
                           away_matches=[self._to_past(ev, m.away_id) for ev in away_events[:n_need]])

        for m, result in self._parallel(form_job, upcoming, progress, "Son oyunlar toplanır"):
            if isinstance(result, Exception):
                log.warning("Penalty & Red yoxlanılmadı %s — %s: %s", m.home_name, m.away_name, result)
                m.pr = PrCheck(error=str(result))
            else:
                m.pr = result

        # 2) oyun hadisələri toplu (20 oyun = 1 sorğu)
        valid = [m for m in upcoming if m.pr and not m.pr.error]
        self._prefetch_events([p.event_id for m in valid for p in m.pr.home_matches + m.pr.away_matches])

        # 3) qırmızı vərəqə forması
        def form_check_job(m: UpcomingMatch) -> PrCheck:
            c = m.pr
            for p in c.home_matches + c.away_matches:
                self._fill_discipline(p)
            c.events_missing = any(disc_count(p, "red", s.pr_count) is None
                                   for p in c.home_matches[:n_need] + c.away_matches[:n_need])
            c.home_ok = red_form_ok(c.home_matches, s.pr_no_red_n, s.pr_red_next_n, s.pr_red_next_min, s.pr_count)
            c.away_ok = red_form_ok(c.away_matches, s.pr_no_red_n, s.pr_red_next_n, s.pr_red_next_min, s.pr_count)
            return c

        for m, result in self._parallel(form_check_job, valid, progress, "Qırmızı vərəqə forması yoxlanılır"):
            if isinstance(result, Exception):
                log.warning("Qırmızı vərəqə yoxlanılmadı %s — %s: %s", m.home_name, m.away_name, result)
                m.pr.error = str(result)

        # 4) namizədlər üçün qarşılıqlı oyunlar (hər oyun 1 sorğu, keşlənir)
        candidates = [m for m in valid if not m.pr.error and m.pr.home_ok and m.pr.away_ok]

        def h2h_job(m: UpcomingMatch) -> PrCheck:
            c = m.pr
            h2h_events = self.client.h2h_last(m.home_id, m.away_id, s.pr_h2h_last, event_id=m.event_id)
            c.h2h = [self._to_past(ev, m.home_id) for ev in h2h_events[:s.pr_h2h_last]]
            return c

        for m, result in self._parallel(h2h_job, candidates, progress, "Qarşılıqlı oyunlar yoxlanılır"):
            if isinstance(result, Exception):
                log.warning("H2H alınmadı %s — %s: %s", m.home_name, m.away_name, result)
                m.pr.error = str(result)

        candidates = [m for m in candidates if not m.pr.error]
        self._prefetch_events([p.event_id for m in candidates for p in m.pr.h2h])

        # 5) h2h şərtləri (yerli)
        for m in candidates:
            c = m.pr
            try:
                for p in c.h2h:
                    self._fill_discipline(p)
                self._eval_pr_h2h(c)
                c.flagged = c.home_ok and c.away_ok and c.h2h_ok
            except Exception as exc:
                log.warning("H2H şərtləri yoxlanılmadı %s — %s: %s", m.home_name, m.away_name, exc)
                c.error = str(exc)

    def _eval_pr_h2h(self, c: PrCheck) -> None:
        s = self.settings
        reds = [disc_count(p, "red", s.pr_count) for p in c.h2h]
        pens = [disc_count(p, "pen", s.pr_count) for p in c.h2h]
        c.h2h_missing = any(v is None for v in reds + pens)
        if c.h2h:
            c.h2h_last_clean = None if (reds[0] is None or pens[0] is None) else (reds[0] == 0 and pens[0] == 0)
        if s.pr_h2h_red_pen_same:
            c.h2h_red_pen = sum(1 for r, pn in zip(reds, pens) if r and pn)
        else:
            c.h2h_red_pen = min(sum(1 for r in reds if r), sum(1 for pn in pens if pn))
        c.h2h_over35 = sum(1 for p in c.h2h if p.total_goals is not None and p.total_goals >= 4)
        c.h2h_ok = (
            bool(c.h2h)
            and (not s.pr_h2h_last_clean or c.h2h_last_clean is True)
            and c.h2h_red_pen >= s.pr_h2h_red_pen_min
            and c.h2h_over35 >= s.pr_h2h_over35_min
        )

    def _prefetch_events(self, ids: list[int]) -> None:
        prefetch = getattr(self.client, "prefetch_stats", None)
        if prefetch and ids:
            try:
                prefetch(list(dict.fromkeys(ids)), with_events=True)
            except Exception as exc:
                log.warning("Toplu hadisələr çəkilmədi: %s", exc)

    def _fill_discipline(self, p: PastMatch) -> None:
        if p.red_for is not None and p.pen_for is not None and p.var_for is not None:
            return
        disc = self.client.event_discipline(p.event_id) or {}
        red, pen, var = disc.get("red"), disc.get("pen"), disc.get("var")
        if red is not None:
            p.red_for, p.red_against = (red[0], red[1]) if p.is_home else (red[1], red[0])
        if pen is not None:
            p.pen_for, p.pen_against = (pen[0], pen[1]) if p.is_home else (pen[1], pen[0])
        if var is not None:
            p.var_for, p.var_against = (var[0], var[1]) if p.is_home else (var[1], var[0])

    # -- Seriya ekranları (2.5 alt / qol/qol) -------------------------------------------

    def _check_streak_screen(self, upcoming: list[UpcomingMatch], progress: Optional[ProgressFn], cfg) -> None:
        if not upcoming:
            return
        label = streak_metric_label(cfg)
        for m, result in self._parallel(lambda m: self.check_streak_screen(m, cfg), upcoming, progress,
                                        f"{label} seriyaları yoxlanılır"):
            if isinstance(result, Exception):
                log.warning("Seriya yoxlanılmadı %s — %s: %s", m.home_name, m.away_name, result)
                setattr(m, cfg.key, UsCheck(error=str(result)))
            else:
                setattr(m, cfg.key, result)

    def check_us(self, m: UpcomingMatch) -> UsCheck:
        return self.check_streak_screen(m, self.settings.streak_cfg("us"))

    def check_streak_screen(self, m: UpcomingMatch, cfg) -> UsCheck:
        """Hər iki komandanın son WINDOW oyunu (bütün turnirlər) üzrə meyar seriyası. Sorğusuz (hovuzdan)."""
        s = self.settings

        def team(team_id: int) -> UsTeam:
            events = self.client.team_last_events(team_id, min_count=cfg.window)
            if s.ignore_friendlies:
                events = [ev for ev in events if not _is_friendly(ev)]
            past = [self._to_past(ev, team_id) for ev in events[:cfg.window]]
            t = UsTeam(matches=past)
            t.current, t.prev_max = streaks(streak_flags(past, cfg.metric, cfg.max_goals))
            t.ok = (len(past) >= cfg.min_needed and t.current >= cfg.current_min and t.prev_max <= cfg.prev_max)
            return t

        check = UsCheck(home=team(m.home_id), away=team(m.away_id))
        if cfg.side == "home":
            check.flagged = check.home.ok
        elif cfg.side == "away":
            check.flagged = check.away.ok
        elif cfg.side == "both":
            check.flagged = check.home.ok and check.away.ok
        else:
            check.flagged = check.home.ok or check.away.ok
        return check

    # -- Cədvəl ekranı ------------------------------------------------------------------

    def _check_tb(self, upcoming: list[UpcomingMatch], progress: Optional[ProgressFn]) -> None:
        if not upcoming:
            return
        s = self.settings
        n_home = max(s.tb_home_scoreless, s.tb_home_lost, 1)
        n_away = max(s.tb_away_scoreless, s.tb_away_lost, 1)

        # 1) forma (yerli, hovuzdan)
        def form_job(m: UpcomingMatch) -> TbCheck:
            home_events = self.client.team_last_events(m.home_id, min_count=n_home)
            away_events = self.client.team_last_events(m.away_id, min_count=n_away)
            if s.ignore_friendlies:
                home_events = [ev for ev in home_events if not _is_friendly(ev)]
                away_events = [ev for ev in away_events if not _is_friendly(ev)]
            c = TbCheck(home_matches=[self._to_past(ev, m.home_id) for ev in home_events[:n_home]],
                        away_matches=[self._to_past(ev, m.away_id) for ev in away_events[:n_away]])
            c.home_ok = len(c.home_matches) >= n_home and _form_ok(c.home_matches, s.tb_home_scoreless, 0, s.tb_home_lost)
            c.away_ok = len(c.away_matches) >= n_away and _form_ok(c.away_matches, s.tb_away_scoreless, 0, s.tb_away_lost)
            return c

        for m, result in self._parallel(form_job, upcoming, progress, "Forma şərtləri yoxlanılır"):
            if isinstance(result, Exception):
                log.warning("Cədvəl ekranı yoxlanılmadı %s — %s: %s", m.home_name, m.away_name, result)
                m.tb = TbCheck(error=str(result))
            else:
                m.tb = result

        # 2) namizədlərin cədvəli: liqa-mövsüm başına 1 sorğu (keşlənir), ardıcıl
        candidates = [m for m in upcoming if m.tb and not m.tb.error and m.tb.home_ok and m.tb.away_ok]
        seen: set[tuple] = set()
        for m in candidates:
            key = (m.league_id, m.season)
            if key in seen or m.league_id is None:
                continue
            seen.add(key)
            try:
                self.client.standings_points(m.league_id, m.season, m.home_id, m.away_id, event=m.raw)
            except Exception as exc:
                log.warning("Cədvəl alınmadı (liqa %s, mövsüm %s): %s", m.league_id, m.season, exc)

        for m in candidates:
            c = m.tb
            try:
                c.standings = self.client.standings_points(m.league_id, m.season, m.home_id, m.away_id, event=m.raw)
                c.table_ok = bool(c.standings) and table_split_ok(c.standings, s.tb_top_side, s.tb_top_n)
            except Exception as exc:
                log.warning("Cədvəl yoxlanılmadı %s — %s: %s", m.home_name, m.away_name, exc)
                c.error = str(exc)

        # 3) cədvəl şərtini keçənlərin qarşılıqlı oyunları (hər biri 1 sorğu)
        survivors = [m for m in candidates if not m.tb.error and m.tb.table_ok]

        def h2h_job(m: UpcomingMatch) -> TbCheck:
            c = m.tb
            h2h_events = self.client.h2h_last(m.home_id, m.away_id, s.tb_h2h_last, event_id=m.event_id)
            c.h2h = [self._to_past(ev, m.home_id) for ev in h2h_events[:s.tb_h2h_last]]
            c.h2h_btts = sum(1 for p in c.h2h if btts_no(p) is False)
            c.h2h_ok = c.h2h_btts >= s.tb_h2h_btts_min
            c.flagged = c.home_ok and c.away_ok and c.table_ok and c.h2h_ok
            return c

        for m, result in self._parallel(h2h_job, survivors, progress, "Qarşılıqlı oyunlar yoxlanılır"):
            if isinstance(result, Exception):
                log.warning("H2H alınmadı %s — %s: %s", m.home_name, m.away_name, result)
                m.tb.error = str(result)

    # -- H2H BTTS ekranı ----------------------------------------------------------------

    def _check_gg(self, upcoming: list[UpcomingMatch], progress: Optional[ProgressFn]) -> None:
        if not upcoming:
            return
        for m, result in self._parallel(self.check_gg, upcoming, progress, "H2H BTTS şərtləri yoxlanılır"):
            if isinstance(result, Exception):
                log.warning("H2H BTTS yoxlanılmadı %s — %s: %s", m.home_name, m.away_name, result)
                m.gg = GgCheck(error=str(result))
            else:
                m.gg = result

    def check_gg(self, m: UpcomingMatch) -> GgCheck:
        """
        Ev sahibi son N, qonaq son N oyunda qol vurmayıb. Aralarındakı son K oyun: sonuncu qol/qol olmayıb,
        ondan əvvəlkilərin ən azı M-i qol/qol olub. Sorğu yalnız h2h üçün gedir (namizədlərə).
        """
        s = self.settings
        n_home, n_away = max(s.gg_home_scoreless, 1), max(s.gg_away_scoreless, 1)
        home_events = self.client.team_last_events(m.home_id, min_count=n_home)
        away_events = self.client.team_last_events(m.away_id, min_count=n_away)
        if s.ignore_friendlies:
            home_events = [ev for ev in home_events if not _is_friendly(ev)]
            away_events = [ev for ev in away_events if not _is_friendly(ev)]
        home_past = [self._to_past(ev, m.home_id) for ev in home_events[:n_home]]
        away_past = [self._to_past(ev, m.away_id) for ev in away_events[:n_away]]
        check = GgCheck(home_matches=home_past, away_matches=away_past)
        check.home_ok = len(home_past) >= n_home and _form_ok(home_past, s.gg_home_scoreless, 0, 0)
        check.away_ok = len(away_past) >= n_away and _form_ok(away_past, s.gg_away_scoreless, 0, 0)
        if not (check.home_ok and check.away_ok):
            return check

        h2h_events = self.client.h2h_last(m.home_id, m.away_id, s.gg_h2h_last, event_id=m.event_id)
        check.h2h = [self._to_past(ev, m.home_id) for ev in h2h_events[:s.gg_h2h_last]]
        if check.h2h:
            check.h2h_last_no_btts = btts_no(check.h2h[0])
            check.h2h_btts = sum(1 for p in check.h2h[1:] if btts_no(p) is False)
        check.h2h_ok = (
            bool(check.h2h)
            and (not s.gg_h2h_last_no_btts or check.h2h_last_no_btts is True)
            and check.h2h_btts >= s.gg_h2h_btts_min
        )
        check.flagged = check.h2h_ok
        return check

    # -- VAR ekranı ---------------------------------------------------------------------

    def _check_var(self, upcoming: list[UpcomingMatch], progress: Optional[ProgressFn]) -> None:
        if not upcoming:
            return
        s = self.settings
        n_home = max(s.var_home_lost, s.var_no_var_n, 1)
        n_away = max(s.var_away_lost, s.var_no_var_n, 1)

        # 1) məğlub şərti (yerli, hovuzdan)
        def form_job(m: UpcomingMatch) -> VarCheck:
            home_events = self.client.team_last_events(m.home_id, min_count=n_home)
            away_events = self.client.team_last_events(m.away_id, min_count=n_away)
            if s.ignore_friendlies:
                home_events = [ev for ev in home_events if not _is_friendly(ev)]
                away_events = [ev for ev in away_events if not _is_friendly(ev)]
            c = VarCheck(home_matches=[self._to_past(ev, m.home_id) for ev in home_events[:n_home]],
                         away_matches=[self._to_past(ev, m.away_id) for ev in away_events[:n_away]])
            c.home_ok = len(c.home_matches) >= n_home and _form_ok(c.home_matches, 0, 0, s.var_home_lost)
            c.away_ok = len(c.away_matches) >= n_away and _form_ok(c.away_matches, 0, 0, s.var_away_lost)
            return c

        for m, result in self._parallel(form_job, upcoming, progress, "Məğlubiyyət forması yoxlanılır"):
            if isinstance(result, Exception):
                log.warning("VAR ekranı yoxlanılmadı %s — %s: %s", m.home_name, m.away_name, result)
                m.var = VarCheck(error=str(result))
            else:
                m.var = result

        # 2) namizədlərin son oyunlarının hadisələri (20 oyun = 1 sorğu)
        candidates = [m for m in upcoming if m.var and not m.var.error and m.var.home_ok and m.var.away_ok]
        self._prefetch_events([p.event_id for m in candidates
                               for p in m.var.home_matches[:s.var_no_var_n] + m.var.away_matches[:s.var_no_var_n]])

        def var_job(m: UpcomingMatch) -> VarCheck:
            c = m.var
            recent_home, recent_away = c.home_matches[:s.var_no_var_n], c.away_matches[:s.var_no_var_n]
            for p in recent_home + recent_away:
                self._fill_discipline(p)
            c.var_missing = any(p.var_total is None for p in recent_home + recent_away)
            c.home_var_ok = bool(recent_home) and all(p.var_total == 0 for p in recent_home)
            c.away_var_ok = bool(recent_away) and all(p.var_total == 0 for p in recent_away)
            if s.var_no_var_n <= 0:
                c.home_var_ok = c.away_var_ok = True
            return c

        for m, result in self._parallel(var_job, candidates, progress, "VAR baxışları yoxlanılır"):
            if isinstance(result, Exception):
                log.warning("VAR yoxlanılmadı %s — %s: %s", m.home_name, m.away_name, result)
                m.var.error = str(result)

        # 3) qarşılıqlı oyunlar (namizəd başına 1 sorğu) + hadisələri
        candidates = [m for m in candidates if not m.var.error and m.var.home_var_ok and m.var.away_var_ok]

        def h2h_job(m: UpcomingMatch) -> VarCheck:
            c = m.var
            h2h_events = self.client.h2h_last(m.home_id, m.away_id, s.var_h2h_last, event_id=m.event_id)
            c.h2h = [self._to_past(ev, m.home_id) for ev in h2h_events[:s.var_h2h_last]]
            return c

        for m, result in self._parallel(h2h_job, candidates, progress, "Qarşılıqlı oyunlar yoxlanılır"):
            if isinstance(result, Exception):
                log.warning("H2H alınmadı %s — %s: %s", m.home_name, m.away_name, result)
                m.var.error = str(result)

        candidates = [m for m in candidates if not m.var.error]
        self._prefetch_events([p.event_id for m in candidates for p in m.var.h2h])
        for m in candidates:
            c = m.var
            try:
                for p in c.h2h:
                    self._fill_discipline(p)
                c.h2h_missing = any(p.var_total is None for p in c.h2h)
                c.h2h_var = sum(1 for p in c.h2h if p.var_total)
                c.h2h_ok = bool(c.h2h) and c.h2h_var >= s.var_h2h_min
                c.flagged = c.home_ok and c.away_ok and c.home_var_ok and c.away_var_ok and c.h2h_ok
            except Exception as exc:
                log.warning("H2H VAR yoxlanılmadı %s — %s: %s", m.home_name, m.away_name, exc)
                c.error = str(exc)

    def _fill_cards(self, p: PastMatch) -> None:
        if p.yellow_for is not None:
            return
        cards = self.client.event_cards(p.event_id)
        if cards is not None:
            p.yellow_for, p.yellow_against = (cards[0], cards[1]) if p.is_home else (cards[1], cards[0])

    # -- Over 3.5 ekranı ----------------------------------------------------------------

    def _check_o35(self, upcoming: list[UpcomingMatch], progress: Optional[ProgressFn]) -> None:
        if not upcoming:
            return
        for m, result in self._parallel(self.check_o35, upcoming, progress, "Over 3.5 şərtləri yoxlanılır"):
            if isinstance(result, Exception):
                log.warning("Over 3.5 yoxlanılmadı %s — %s: %s", m.home_name, m.away_name, result)
                m.o35 = O35Check(error=str(result))
            else:
                m.o35 = result

    def check_o35(self, m: UpcomingMatch) -> O35Check:
        """
        Ev sahibi: son N oyun qolsuz; son N oyun 2.5 alt; son K oyun 3.5 alt; son K oyunun ən azı M-i 2.5 üst;
                   son K oyunun ən azı M-i 3.5 üst.
        Qonaq:     son N oyun məğlub; son oyunda ≤ X qol; son N oyun 2.5 alt; son K oyun 3.5 alt;
                   son K oyunun ən azı M-i 3.5 üst.
        H2H:       son K oyunun ən azı L-i 3.5 üst.  (0 = şərt yoxdur)
        """
        s = self.settings
        n_home, n_away = o35_need(s)
        home_events = self.client.team_last_events(m.home_id, min_count=n_home)
        away_events = self.client.team_last_events(m.away_id, min_count=n_away)
        if s.ignore_friendlies:
            home_events = [ev for ev in home_events if not _is_friendly(ev)]
            away_events = [ev for ev in away_events if not _is_friendly(ev)]
        home_past = [self._to_past(ev, m.home_id) for ev in home_events[:n_home]]
        away_past = [self._to_past(ev, m.away_id) for ev in away_events[:n_away]]
        check = O35Check(home_matches=home_past, away_matches=away_past)

        check.home_over25_count = count_goals_at_least(home_past, s.o35_home_over25_of, 3)
        check.home_over35_count = count_goals_at_least(home_past, s.o35_home_over35_of, 4)
        check.home_ok = (
            len(home_past) >= n_home
            and _form_ok(home_past, s.o35_home_scoreless, 0, 0)
            and streak_goals_at_most(home_past, s.o35_home_under25, 2)
            and streak_goals_at_most(home_past, s.o35_home_under35, 3)
            and (s.o35_home_over25_of <= 0 or check.home_over25_count >= s.o35_home_over25_min)
            and (s.o35_home_over35_of <= 0 or check.home_over35_count >= s.o35_home_over35_min)
        )
        check.away_over35_count = count_goals_at_least(away_past, s.o35_away_over35_of, 4)
        check.away_ok = (
            len(away_past) >= n_away
            and _form_ok(away_past, 0, 0, s.o35_away_lost)
            and (s.o35_away_max_goals < 0 or (away_past and away_past[0].goals_for is not None
                                               and away_past[0].goals_for <= s.o35_away_max_goals))
            and streak_goals_at_most(away_past, s.o35_away_under25, 2)
            and streak_goals_at_most(away_past, s.o35_away_under35, 3)
            and (s.o35_away_over35_of <= 0 or check.away_over35_count >= s.o35_away_over35_min)
        )
        if not (check.home_ok and check.away_ok):
            return check

        h2h_events = self.client.h2h_last(m.home_id, m.away_id, s.o35_h2h_last, event_id=m.event_id)
        check.h2h = [self._to_past(ev, m.home_id) for ev in h2h_events[:s.o35_h2h_last]]
        check.h2h_over35 = sum(1 for p in check.h2h if p.total_goals is not None and p.total_goals >= 4)
        check.h2h_ok = check.h2h_over35 >= s.o35_h2h_over35_min
        check.flagged = check.h2h_ok
        return check

    # -- Over 2.5 ekranı ----------------------------------------------------------------

    def _check_o25(self, upcoming: list[UpcomingMatch], progress: Optional[ProgressFn]) -> None:
        if not upcoming:
            return
        for m, result in self._parallel(self.check_o25, upcoming, progress, "Over 2.5 şərtləri yoxlanılır"):
            if isinstance(result, Exception):
                log.warning("Over 2.5 yoxlanılmadı %s — %s: %s", m.home_name, m.away_name, result)
                m.o25 = O25Check(error=str(result))
            else:
                m.o25 = result

    def check_o25(self, m: UpcomingMatch) -> O25Check:
        """
        Ev sahibi: son N oyun 2.5 alt (N tam olaraq MIN..MAX arasında) və seriyadan əvvəlki K oyun 2.5 üst.
        Qonaq:     son N oyunda qol vurmayıb və son M oyunda məğlub.
        H2H:       son K oyunun ən azı A-sı 2.5 üst və ən azı B-si 3.5 üst.
        """
        s = self.settings
        n_home = s.o25_home_under_max + s.o25_home_over_before + 1   # +1: seriyanın MAX-dan uzun olmadığını görmək üçün
        n_away = max(s.o25_away_scoreless, s.o25_away_lost, 1)
        home_events = self.client.team_last_events(m.home_id, min_count=n_home)
        away_events = self.client.team_last_events(m.away_id, min_count=n_away)
        if s.ignore_friendlies:
            home_events = [ev for ev in home_events if not _is_friendly(ev)]
            away_events = [ev for ev in away_events if not _is_friendly(ev)]
        home_past = [self._to_past(ev, m.home_id) for ev in home_events[:n_home]]
        away_past = [self._to_past(ev, m.away_id) for ev in away_events[:n_away]]
        check = O25Check(home_matches=home_past, away_matches=away_past)

        check.under_streak, check.home_ok = under25_pattern(
            home_past, s.o25_home_under_min, s.o25_home_under_max, s.o25_home_over_before)
        check.away_ok = _form_ok(away_past, s.o25_away_scoreless, 0, s.o25_away_lost)
        if not (check.home_ok and check.away_ok):
            return check

        h2h_events = self.client.h2h_last(m.home_id, m.away_id, s.o25_h2h_last, event_id=m.event_id)
        check.h2h = [self._to_past(ev, m.home_id) for ev in h2h_events[:s.o25_h2h_last]]
        check.h2h_over25 = sum(1 for p in check.h2h if p.total_goals is not None and p.total_goals >= 3)
        check.h2h_over35 = sum(1 for p in check.h2h if p.total_goals is not None and p.total_goals >= 4)
        check.h2h_ok = check.h2h_over25 >= s.o25_h2h_over25_min and check.h2h_over35 >= s.o25_h2h_over35_min
        check.flagged = check.h2h_ok
        return check

    # -- HT 0.5+ ekranı ---------------------------------------------------------------

    def _check_ht(self, upcoming: list[UpcomingMatch], progress: Optional[ProgressFn]) -> None:
        if not upcoming:
            return
        for m, result in self._parallel(self.check_ht, upcoming, progress, "HT şərtləri yoxlanılır"):
            if isinstance(result, Exception):
                log.warning("HT yoxlanılmadı %s — %s: %s", m.home_name, m.away_name, result)
                m.ht = HtCheck(error=str(result))
            else:
                m.ht = result

    def check_ht(self, m: UpcomingMatch) -> HtCheck:
        """
        Forma: HT_FORM_RULES qaydalarından biri ödənir ("N-M": ev sahibi son N, qonaq son M oyunda 1-ci hissə 0.5 alt).
        H2H:   aralarındakı son K oyunun ən azı L-i 1.5 üst; son qarşılıqlı oyunun 1-ci hissəsi 0.5 üst.
        """
        s = self.settings
        rules = parse_ht_rules(s.ht_form_rules)
        n_home = max([r[0] for r in rules] + [s.ht_home_under15, 1])
        n_away = max([r[1] for r in rules] + [s.ht_away_under15, 1])
        home_events = self.client.team_last_events(m.home_id, min_count=n_home)
        away_events = self.client.team_last_events(m.away_id, min_count=n_away)
        if s.ignore_friendlies:
            home_events = [ev for ev in home_events if not _is_friendly(ev)]
            away_events = [ev for ev in away_events if not _is_friendly(ev)]
        home_past = [self._to_past(ev, m.home_id) for ev in home_events[:n_home]]
        away_past = [self._to_past(ev, m.away_id) for ev in away_events[:n_away]]
        check = HtCheck(home_matches=home_past, away_matches=away_past)
        check.ht_missing = any(p.ht_total is None for p in home_past + away_past)

        for n, k in rules:
            if _ht_under_streak(home_past, n) and _ht_under_streak(away_past, k):
                check.rule = (n, k)
                break
        check.under15_ok = (_under15_streak(home_past, s.ht_home_under15)
                            and _under15_streak(away_past, s.ht_away_under15))
        check.form_ok = check.rule is not None and check.under15_ok
        if not check.form_ok:
            return check

        h2h_events = self.client.h2h_last(m.home_id, m.away_id, s.ht_h2h_last, event_id=m.event_id)
        check.h2h = [self._to_past(ev, m.home_id) for ev in h2h_events[:s.ht_h2h_last]]
        check.h2h_over15 = sum(1 for p in check.h2h if p.total_goals is not None and p.total_goals >= 2)
        check.h2h_ok = check.h2h_over15 >= s.ht_h2h_over15_min
        if s.ht_h2h_last_ht_over:
            last_ht = check.h2h[0].ht_total if check.h2h else None
            check.last_h2h_ht_over = None if last_ht is None else last_ht >= 1
            if last_ht is None:
                check.ht_missing = True
            check.flagged = check.h2h_ok and check.last_h2h_ht_over is True
        else:
            check.flagged = check.h2h_ok
        return check

    # -- BTTS nəticələri ekranı ---------------------------------------------------------

    def _check_btts(self, upcoming: list[UpcomingMatch], progress: Optional[ProgressFn]) -> None:
        if not upcoming:
            return
        for m, result in self._parallel(self.check_btts, upcoming, progress, "BTTS şərtləri yoxlanılır"):
            if isinstance(result, Exception):
                log.warning("BTTS yoxlanılmadı %s — %s: %s", m.home_name, m.away_name, result)
                m.btts = BttsCheck(error=str(result))
            else:
                m.btts = result

    def check_btts(self, m: UpcomingMatch) -> BttsCheck:
        """
        Ev sahibi / qonaq: son N oyunda qol vurmayıb, son N oyunda qol-qol olmayıb, son M oyunda məğlub,
        qələbə əmsalı < X (0 = şərt yoxdur). H2H: aralarındakı son K oyunun ən azı L-i qol-qol.
        Sorğular yalnız forma şərtini keçən oyunlar üçün gedir: əmsal (1) + qarşılıqlı oyunlar (1).
        """
        s = self.settings
        n_home = max(s.btts_home_scoreless, s.btts_home_no_btts, s.btts_home_lost, s.btts_home_lost_of, 1)
        n_away = max(s.btts_away_scoreless, s.btts_away_no_btts, s.btts_away_lost, s.btts_away_lost_of, 1)
        home_events = self.client.team_last_events(m.home_id, min_count=n_home)
        away_events = self.client.team_last_events(m.away_id, min_count=n_away)
        if s.ignore_friendlies:
            home_events = [ev for ev in home_events if not _is_friendly(ev)]
            away_events = [ev for ev in away_events if not _is_friendly(ev)]
        home_past = [self._to_past(ev, m.home_id) for ev in home_events[:n_home]]
        away_past = [self._to_past(ev, m.away_id) for ev in away_events[:n_away]]
        check = BttsCheck(home_matches=home_past, away_matches=away_past)

        check.home_ok = _form_ok(home_past, s.btts_home_scoreless, s.btts_home_no_btts, s.btts_home_lost,
                                 s.btts_home_lost_of, s.btts_home_lost_min)
        check.away_ok = _form_ok(away_past, s.btts_away_scoreless, s.btts_away_no_btts, s.btts_away_lost,
                                 s.btts_away_lost_of, s.btts_away_lost_min)
        if not (check.home_ok and check.away_ok):
            return check

        # Qələbə əmsalları (yalnız şərt qoyulubsa soruşulur)
        if s.btts_home_max_odds > 0 or s.btts_away_max_odds > 0:
            check.odds = self.client.match_odds(m.event_id, s.odds_bookmakers)
            if check.odds is None:
                check.odds_missing = True
                return check
            check.odds_ok = (
                (s.btts_home_max_odds <= 0 or check.odds.home < s.btts_home_max_odds)
                and (s.btts_away_max_odds <= 0 or check.odds.away < s.btts_away_max_odds)
            )
        else:
            check.odds_ok = True
        if not check.odds_ok:
            return check

        # Son oyunun xG-si (yalnız şərt qoyulubsa soruşulur; 1 sorğu / komanda)
        check.xg_ok = True
        for past, min_xg in ((home_past, s.btts_home_min_xg), (away_past, s.btts_away_min_xg)):
            if min_xg <= 0:
                continue
            last = past[0]
            self._fill_xg(last)
            if last.xg_for is None:
                check.xg_missing = True
                check.xg_ok = False
            elif last.xg_for <= min_xg:
                check.xg_ok = False
        if not check.xg_ok:
            return check

        h2h_events = self.client.h2h_last(m.home_id, m.away_id, s.btts_h2h_last, event_id=m.event_id)
        check.h2h = [self._to_past(ev, m.home_id) for ev in h2h_events[:s.btts_h2h_last]]
        check.h2h_btts = sum(1 for p in check.h2h if btts_no(p) is False)
        check.h2h_ok = check.h2h_btts >= s.btts_h2h_min
        check.flagged = check.h2h_ok
        return check

    # -- seriya ekranı --------------------------------------------------------------

    def _check_streaks(self, teams: dict[int, str], progress: Optional[ProgressFn]) -> dict[int, StreakCheck]:
        results: dict[int, StreakCheck] = {}
        if not teams:
            return results

        def job(team_id: int) -> StreakCheck:
            return self.check_streak(team_id, teams[team_id])

        for team_id, result in self._parallel(job, list(teams), progress, "Seriyalar yoxlanılır"):
            if isinstance(result, Exception):
                log.warning("Seriya yoxlanılmadı %s (%s): %s", team_id, teams[team_id], result)
                result = StreakCheck(team_id=team_id, team_name=teams[team_id], matches=[], error=str(result))
            results[team_id] = result
        return results

    def check_streak(self, team_id: int, team_name: str) -> StreakCheck:
        """Son `streak_lookback` oyunda (bütün turnirlər) ardıcıl 'qol-qol yox' seriyası."""
        s = self.settings
        events = self.client.team_last_events(team_id, min_count=s.streak_lookback)
        if s.ignore_friendlies:
            events = [ev for ev in events if not _is_friendly(ev)]
        matches = [self._to_past(ev, team_id) for ev in events[:s.streak_lookback]]
        current, longest, previous_at_max, evaluated = streak_stats(matches)
        check = StreakCheck(
            team_id=team_id, team_name=team_name, matches=matches,
            evaluated=evaluated, current=current, longest=longest, previous_at_max=previous_at_max,
        )
        check.flagged = (
            evaluated >= s.streak_min_matches
            and current >= s.streak_min
            and current == longest
            and (previous_at_max >= 1 or not s.streak_require_previous)
        )
        return check


    # -- addımlar ---------------------------------------------------------------

    def _load_events(self, dates: list[date]) -> list[dict]:
        # SofaScore UTC-yə görə verir: saat qurşağı fərqi üçün qonşu günlər də çəkilir, sonra
        # lokal tarixə görə süzülür. API-Football isə özü yerli tarixə görə süzür (neighbor lazım deyil).
        days: set[date] = set(dates)
        if getattr(self.client, "fetch_neighbor_days", True):
            for d in dates:
                days.update({d - timedelta(days=1), d + timedelta(days=1)})
        events: dict[int, dict] = {}
        for d in sorted(days):
            for ev in self.client.scheduled_events(d.isoformat()):
                if ev.get("id") is not None:
                    events[ev["id"]] = ev
        return list(events.values())

    def _select_upcoming(
        self, events: list[dict], dates: list[date], now_ts: float
    ) -> tuple[list[UpcomingMatch], dict[int, str]]:
        upcoming: list[UpcomingMatch] = []
        teams: dict[int, str] = {}
        for ev in events:
            if (ev.get("status") or {}).get("type") != "notstarted":
                continue
            ts = ev.get("startTimestamp")
            if not ts or ts < now_ts:
                continue
            if datetime.fromtimestamp(ts, self.tz).date() not in dates:
                continue
            if not self._passes_filters(ev):
                continue
            m = self._to_upcoming(ev)
            if m is None:
                continue
            upcoming.append(m)
        upcoming.sort(key=lambda m: m.start)          # ən yaxın oyunlar birinci
        for m in upcoming:
            teams.setdefault(m.home_id, m.home_name)
            teams.setdefault(m.away_id, m.away_name)
        return upcoming, teams

    def _passes_filters(self, ev: dict) -> bool:
        country, name, ut = _tournament_parts(ev)
        home = (ev.get("homeTeam") or {}).get("name") or ""
        away = (ev.get("awayTeam") or {}).get("name") or ""
        hay = " ".join(
            [country, name, (ev.get("tournament") or {}).get("name") or "", home, away]
        ).lower()

        for kw in self.settings.exclude_keywords:
            if kw.lower() in hay:
                return False
        if self.settings.include_keywords:
            league_hay = f"{country} {name}".lower()
            if not any(kw.lower() in league_hay for kw in self.settings.include_keywords):
                return False
        if self.settings.only_leagues_with_stats:
            flag = ut.get("hasEventPlayerStatistics")
            if flag is None:
                flag = ev.get("hasEventPlayerStatistics")
            if flag is False:
                return False
        return True

    def _to_upcoming(self, ev: dict) -> Optional[UpcomingMatch]:
        home = ev.get("homeTeam") or {}
        away = ev.get("awayTeam") or {}
        if home.get("id") is None or away.get("id") is None:
            return None
        country, name, ut = _tournament_parts(ev)
        season = ut.get("season")
        if season is None:
            season = (ev.get("season") or {}).get("id")      # SofaScore: mövsüm id-si
        return UpcomingMatch(
            event_id=ev["id"],
            start=datetime.fromtimestamp(ev["startTimestamp"], self.tz),
            country=country,
            tournament=name,
            home_id=home["id"],
            home_name=home.get("name") or "?",
            away_id=away["id"],
            away_name=away.get("name") or "?",
            league_id=ut.get("id"),
            season=season,
            raw=ev,
        )

    def _to_past(self, ev: dict, team_id: int) -> PastMatch:
        home = ev.get("homeTeam") or {}
        away = ev.get("awayTeam") or {}
        _, name, _ = _tournament_parts(ev)
        return PastMatch(
            event_id=ev["id"],
            start=datetime.fromtimestamp(ev.get("startTimestamp") or 0, self.tz),
            home=home.get("name") or "?",
            away=away.get("name") or "?",
            home_goals=_goals(ev.get("homeScore")),
            away_goals=_goals(ev.get("awayScore")),
            tournament=name,
            is_home=home.get("id") == team_id,
            has_xg=ev.get("hasXg"),
            home_ht=_period1(ev.get("homeScore")),
            away_ht=_period1(ev.get("awayScore")),
        )

    def _check_teams(
        self, teams: dict[int, str], progress: Optional[ProgressFn]
    ) -> dict[int, TeamCheck]:
        """
        3 faza:
          1) hər komandanın son N oyunu — qolsuzdurmu?
          2) qolsuzların SON oyununun xG-si → meyar
          3) uyğun gələnlərin əvvəlki qolsuz oyunlarının xG-si (yalnız göstərmək üçün)
        Mənbənin prefetch_xg metodu varsa (API-Football), xG-lər fazadan əvvəl toplu çəkilir.
        """
        checks: dict[int, TeamCheck] = {}
        if not teams:
            return checks

        def scoreless_job(team_id: int) -> TeamCheck:
            return self.check_scoreless(team_id, teams[team_id])

        for team_id, result in self._parallel(scoreless_job, list(teams), progress, "Komandalar yoxlanılır"):
            if isinstance(result, Exception):
                log.warning("Komanda %s (%s) yoxlanılmadı: %s", team_id, teams[team_id], result)
                result = TeamCheck(team_id=team_id, team_name=teams[team_id], last_matches=[], error=str(result))
            checks[team_id] = result

        order = {team_id: i for i, team_id in enumerate(teams)}
        scoreless = sorted((c for c in checks.values() if c.scoreless),
                           key=lambda c: order.get(c.team_id, len(order)))
        self._prefetch([c.last_matches[0] for c in scoreless])
        for c, result in self._parallel(self._fill_last_xg, scoreless, progress, "xG yoxlanılır"):
            if isinstance(result, Exception):
                log.warning("xG alınmadı (%s): %s", c.team_name, result)
                c.error = str(result)

        flagged = [c for c in scoreless if c.flagged]
        self._prefetch([p for c in flagged for p in c.last_matches[1:]])
        for c, result in self._parallel(self._fill_rest_xg, flagged, None, ""):
            if isinstance(result, Exception):
                log.warning("Əvvəlki oyunun xG-si alınmadı (%s): %s", c.team_name, result)
        return checks

    def _parallel(self, fn, items: list, progress: Optional[ProgressFn], stage: str):
        """fn-i item-lər üzərində paralel işlədir; (item, nəticə | Exception) cütlərini verir."""
        total = len(items)
        if not total:
            return
        with ThreadPoolExecutor(max_workers=max(1, self.settings.workers)) as pool:
            futures = {pool.submit(fn, item): item for item in items}
            for done, fut in enumerate(as_completed(futures), start=1):
                item = futures[fut]
                try:
                    yield item, fut.result()
                except Exception as exc:  # bir elementin xətası analizi dayandırmasın
                    yield item, exc
                if progress and stage:
                    progress(done, total, stage)

    def _prefetch(self, matches: list[PastMatch]) -> None:
        prefetch = getattr(self.client, "prefetch_xg", None)
        if not prefetch:
            return
        ids = [p.event_id for p in matches if p.has_xg is not False and p.xg_for is None]
        if ids:
            try:
                prefetch(ids)
            except Exception as exc:
                log.warning("Toplu xG çəkilmədi: %s", exc)

    def check_scoreless(self, team_id: int, team_name: str) -> TeamCheck:
        """Faza 1: komandanın son N oyunu qolsuzdurmu (xG-siz)."""
        n = self.settings.scoreless_matches
        events = self.client.team_last_events(team_id)
        if self.settings.ignore_friendlies:
            events = [ev for ev in events if not _is_friendly(ev)]
        past = [self._to_past(ev, team_id) for ev in events[:n]]
        check = TeamCheck(team_id=team_id, team_name=team_name, last_matches=past)
        if len(past) == n and all(p.goals_for is not None and p.goals_for == 0 for p in past):
            check.scoreless = True
        return check

    def _fill_last_xg(self, check: TeamCheck) -> None:
        """Faza 2: son oyunun xG-si meyarı həll edir."""
        last = check.last_matches[0]
        self._fill_xg(last)
        check.last_xg = last.xg_for
        check.flagged = last.xg_for is not None and last.xg_for > self.settings.xg_threshold

    def _fill_rest_xg(self, check: TeamCheck) -> None:
        """Faza 3: uyğun komandanın əvvəlki qolsuz oyunlarının xG-si (göstərmək üçün)."""
        for p in check.last_matches[1:]:
            self._fill_xg(p)

    def check_team(self, team_id: int, team_name: str) -> TeamCheck:
        """Bir komanda üçün bütün fazalar (əl ilə yoxlama / testlər üçün)."""
        check = self.check_scoreless(team_id, team_name)
        if check.scoreless:
            self._fill_last_xg(check)
            if check.flagged:
                self._fill_rest_xg(check)
        return check

    def _fill_xg(self, p: PastMatch) -> None:
        if p.has_xg is False or p.xg_for is not None:   # mənbə "xG yoxdur" deyirsə / artıq dolubsa
            return
        xg = self.client.event_xg(p.event_id)
        if xg is not None:
            p.xg_for, p.xg_against = (xg[0], xg[1]) if p.is_home else (xg[1], xg[0])
