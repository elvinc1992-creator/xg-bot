"""
API-Football (api-sports.io) müştərisi — rəsmi API, serverlərdən bloklanmır.

Sorğu büdcəsi (pulsuz plan: gündə 100 sorğu) üçün belə qurulub:
  * bir günün BÜTÜN liqalardakı oyunları 1 sorğu ilə gəlir  (/fixtures?date=...)
  * komandaların son oyunları ayrıca soruşulmur — son PAST_DAYS günün nəticələrindən
    yerli "hovuz" qurulur (PAST_DAYS + 1 sorğu)
  * xG lazım olan oyunların statistikası 20-20 bir sorğuda gəlir  (/fixtures?ids=a-b-c)
  * MAX_REQUESTS_PER_RUN həddinə çatanda xG sorğuları dayandırılır (gündəlik limit bitməsin)

Analizatorun gözlədiyi formata (SofaScore-a bənzər lüğətlər) çevirir, ona görə
analyzer.py hər iki mənbə ilə eyni işləyir.

Yoxlama üçün:
  python apifootball.py status            # açar işləyirmi, bu gün neçə sorğu qalıb (1 sorğu)
  python apifootball.py gun 2026-12-05    # günün oyunları (1 sorğu)
  python apifootball.py xg 2026-12-03     # həmin günün oyunlarında hansı liqalarda xG var (2 sorğu)
"""
from __future__ import annotations

import logging
import random
import sys
import threading
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo

import requests

from cache import Cache
from odds import Odds, pick_bookmaker

log = logging.getLogger(__name__)

BASE_URL = "https://v3.football.api-sports.io"

TTL_PAST = 7 * 24 * 60 * 60      # köhnə günlərin nəticələri dəyişmir
TTL_RECENT = 3 * 60 * 60         # dünən / bugün — oyunlar hələ bitə bilər
TTL_FUTURE = 60 * 60             # gələcək günlərin cədvəli
TTL_XG = 30 * 24 * 60 * 60       # bitmiş oyunun statistikası
TTL_LEAGUE_YES = 30 * 24 * 60 * 60   # "bu liqada xG var" yaddaşı
TTL_LEAGUE_NO = 10 * 24 * 60 * 60    # "bu liqada xG yoxdur" — arabir yenidən yoxlanır
TTL_PLAN = 30 * 24 * 60 * 60         # "pulsuz planda ids yoxdur" yaddaşı
TTL_H2H = 24 * 60 * 60               # qarşılıqlı oyunlar
TTL_STANDINGS = 12 * 60 * 60         # turnir cədvəli
TTL_ODDS = 6 * 60 * 60               # əmsallar dəyişir
STATS_SETTLE_SEC = 6 * 60 * 60       # oyun bitəndən 6 saat sonra statistikanın yoxluğu "liqada yoxdur" sayılır

FINISHED = {"FT", "AET", "PEN"}
NOT_STARTED = {"NS", "TBD"}
IN_PROGRESS = {"1H", "HT", "2H", "ET", "BT", "P", "LIVE", "SUSP", "INT"}

_NONE_MARKER = {"__none__": True}
CACHE_VER = "v3"                     # normallaşdırılmış fikstur formatı dəyişəndə artırın (köhnə keş atılır)


class ApiFootballError(Exception):
    """API xətası (açar səhvdir, limit bitib, şəbəkə və s.)."""


def _status_type(short: Optional[str]) -> str:
    if short in FINISHED:
        return "finished"
    if short in NOT_STARTED:
        return "notstarted"
    if short in IN_PROGRESS:
        return "inprogress"
    return "canceled"      # PST, CANC, ABD, AWD, WO və s.


def normalize_fixture(f: dict) -> Optional[dict]:
    """API-Football fiksturunu analizatorun başa düşdüyü lüğətə çevirir."""
    fx = f.get("fixture") or {}
    league = f.get("league") or {}
    teams = f.get("teams") or {}
    home = teams.get("home") or {}
    away = teams.get("away") or {}
    goals = f.get("goals") or {}
    halftime = ((f.get("score") or {}).get("halftime")) or {}
    if fx.get("id") is None or home.get("id") is None or away.get("id") is None:
        return None
    return {
        "id": fx["id"],
        "startTimestamp": fx.get("timestamp") or 0,
        "status": {"type": _status_type((fx.get("status") or {}).get("short")),
                   "code": (fx.get("status") or {}).get("short")},
        "tournament": {
            "name": league.get("name") or "?",
            "category": {"name": league.get("country") or ""},
            "uniqueTournament": {"id": league.get("id"), "name": league.get("name") or "?", "season": league.get("season")},
        },
        "homeTeam": {"id": home["id"], "name": home.get("name") or "?"},
        "awayTeam": {"id": away["id"], "name": away.get("name") or "?"},
        "homeScore": {"current": goals.get("home"), "period1": halftime.get("home")},
        "awayScore": {"current": goals.get("away"), "period1": halftime.get("away")},
    }


def _stale_format(events: Any) -> bool:
    """Keşdəki yazı köhnə formatdadırsa (1-ci hissə hesabı sahəsi yoxdur) True — yenidən çəkilir."""
    if not isinstance(events, list):
        return True
    return any("period1" not in (ev.get("homeScore") or {})
               or "season" not in ((ev.get("tournament") or {}).get("uniqueTournament") or {})
               for ev in events if isinstance(ev, dict))


def _to_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(str(value).replace(",", ".").replace("%", "").strip())
    except ValueError:
        return None


def _stat_value(entry: dict, names: tuple[str, ...]) -> Optional[float]:
    for item in (entry or {}).get("statistics") or []:
        t = str((item or {}).get("type") or "").strip().lower().replace(" ", "_")
        if t in names:
            return _to_float(item.get("value"))
    return None


EMPTY_STATS: dict = {"xg": None, "yellow": None, "red": None, "pen": None, "var": None}


def _stats_from_entries(entries: Any, home_id: int) -> dict:
    """'statistics' siyahısından xG, sarı və qırmızı vərəqəni (ev, qonaq) çıxarır."""
    out: dict = dict(EMPTY_STATS)
    if not isinstance(entries, list) or not entries:
        return out
    vals = {"xg": [None, None], "yellow": [None, None], "red": [None, None]}
    for entry in entries:
        team_id = ((entry or {}).get("team") or {}).get("id")
        idx = 0 if team_id == home_id else 1
        vals["xg"][idx] = _stat_value(entry, ("expected_goals", "xg", "expected_goal"))
        vals["yellow"][idx] = _stat_value(entry, ("yellow_cards", "yellow_card", "yellowcards"))
        vals["red"][idx] = _stat_value(entry, ("red_cards", "red_card", "redcards"))
    if None not in vals["xg"]:
        out["xg"] = [float(vals["xg"][0]), float(vals["xg"][1])]
    if None not in vals["yellow"]:
        out["yellow"] = [int(vals["yellow"][0]), int(vals["yellow"][1])]
    if None not in vals["red"]:
        out["red"] = [int(vals["red"][0]), int(vals["red"][1])]
    return out


def _discipline_from_events(events: Any, home_id: int) -> dict:
    """
    'events' siyahısından (ev, qonaq) üçün qırmızı vərəqə və penalti (vurulan + vurulmayan) sayı.
    Penalti seriyası (comments "Penalty Shootout" / 120-ci dəqiqədən sonra) sayılmır.
    Hadisə siyahısı yoxdursa və ya boşdursa (liqada hadisə təminatı yoxdur) -> None.
    """
    if not isinstance(events, list) or not events:
        return {"red": None, "pen": None, "var": None}
    red, pen, var = [0, 0], [0, 0], [0, 0]
    for ev in events:
        if not isinstance(ev, dict):
            continue
        idx = 0 if ((ev.get("team") or {}).get("id")) == home_id else 1
        etype = str(ev.get("type") or "").strip().lower()
        detail = str(ev.get("detail") or "").strip().lower()
        comments = str(ev.get("comments") or "").lower()
        if etype == "card" and ("red" in detail or "second yellow" in detail):
            red[idx] += 1
        elif etype == "goal" and "penalty" in detail:
            elapsed = (ev.get("time") or {}).get("elapsed")
            shootout = "shootout" in comments or (isinstance(elapsed, (int, float)) and elapsed > 120)
            if not shootout:
                pen[idx] += 1
        elif etype == "var":                                   # VAR baxışı (qol/penalti/kart qərarı)
            var[idx] += 1
    return {"red": red, "pen": pen, "var": var}


def _merge_stats(stats: dict, disc: dict, events_fetched: bool) -> dict:
    """
    Statistika + hadisələr: qırmızı üçün ikisinin böyüyü (ikinci sarı bəzən yalnız statistikada görünür).
    "events": hadisə siyahısı soruşulub (False olsa, penalti/qırmızı lazım olanda bir də soruşulur).
    """
    out = dict(EMPTY_STATS)
    out.update(stats)
    out["pen"] = disc.get("pen")
    out["var"] = disc.get("var")
    ev_red, st_red = disc.get("red"), stats.get("red")
    if ev_red is not None and st_red is not None:
        out["red"] = [max(ev_red[0], st_red[0]), max(ev_red[1], st_red[1])]
    else:
        out["red"] = ev_red if ev_red is not None else st_red
    out["events"] = bool(events_fetched)
    return out


def _stats_complete(hit: Any, need_events: bool = False) -> bool:
    """Keşdəki statistika yazısı yeni formatdadır (qırmızı/penalti sahələri var; lazımsa hadisələr də soruşulub)?"""
    if not (isinstance(hit, dict) and "pen" in hit and "red" in hit and "var" in hit):
        return False
    return bool(hit.get("events")) or not need_events


def xg_from_statistics(entries: Any, home_id: int) -> Optional[tuple[float, float]]:
    """
    'statistics' siyahısından (hər komanda üçün bir element) (ev xG, qonaq xG) çıxarır.
    Element forması: {"team": {"id": ..}, "statistics": [{"type": "expected_goals", "value": "1.23"}, ...]}
    """
    if not isinstance(entries, list) or not entries:
        return None
    home_xg = away_xg = None
    for entry in entries:
        team_id = ((entry or {}).get("team") or {}).get("id")
        value = None
        for item in (entry or {}).get("statistics") or []:
            t = str((item or {}).get("type") or "").strip().lower().replace(" ", "_")
            if t in ("expected_goals", "xg", "expected_goal"):
                value = _to_float(item.get("value"))
                break
        if team_id == home_id:
            home_xg = value
        else:
            away_xg = value
    if home_xg is None or away_xg is None:
        return None
    return home_xg, away_xg


class ApiFootballClient:
    fetch_neighbor_days = False   # /fixtures?date=&timezone= artıq yerli tarixə görə süzür

    def __init__(
        self,
        cache: Cache,
        api_key: str,
        timezone: str = "Asia/Baku",
        min_interval: float = 3.0,
        past_days: int = 21,
        max_requests: int = 90,
        max_retries: int = 4,
        timeout: float = 30.0,
        now_fn=None,
    ) -> None:
        if not api_key:
            raise ApiFootballError("API_FOOTBALL_KEY təyin edilməyib (dashboard.api-football.com → API key).")
        self.cache = cache
        self.api_key = api_key
        self.timezone = timezone
        self.tz = ZoneInfo(timezone)
        self.min_interval = min_interval
        self.past_days = past_days
        self.max_requests = max_requests
        self.max_retries = max_retries
        self.timeout = timeout
        self.now_fn = now_fn or (lambda: datetime.now(self.tz))   # testlərdə sabit tarix üçün
        self.request_count = 0
        self.remaining_today: Optional[int] = None
        self._lock = threading.Lock()
        self._last_request = 0.0
        self._session = requests.Session()
        self._session.headers.update({"x-apisports-key": api_key, "Accept": "application/json"})
        self._pool: Optional[dict[int, list[dict]]] = None
        self._event_index: dict[int, dict] = {}
        self._pool_lock = threading.Lock()
        self._stats: dict[int, dict] = {}            # fixture id -> {"xg": [h, a] | None, "yellow": [h, a] | None}
        self._xg_lock = threading.Lock()
        # Pulsuz planda /fixtures?ids= (20 oyun bir sorğuda) işləmir — bir dəfə öyrənib yadda saxlayırıq
        plan_hit = self.cache.get("af:batch_supported")
        self.batch_supported: Optional[bool] = None if plan_hit is None else bool(plan_hit.get("ok"))

    # ---- aşağı səviyyə ------------------------------------------------------

    def _throttle(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait = self._last_request + self.min_interval - now
            if wait > 0:
                time.sleep(wait)
            self._last_request = time.monotonic()
            self.request_count += 1

    def _request(self, path: str, params: dict) -> list:
        """GET; cavabın 'response' siyahısını qaytarır. 429 / limit xətalarını özü idarə edir."""
        last_err: Optional[Exception] = None
        for attempt in range(self.max_retries):
            self._throttle()
            try:
                resp = self._session.get(BASE_URL + path, params=params, timeout=self.timeout)
            except Exception as exc:
                last_err = exc
                log.warning("Şəbəkə xətası %s %s: %s (cəhd %d/%d)", path, params, exc, attempt + 1, self.max_retries)
                time.sleep(min(60.0, (2 ** attempt) + random.uniform(0.2, 1.0)))
                continue

            remaining = resp.headers.get("x-ratelimit-requests-remaining")
            if remaining is not None and remaining.isdigit():
                self.remaining_today = int(remaining)

            if resp.status_code == 429:
                log.warning("Dəqiqəlik limit (429) — 61 san gözlənilir")
                time.sleep(61)
                continue
            if resp.status_code != 200:
                last_err = ApiFootballError(f"HTTP {resp.status_code}: {path} {params}")
                log.warning("%s (cəhd %d/%d)", last_err, attempt + 1, self.max_retries)
                time.sleep(min(60.0, (2 ** attempt) + random.uniform(0.2, 1.0)))
                continue

            try:
                data = resp.json()
            except ValueError as exc:
                last_err = exc
                continue

            errors = data.get("errors")
            if errors:   # API-Football xətanı HTTP 200 ilə, 'errors' sahəsində qaytarır
                text = str(errors)
                if isinstance(errors, dict) and "rateLimit" in errors:
                    log.warning("Dəqiqəlik limit — 61 san gözlənilir: %s", text)
                    time.sleep(61)
                    continue
                if isinstance(errors, dict) and "requests" in errors:
                    raise ApiFootballError(f"Gündəlik sorğu limiti bitib: {errors['requests']}")
                raise ApiFootballError(f"API xətası: {text}")
            return data.get("response") or []
        raise ApiFootballError(f"{path} {params} alınmadı: {last_err}")

    # ---- fiksturlar -----------------------------------------------------------

    def _ttl_for(self, d: date) -> float:
        today = self.now_fn().date()
        if d < today - timedelta(days=1):
            return TTL_PAST
        if d <= today:
            return TTL_RECENT
        return TTL_FUTURE

    def fixtures_by_date(self, date_str: str) -> list[dict]:
        key = f"af:fixtures:{CACHE_VER}:{date_str}:{self.timezone}"
        hit = self.cache.get(key)
        if hit is not None and not _stale_format(hit):
            return hit
        raw = self._request("/fixtures", {"date": date_str, "timezone": self.timezone})
        events = [ev for ev in (normalize_fixture(f) for f in raw) if ev is not None]
        self.cache.set(key, events, self._ttl_for(date.fromisoformat(date_str)))
        return events

    def scheduled_events(self, date_str: str) -> list[dict]:
        return self.fixtures_by_date(date_str)

    # ---- komandaların son oyunları (yerli hovuz) --------------------------------

    def _ensure_pool(self) -> dict[int, list[dict]]:
        with self._pool_lock:
            if self._pool is not None:
                return self._pool
            today = self.now_fn().date()
            pool: dict[int, list[dict]] = defaultdict(list)
            for back in range(self.past_days, -1, -1):          # today-past_days .. today
                d = today - timedelta(days=back)
                for ev in self.fixtures_by_date(d.isoformat()):
                    if ev["status"]["type"] != "finished":
                        continue
                    pool[ev["homeTeam"]["id"]].append(ev)
                    pool[ev["awayTeam"]["id"]].append(ev)
            for evs in pool.values():
                evs.sort(key=lambda e: e.get("startTimestamp") or 0, reverse=True)
                for ev in evs:
                    self._event_index[ev["id"]] = ev
            self._pool = dict(pool)
            total = len(self._event_index)
            with_ht = sum(1 for ev in self._event_index.values() if (ev.get("homeScore") or {}).get("period1") is not None)
            log.info("Nəticə hovuzu: son %d gün, %d komanda, %d oyun (1-ci hissə hesabı olan: %d)",
                     self.past_days, len(self._pool), total, with_ht)
            if total and with_ht < total * 0.5:
                log.warning("Oyunların çoxunda 1-ci hissə hesabı yoxdur — keş köhnə ola bilər, növbəti işləmədə yenilənəcək")
            return self._pool

    def team_last_events(self, team_id: int, min_count: int = 2) -> list[dict]:
        """Komandanın hovuzdakı (son PAST_DAYS gün) bitmiş oyunları — ən yenisi birinci. min_count burada lazım deyil."""
        return list(self._ensure_pool().get(team_id, []))

    # ---- qarşılıqlı oyunlar --------------------------------------------------------

    def h2h_last(self, home_id: int, away_id: int, limit: int = 5, event_id: Optional[int] = None) -> list[dict]:
        """İki komandanın son `limit` bitmiş qarşılıqlı oyunu — ən yenisi birinci (bütün turnirlər)."""
        key = f"af:h2h:{CACHE_VER}:{min(home_id, away_id)}-{max(home_id, away_id)}:{limit}"
        hit = self.cache.get(key)
        if hit is not None and not _stale_format(hit):
            return hit
        raw = self._request(
            "/fixtures/headtohead",
            {"h2h": f"{home_id}-{away_id}", "last": limit, "timezone": self.timezone},
        )
        events = [ev for ev in (normalize_fixture(f) for f in raw) if ev and ev["status"]["type"] == "finished"]
        events.sort(key=lambda e: e.get("startTimestamp") or 0, reverse=True)
        events = events[:limit]
        self.cache.set(key, events, TTL_H2H)
        return events

    # ---- əmsallar ---------------------------------------------------------------------

    def match_odds(self, event_id: int, bookmakers: Optional[list[int]] = None) -> Optional[Odds]:
        """Oyunun 1X2 (Match Winner) əmsalları — üstünlük verilən bukmeker, yoxdursa ortalama."""
        key = f"af:odds:{event_id}"
        hit = self.cache.get(key)
        if hit is None:
            raw = self._request("/odds", {"fixture": event_id, "bet": 1})
            offers = []
            for item in raw:
                for bm in (item.get("bookmakers") or []):
                    for bet in (bm.get("bets") or []):
                        if bet.get("id") not in (1, None) and str(bet.get("name", "")).lower() != "match winner":
                            continue
                        vals = {str(v.get("value", "")).lower(): v.get("odd") for v in (bet.get("values") or [])}
                        offers.append({"id": bm.get("id"), "name": bm.get("name") or "",
                                       "home": vals.get("home"), "draw": vals.get("draw"), "away": vals.get("away")})
            hit = {"offers": offers}
            self.cache.set(key, hit, TTL_ODDS)
        return pick_bookmaker(hit.get("offers") or [], bookmakers or [])

    # ---- xG ---------------------------------------------------------------------

    def _budget_left(self) -> bool:
        if self.request_count >= self.max_requests:
            log.warning("Bu işləmə üçün sorğu həddi (%d) doldu — qalan xG-lər soruşulmur", self.max_requests)
            return False
        if self.remaining_today is not None and self.remaining_today <= 1:
            log.warning("Gündəlik sorğu limiti bitmək üzrədir — qalan xG-lər soruşulmur")
            return False
        return True

    # ---- liqa üzrə xG əhatəsi yaddaşı ------------------------------------------------

    def _event_in_pool(self, event_id: int) -> Optional[dict]:
        return self._event_index.get(event_id)

    def _league_of(self, event_id: int) -> Optional[int]:
        ev = self._event_in_pool(event_id)
        return (ev["tournament"]["uniqueTournament"] or {}).get("id") if ev else None

    def league_has_xg(self, league_id: Optional[int]) -> Optional[bool]:
        """True / False — əvvəlki sorğulardan öyrənilib; None — hələ bilinmir (və ya 1 dəfə tapılmayıb)."""
        if league_id is None:
            return None
        hit = self.cache.get(f"af:league_xg:{league_id}")
        if hit is None:
            return None
        if hit.get("xg"):
            return True
        return False if hit.get("misses", 0) >= 2 else None

    def _learn_league(self, league_id: Optional[int], ev: Optional[dict], xg) -> None:
        if league_id is None:
            return
        if xg is not None:
            self.cache.set(f"af:league_xg:{league_id}", {"xg": True}, TTL_LEAGUE_YES)
            return
        # Statistika oyun bitəndən bir müddət sonra gəlir; çox təzə oyundan mənfi nəticə çıxarmırıq
        start = (ev or {}).get("startTimestamp") or 0
        if start and self.now_fn().timestamp() - start < STATS_SETTLE_SEC + 2 * 60 * 60:
            return
        hit = self.cache.get(f"af:league_xg:{league_id}") or {}
        if hit.get("xg"):
            return                                   # liqada xG var — bir oyunun boşluğu fikri dəyişmir
        misses = int(hit.get("misses", 0)) + 1       # 2 ayrı oyunda tapılmayanda "yoxdur" sayılır
        self.cache.set(f"af:league_xg:{league_id}", {"xg": False, "misses": misses}, TTL_LEAGUE_NO)

    # ---- oyun statistikası: xG + sarı vərəqə (bir çəkimdə ikisi də) ----------------------

    def prefetch_xg(self, event_ids: list[int]) -> None:
        """xG üçün: xG-siz liqalara sorğu getmir (analizatorun xG ekranı çağırır)."""
        self.prefetch_stats(event_ids, for_xg=True)

    def prefetch_stats(self, event_ids: list[int], for_xg: bool = False, with_events: bool = False) -> None:
        """
        Oyun statistikasını öncədən çəkir: mümkünsə 20-20 bir sorğu ilə (hadisələr də eyni cavabda gəlir),
        pulsuz planda tək-tək (with_events=True olanda hadisələr üçün ayrıca sorğu).
        """
        missing: list[int] = []
        for fid in dict.fromkeys(event_ids):
            if fid in self._stats and _stats_complete(self._stats[fid], with_events):
                continue
            hit = self.cache.get(f"af:fstats:{fid}")
            if _stats_complete(hit, with_events):
                self._stats[fid] = hit
            else:
                missing.append(fid)
        if not missing:
            return
        if self.batch_supported is not False:
            try:
                self._prefetch_batch(missing)
                if self.batch_supported is None:
                    self.batch_supported = True
                    self.cache.set("af:batch_supported", {"ok": True}, TTL_PLAN)
                return
            except ApiFootballError as exc:
                text = str(exc).lower()
                if "ids" in text and "plan" in text:
                    self.batch_supported = False
                    self.cache.set("af:batch_supported", {"ok": False}, TTL_PLAN)
                    log.info("Pulsuz planda 'ids' parametri yoxdur — statistika tək-tək soruşulacaq")
                else:
                    raise
        self._prefetch_single(missing, for_xg, with_events)

    def _prefetch_batch(self, missing: list[int]) -> None:
        for i in range(0, len(missing), 20):
            chunk = missing[i:i + 20]
            if not self._budget_left():
                break
            raw = self._request("/fixtures", {"ids": "-".join(str(x) for x in chunk)})
            seen: set[int] = set()
            for f in raw:
                fid = ((f.get("fixture") or {}).get("id"))
                if fid is None:
                    continue
                seen.add(fid)
                if "statistics" not in f:          # bu formada statistika gəlmirsə, tək-tək soruşulacaq
                    continue
                home_id = ((f.get("teams") or {}).get("home") or {}).get("id")
                stats = _merge_stats(_stats_from_entries(f.get("statistics"), home_id),
                                     _discipline_from_events(f.get("events"), home_id), events_fetched=True)
                self._store_stats(fid, stats)
                self._learn_league((f.get("league") or {}).get("id"), self._event_in_pool(fid), stats.get("xg"))
            for fid in chunk:
                if fid not in seen:
                    self._store_stats(fid, dict(EMPTY_STATS, events=True))

    def _prefetch_single(self, missing: list[int], for_xg: bool, with_events: bool = False) -> None:
        """Tək-tək. xG üçün: əvvəl xG-si bilinən liqalar, sonra naməlum liqalar; xG-siz liqalara sorğu getmir."""
        if not for_xg:
            for fid in missing:
                if not self._budget_left():
                    break
                self.event_stats(fid, with_events=with_events)
            return
        known_yes, unknown = [], []
        for fid in missing:
            status = self.league_has_xg(self._league_of(fid))
            if status is True:
                known_yes.append(fid)
            elif status is None:
                unknown.append(fid)
            else:
                self._store_stats(fid, dict(EMPTY_STATS, events=False))   # liqada xG yoxdur — sorğusuz
        skipped = len(missing) - len(known_yes) - len(unknown)
        if skipped:
            log.info("%d oyun xG-siz liqadadır — sorğu göndərilmir", skipped)
        for fid in known_yes + unknown:
            if not self._budget_left():
                break
            self.event_stats(fid, for_xg=True)

    def _store_stats(self, fid: int, stats: dict) -> None:
        with self._xg_lock:
            self._stats[fid] = stats
        self.cache.set(f"af:fstats:{fid}", stats, TTL_XG)

    def event_stats(self, event_id: int, for_xg: bool = False, with_events: bool = False) -> dict:
        """
        {"xg": [ev, qonaq] | None, "yellow": [...] | None, "red": [...] | None, "pen": [...] | None, "events": bool}
        — keşdə yoxdursa tək sorğularla çəkir: statistika (+ with_events=True olanda hadisələr).
        Toplu rejimdə (prefetch_stats) ikisi bir sorğuda gəlir.
        """
        cur = self._stats.get(event_id)
        if _stats_complete(cur, with_events):
            return cur
        hit = self.cache.get(f"af:fstats:{event_id}")
        if _stats_complete(hit, with_events):
            self._stats[event_id] = hit
            return hit
        base = hit if _stats_complete(hit) else (cur if _stats_complete(cur) else None)
        league_id = self._league_of(event_id)
        ev = self._event_in_pool(event_id)
        home_id = ev["homeTeam"]["id"] if ev else None
        if base is None:
            empty = dict(EMPTY_STATS, events=False)
            if for_xg and self.league_has_xg(league_id) is False:
                self._store_stats(event_id, empty)          # bilinən: bu liqada xG yoxdur
                return empty
            if not self._budget_left():
                return empty
            raw = self._request("/fixtures/statistics", {"fixture": event_id})
            if home_id is None and raw:
                home_id = ((raw[0] or {}).get("team") or {}).get("id")   # API ev sahibini birinci qaytarır
            stats = _stats_from_entries(raw, home_id) if home_id is not None else dict(EMPTY_STATS)
            self._learn_league(league_id, ev, stats.get("xg"))
        else:
            stats = {k: base.get(k) for k in ("xg", "yellow", "red")}     # statistika artıq keşdədir
        disc, fetched = {"red": None, "pen": None, "var": None}, False
        if with_events and home_id is not None and self._budget_left():
            disc = _discipline_from_events(self._request("/fixtures/events", {"fixture": event_id}), home_id)
            fetched = True
        stats = _merge_stats(stats, disc, events_fetched=fetched)
        self._store_stats(event_id, stats)
        return stats

    def event_xg(self, event_id: int) -> Optional[tuple[float, float]]:
        xg = self.event_stats(event_id, for_xg=True).get("xg")
        return None if xg is None else (float(xg[0]), float(xg[1]))

    def event_cards(self, event_id: int) -> Optional[tuple[int, int]]:
        """(ev sahibinin sarı vərəqəsi, qonağın sarı vərəqəsi) — yoxdursa None."""
        yc = self.event_stats(event_id).get("yellow")
        return None if yc is None else (int(yc[0]), int(yc[1]))

    def event_discipline(self, event_id: int) -> dict:
        """{"red": (ev, qonaq) | None, "pen": ... , "var": ...} — qırmızı vərəqə, penalti və VAR baxışı sayı."""
        st = self.event_stats(event_id, with_events=True)
        red, pen, var = st.get("red"), st.get("pen"), st.get("var")
        return {"red": None if red is None else (int(red[0]), int(red[1])),
                "pen": None if pen is None else (int(pen[0]), int(pen[1])),
                "var": None if var is None else (int(var[0]), int(var[1]))}

    # ---- turnir cədvəli ----------------------------------------------------------------

    def standings_points(self, league_id: Optional[int], season: Optional[int], home_id: int, away_id: int,
                         event: Optional[dict] = None) -> Optional[dict]:
        """
        İki komandanın eyni cədvəldəki xalı: {"home": (xal, yer), "away": (xal, yer), "group": ad}.
        Kubok / cədvəl yoxdur / komandalar eyni qrupda deyil -> None.
        """
        if league_id is None or season is None:
            return None
        key = f"af:standings:{league_id}:{season}"
        table = self.cache.get(key)
        if table is None:
            raw = self._request("/standings", {"league": league_id, "season": season})
            groups = []
            for item in raw:
                for group in ((item.get("league") or {}).get("standings") or []):
                    rows = {}
                    name = ""
                    for row in group or []:
                        tid = ((row or {}).get("team") or {}).get("id")
                        if tid is None:
                            continue
                        rows[str(tid)] = [row.get("points"), row.get("rank")]
                        name = row.get("group") or name
                    if rows:
                        groups.append({"name": name, "rows": rows})
            table = {"groups": groups}
            self.cache.set(key, table, TTL_STANDINGS)
        for group in table.get("groups") or []:
            rows = group.get("rows") or {}
            h, a = rows.get(str(home_id)), rows.get(str(away_id))
            if h and a and h[0] is not None and a[0] is not None:
                return {"home": (int(h[0]), h[1]), "away": (int(a[0]), a[1]), "group": group.get("name") or ""}
        return None


# ---- əl ilə yoxlama -----------------------------------------------------------

def _cli(argv: list[str]) -> None:
    import os

    from dotenv import load_dotenv

    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    key = os.getenv("API_FOOTBALL_KEY", "").strip()
    tz = os.getenv("TIMEZONE", "Asia/Baku").strip() or "Asia/Baku"
    client = ApiFootballClient(Cache(":memory:"), key, timezone=tz, min_interval=1.0, max_requests=30)
    cmd = argv[1] if len(argv) > 1 else ""
    arg = argv[2] if len(argv) > 2 else ""

    if cmd == "status":
        resp = client._request("/status", {})
        acc = resp if isinstance(resp, dict) else {}
        print("Hesab:", (acc.get("account") or {}).get("firstname"), "| plan:", (acc.get("subscription") or {}).get("plan"))
        req = acc.get("requests") or {}
        print(f"Bu gün istifadə: {req.get('current')} / {req.get('limit_day')}")
    elif cmd == "gun" and arg:
        events = client.fixtures_by_date(arg)
        leagues = {(e["tournament"]["category"]["name"], e["tournament"]["name"]) for e in events}
        print(f"{arg}: {len(events)} oyun, {len(leagues)} liqa")
        for e in events[:5]:
            print(" ", e["id"], e["status"]["code"], e["tournament"]["category"]["name"], "·",
                  e["tournament"]["name"], ":", e["homeTeam"]["name"], "-", e["awayTeam"]["name"])
    elif cmd == "xg" and arg:
        events = [e for e in client.fixtures_by_date(arg) if e["status"]["type"] == "finished"]
        # hər liqadan bir oyun, ən çox 10 (pulsuz planda hər biri 1 sorğu)
        sample: dict = {}
        for e in events:
            lg = (e["tournament"]["category"]["name"], e["tournament"]["name"])
            if lg not in sample and len(sample) < 10:
                sample[lg] = e["id"]
        client.prefetch_xg(list(sample.values()))
        for lg, fid in sample.items():
            xg = client.event_xg(fid)
            print(f"{'✅' if xg else '—'} {lg[0]} · {lg[1]}: {xg if xg else 'xG yoxdur'}")
        print(f"\n{len(events)} bitmiş oyun, {len({(e['tournament']['category']['name'], e['tournament']['name']) for e in events})} liqa; "
              f"yuxarıda nümunə kimi {len(sample)} liqa yoxlanıldı.")
    else:
        print("İstifadə: python apifootball.py status | gun YYYY-MM-DD | xg YYYY-MM-DD")
    if client.remaining_today is not None:
        print(f"Bu gün qalan sorğu: {client.remaining_today}")


if __name__ == "__main__":
    _cli(sys.argv)
