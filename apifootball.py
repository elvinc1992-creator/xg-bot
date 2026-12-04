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

log = logging.getLogger(__name__)

BASE_URL = "https://v3.football.api-sports.io"

TTL_PAST = 7 * 24 * 60 * 60      # köhnə günlərin nəticələri dəyişmir
TTL_RECENT = 3 * 60 * 60         # dünən / bugün — oyunlar hələ bitə bilər
TTL_FUTURE = 60 * 60             # gələcək günlərin cədvəli
TTL_XG = 30 * 24 * 60 * 60       # bitmiş oyunun statistikası

FINISHED = {"FT", "AET", "PEN"}
NOT_STARTED = {"NS", "TBD"}
IN_PROGRESS = {"1H", "HT", "2H", "ET", "BT", "P", "LIVE", "SUSP", "INT"}

_NONE_MARKER = {"__none__": True}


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
            "uniqueTournament": {"id": league.get("id"), "name": league.get("name") or "?"},
        },
        "homeTeam": {"id": home["id"], "name": home.get("name") or "?"},
        "awayTeam": {"id": away["id"], "name": away.get("name") or "?"},
        "homeScore": {"current": goals.get("home")},
        "awayScore": {"current": goals.get("away")},
    }


def _to_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(str(value).replace(",", ".").replace("%", "").strip())
    except ValueError:
        return None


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
        self._pool_lock = threading.Lock()
        self._xg: dict[int, Optional[tuple[float, float]]] = {}
        self._xg_lock = threading.Lock()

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
        key = f"af:fixtures:{date_str}:{self.timezone}"
        hit = self.cache.get(key)
        if hit is not None:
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
            self._pool = dict(pool)
            log.info("Nəticə hovuzu: son %d gün, %d komanda", self.past_days, len(self._pool))
            return self._pool

    def team_last_events(self, team_id: int) -> list[dict]:
        return list(self._ensure_pool().get(team_id, []))

    # ---- xG ---------------------------------------------------------------------

    def _budget_left(self) -> bool:
        if self.request_count >= self.max_requests:
            log.warning("Bu işləmə üçün sorğu həddi (%d) doldu — qalan xG-lər soruşulmur", self.max_requests)
            return False
        return True

    def prefetch_xg(self, event_ids: list[int]) -> None:
        """xG-ləri 20-20 bir sorğu ilə öncədən çəkir (analizator çağırır)."""
        missing: list[int] = []
        for fid in dict.fromkeys(event_ids):
            if fid in self._xg:
                continue
            hit = self.cache.get(f"af:xg:{fid}")
            if hit is not None:
                self._xg[fid] = None if hit == _NONE_MARKER else (hit[0], hit[1])
            else:
                missing.append(fid)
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
                self._store_xg(fid, xg_from_statistics(f.get("statistics"), home_id))
            for fid in chunk:
                if fid not in seen:
                    self._store_xg(fid, None)

    def _store_xg(self, fid: int, xg: Optional[tuple[float, float]]) -> None:
        with self._xg_lock:
            self._xg[fid] = xg
        self.cache.set(f"af:xg:{fid}", _NONE_MARKER if xg is None else list(xg), TTL_XG)

    def event_xg(self, event_id: int) -> Optional[tuple[float, float]]:
        if event_id in self._xg:
            return self._xg[event_id]
        hit = self.cache.get(f"af:xg:{event_id}")
        if hit is not None:
            return None if hit == _NONE_MARKER else (hit[0], hit[1])
        if not self._budget_left():
            return None
        # ehtiyat yol: tək oyunun statistikası (batch cavabında 'statistics' olmayanda)
        raw = self._request("/fixtures/statistics", {"fixture": event_id})
        home_id = self._home_id_for(event_id)
        if home_id is None and raw:
            home_id = ((raw[0] or {}).get("team") or {}).get("id")   # API ev sahibini birinci qaytarır
        xg = xg_from_statistics(raw, home_id) if home_id is not None else None
        self._store_xg(event_id, xg)
        return xg

    def _home_id_for(self, event_id: int) -> Optional[int]:
        for evs in (self._pool or {}).values():
            for ev in evs:
                if ev["id"] == event_id:
                    return ev["homeTeam"]["id"]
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
        # hər liqadan bir oyun, ən çox 20 — bir sorğu
        sample: dict = {}
        for e in events:
            lg = (e["tournament"]["category"]["name"], e["tournament"]["name"])
            if lg not in sample and len(sample) < 20:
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
