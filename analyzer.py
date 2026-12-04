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


def parse_date_args(args: Optional[str], today: date) -> list[date]:
    """
    /analiz komandasının arqumentlərini tarixlərə çevirir:
      (boş)            -> bugün + sabah + bazar
      bugun sabah bazar
      2026-12-06       -> konkret tarix (bir neçəsi ola bilər)
      3                -> növbəti 3 gün
    """
    if not args or not args.strip():
        return target_dates(today)
    out: set[date] = set()
    for token in args.split():
        t = token.lower().replace("ü", "u").replace("ı", "i").replace("ə", "e")
        if t in ("bugun", "bu-gun", "today"):
            out.add(today)
        elif t in ("sabah", "tomorrow"):
            out.add(today + timedelta(days=1))
        elif t in ("bazar", "sunday"):
            out.add(next_sunday(today))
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

    @property
    def goals_for(self) -> Optional[int]:
        return self.home_goals if self.is_home else self.away_goals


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
class UpcomingMatch:
    event_id: int
    start: datetime
    country: str
    tournament: str
    home_id: int
    home_name: str
    away_id: int
    away_name: str
    flags: list[TeamCheck] = field(default_factory=list)


@dataclass
class AnalysisResult:
    dates: list[date]
    matches: list[UpcomingMatch]   # yalnız meyara uyğun komandası olan oyunlar
    events_checked: int
    teams_checked: int
    scoreless_teams: int
    no_xg_teams: int
    errors: int
    xg_threshold: float
    scoreless_matches: int
    requests_made: int
    duration_sec: float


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
        dates = sorted(set(dates)) if dates else target_dates(today)

        if progress:
            progress(0, 0, "Oyun cədvəli yüklənir")
        events = self._load_events(dates)
        upcoming, teams = self._select_upcoming(events, dates, now_ts)
        log.info("%d oyun seçildi, %d komanda yoxlanılacaq", len(upcoming), len(teams))

        checks = self._check_teams(teams, progress)

        for m in upcoming:
            for team_id in (m.home_id, m.away_id):
                c = checks.get(team_id)
                if c and c.flagged:
                    m.flags.append(c)
        matches = sorted(
            (m for m in upcoming if m.flags),
            key=lambda m: (m.start, m.country, m.tournament),
        )

        return AnalysisResult(
            dates=dates,
            matches=matches,
            events_checked=len(upcoming),
            teams_checked=len(teams),
            scoreless_teams=sum(1 for c in checks.values() if c.scoreless),
            no_xg_teams=sum(1 for c in checks.values() if c.scoreless and c.last_xg is None),
            errors=sum(1 for c in checks.values() if c.error),
            xg_threshold=self.settings.xg_threshold,
            scoreless_matches=self.settings.scoreless_matches,
            requests_made=getattr(self.client, "request_count", 0) - req0,
            duration_sec=time.monotonic() - t0,
        )

    # -- addımlar ---------------------------------------------------------------

    def _load_events(self, dates: list[date]) -> list[dict]:
        # Saat qurşağı fərqinə görə qonşu günləri də götürürük; lokal tarixə görə sonra süzülür
        days: set[date] = set()
        for d in dates:
            days.update({d - timedelta(days=1), d, d + timedelta(days=1)})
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
            teams[m.home_id] = m.home_name
            teams[m.away_id] = m.away_name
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
        country, name, _ = _tournament_parts(ev)
        return UpcomingMatch(
            event_id=ev["id"],
            start=datetime.fromtimestamp(ev["startTimestamp"], self.tz),
            country=country,
            tournament=name,
            home_id=home["id"],
            home_name=home.get("name") or "?",
            away_id=away["id"],
            away_name=away.get("name") or "?",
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
        )

    def _check_teams(
        self, teams: dict[int, str], progress: Optional[ProgressFn]
    ) -> dict[int, TeamCheck]:
        checks: dict[int, TeamCheck] = {}
        total = len(teams)
        if not total:
            return checks
        with ThreadPoolExecutor(max_workers=max(1, self.settings.workers)) as pool:
            futures = {
                pool.submit(self.check_team, team_id, name): team_id
                for team_id, name in teams.items()
            }
            for done, fut in enumerate(as_completed(futures), start=1):
                team_id = futures[fut]
                try:
                    checks[team_id] = fut.result()
                except Exception as exc:  # bir komandanın xətası analizi dayandırmasın
                    log.warning("Komanda %s (%s) yoxlanılmadı: %s", team_id, teams[team_id], exc)
                    checks[team_id] = TeamCheck(
                        team_id=team_id, team_name=teams[team_id], last_matches=[], error=str(exc)
                    )
                if progress:
                    progress(done, total, "Komandalar yoxlanılır")
        return checks

    def check_team(self, team_id: int, team_name: str) -> TeamCheck:
        """Bir komanda üçün meyarı yoxlayır."""
        n = self.settings.scoreless_matches
        events = self.client.team_last_events(team_id)
        if self.settings.ignore_friendlies:
            events = [ev for ev in events if not _is_friendly(ev)]
        past = [self._to_past(ev, team_id) for ev in events[:n]]
        check = TeamCheck(team_id=team_id, team_name=team_name, last_matches=past)

        if len(past) < n:
            return check
        if any(p.goals_for is None or p.goals_for > 0 for p in past):
            return check
        check.scoreless = True

        # Meyarı SON oyunun xG-si həll edir
        last = past[0]
        self._fill_xg(last)
        check.last_xg = last.xg_for
        check.flagged = last.xg_for is not None and last.xg_for > self.settings.xg_threshold

        # Uyğun gəlirsə, əvvəlki qolsuz oyunların xG-sini də göstərmək üçün çəkirik
        if check.flagged:
            for p in past[1:]:
                self._fill_xg(p)
        return check

    def _fill_xg(self, p: PastMatch) -> None:
        if p.has_xg is False:        # SofaScore özü deyir ki, bu oyunda xG yoxdur
            return
        xg = self.client.event_xg(p.event_id)
        if xg is not None:
            p.xg_for, p.xg_against = (xg[0], xg[1]) if p.is_home else (xg[1], xg[0])
