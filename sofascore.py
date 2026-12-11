"""
SofaScore-un qeyri-rəsmi API-si üçün müştəri.

Diqqət: bu API rəsmi deyil — SofaScore istənilən vaxt cavab formatını dəyişə
və ya sorğuları bloklaya bilər. Ona görə burada:
  * sorğular arasında fasilə saxlanılır (min_interval),
  * cavablar lokal SQLite keşində saxlanılır (eyni gün təkrar analiz sürətli olur),
  * 403 / 429 / 5xx alınanda eksponensial gözləmə ilə yenidən cəhd edilir
    və növbəti cəhddə alternativ domen sınanır,
  * curl_cffi quraşdırılıbsa sorğu real Chrome TLS-imzası ilə göndərilir
    (Cloudflare-in adi `requests`-ə 403 verməsinin qarşısını alır).

İstifadə olunan endpoint-lər:
  GET /sport/football/scheduled-events/{YYYY-MM-DD}           -> günün bütün oyunları
  GET /sport/football/scheduled-events/{YYYY-MM-DD}/inverse   -> saat qurşağı fərqinə düşən oyunlar
  GET /team/{teamId}/events/last/0                            -> komandanın son oyunları
  GET /event/{eventId}/statistics                             -> oyun statistikası (xG daxil)

Yoxlama üçün:
  python sofascore.py gun 2026-12-05
  python sofascore.py komanda 38      # team id
  python sofascore.py xg 12345678     # event id
"""
from __future__ import annotations

import logging
import random
import sys
import threading
import time
from typing import Any, Optional

import requests as _requests

try:
    from curl_cffi import requests as _cffi_requests  # type: ignore

    HAVE_CFFI = True
except Exception:  # pragma: no cover - kitabxana yoxdursa adi requests işləyir
    _cffi_requests = None
    HAVE_CFFI = False

from cache import Cache
from odds import Odds, to_decimal

log = logging.getLogger(__name__)

BASE_URLS = (
    "https://api.sofascore.com/api/v1",
    "https://www.sofascore.com/api/v1",
)

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

# Keş müddətləri (saniyə)
TTL_SCHEDULE = 60 * 60            # günün cədvəli — 1 saat
TTL_TEAM = 6 * 60 * 60            # komandanın son oyunları — 6 saat
TTL_STATS = 30 * 24 * 60 * 60     # bitmiş oyunun statistikası dəyişmir — 30 gün
TTL_H2H = 24 * 60 * 60            # qarşılıqlı oyunlar
TTL_ODDS = 6 * 60 * 60            # əmsallar
TTL_STANDINGS = 12 * 60 * 60      # turnir cədvəli

_NONE_MARKER = {"__none__": True}


class SofaScoreError(Exception):
    """Şəbəkə / HTTP xətası (cəhdlərdən sonra da alınmadı)."""


class NotFoundError(SofaScoreError):
    """404 — belə resurs yoxdur (məs. statistikası olmayan oyun)."""


def _to_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(str(value).replace(",", ".").replace("%", "").strip())
    except ValueError:
        return None


def parse_xg(stats: dict) -> Optional[tuple[float, float]]:
    """Statistika cavabından (ev sahibi xG, qonaq xG) cütünü çıxarır."""
    for period in stats.get("statistics") or []:
        if period.get("period") not in (None, "ALL"):
            continue
        for group in period.get("groups") or []:
            for item in group.get("statisticsItems") or []:
                key = str(item.get("key") or "").lower()
                name = str(item.get("name") or "").lower()
                if key == "expectedgoals" or name.startswith("expected goals"):
                    home = item.get("homeValue")
                    away = item.get("awayValue")
                    if home is None:
                        home = _to_float(item.get("home"))
                    if away is None:
                        away = _to_float(item.get("away"))
                    if home is None or away is None:
                        return None
                    return float(home), float(away)
    return None


class SofaScoreClient:
    def __init__(
        self,
        cache: Cache,
        min_interval: float = 1.0,
        max_retries: int = 4,
        timeout: float = 25.0,
        use_cffi: bool = True,
    ) -> None:
        self.cache = cache
        self.min_interval = min_interval
        self.max_retries = max_retries
        self.timeout = timeout
        self.use_cffi = use_cffi and HAVE_CFFI
        self.request_count = 0
        self._lock = threading.Lock()
        self._last_request = 0.0
        self._local = threading.local()
        if self.use_cffi:
            # curl_cffi özü Chrome-un User-Agent-ini qoyur; əlavə UA yazmırıq
            self._headers = {
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "en-US,en;q=0.9",
                "Referer": "https://www.sofascore.com/",
            }
        else:
            self._headers = {
                "User-Agent": BROWSER_UA,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "en-US,en;q=0.9",
                "Referer": "https://www.sofascore.com/",
                "Origin": "https://www.sofascore.com",
            }

    # ---- aşağı səviyyə ------------------------------------------------------

    def _session(self):
        # Sessiyalar thread-safe deyil — hər thread üçün ayrıca saxlayırıq
        sess = getattr(self._local, "session", None)
        if sess is None:
            if self.use_cffi:
                sess = _cffi_requests.Session(impersonate="chrome")
            else:
                sess = _requests.Session()
            self._local.session = sess
        return sess

    def _throttle(self) -> None:
        """Bütün thread-lər üçün ümumi sürət limiti: sorğular arası min_interval (+ kiçik təsadüfi əlavə)."""
        with self._lock:
            now = time.monotonic()
            interval = self.min_interval * random.uniform(1.0, 1.4)
            wait = self._last_request + interval - now
            if wait > 0:
                time.sleep(wait)
            self._last_request = time.monotonic()
            self.request_count += 1

    @staticmethod
    def _backoff(attempt: int, status: int = 0) -> None:
        if status == 429:   # sürət limiti — 30 san-dan başlayıb ikiqat artır
            delay = 30.0 * (2 ** attempt)
        else:
            delay = (2 ** attempt) + random.uniform(0.2, 1.2)
        time.sleep(min(120.0, delay))

    def _request(self, path: str) -> Any:
        last_err: Optional[Exception] = None
        for attempt in range(self.max_retries):
            url = BASE_URLS[attempt % len(BASE_URLS)] + path
            self._throttle()
            try:
                resp = self._session().get(url, headers=self._headers, timeout=self.timeout)
            except Exception as exc:  # şəbəkə xətası
                last_err = exc
                log.warning("Şəbəkə xətası %s: %s (cəhd %d/%d)", url, exc, attempt + 1, self.max_retries)
                self._backoff(attempt)
                continue

            status = getattr(resp, "status_code", 0)
            if status == 200:
                try:
                    return resp.json()
                except ValueError as exc:
                    last_err = exc
                    log.warning("JSON oxunmadı %s (cəhd %d/%d)", url, attempt + 1, self.max_retries)
                    self._backoff(attempt)
                    continue
            if status == 404:
                raise NotFoundError(path)

            last_err = SofaScoreError(f"HTTP {status}: {url}")
            log.warning("%s (cəhd %d/%d)", last_err, attempt + 1, self.max_retries)
            self._backoff(attempt, status)
        raise SofaScoreError(f"{path} alınmadı: {last_err}")

    def _get_cached(self, path: str, ttl: float) -> Any:
        hit = self.cache.get(path)
        if hit is not None:
            return hit
        data = self._request(path)
        self.cache.set(path, data, ttl)
        return data

    # ---- yüksək səviyyə -----------------------------------------------------

    def scheduled_events(self, date_str: str) -> list[dict]:
        """Verilən tarixin (YYYY-MM-DD) bütün futbol oyunları — id-yə görə təkrarsız."""
        events: dict[int, dict] = {}
        for suffix in ("", "/inverse"):
            try:
                data = self._get_cached(
                    f"/sport/football/scheduled-events/{date_str}{suffix}", TTL_SCHEDULE
                )
            except NotFoundError:
                continue
            for ev in data.get("events") or []:
                ev_id = ev.get("id")
                if ev_id is not None:
                    events[ev_id] = ev
        return list(events.values())

    def team_last_events(self, team_id: int, min_count: int = 2, max_pages: int = 4) -> list[dict]:
        """Komandanın BİTMİŞ son oyunları — ən yenisi birinci. min_count-a çatana qədər növbəti səhifələr də çəkilir."""
        finished: dict[int, dict] = {}
        for page in range(max_pages):
            data = self._get_cached(f"/team/{team_id}/events/last/{page}", TTL_TEAM)
            for ev in data.get("events") or []:
                if (ev.get("status") or {}).get("type") == "finished" and ev.get("id") is not None:
                    finished[ev["id"]] = ev
            if len(finished) >= min_count or not data.get("hasNextPage"):
                break
        events = sorted(finished.values(), key=lambda ev: ev.get("startTimestamp") or 0, reverse=True)
        return events

    def h2h_last(self, home_id: int, away_id: int, limit: int = 5, event_id: Optional[int] = None) -> list[dict]:
        """Qarşılıqlı son oyunlar — SofaScore-da gələcək oyunun id-si üzərindən alınır."""
        if event_id is None:
            return []
        try:
            data = self._get_cached(f"/event/{event_id}/h2h/events", TTL_H2H)
        except NotFoundError:
            return []
        ids = {home_id, away_id}
        events = [
            ev for ev in data.get("events") or []
            if (ev.get("status") or {}).get("type") == "finished"
            and {(ev.get("homeTeam") or {}).get("id"), (ev.get("awayTeam") or {}).get("id")} == ids
        ]
        events.sort(key=lambda ev: ev.get("startTimestamp") or 0, reverse=True)
        return events[:limit]

    def match_odds(self, event_id: int, bookmakers=None) -> Optional[Odds]:
        """1X2 əmsalları (SofaScore-un standart provayderi); yoxdursa None."""
        try:
            data = self._get_cached(f"/event/{event_id}/odds/1/all", TTL_ODDS)
        except NotFoundError:
            return None
        for market in data.get("markets") or []:
            if str(market.get("marketName", "")).lower() not in ("full time", "full-time", "1x2"):
                continue
            vals = {}
            for ch in market.get("choices") or []:
                vals[str(ch.get("name", "")).strip()] = to_decimal(ch.get("fractionalValue") or ch.get("decimalValue"))
            home, away = vals.get("1"), vals.get("2")
            if home and away:
                return Odds(home=home, draw=vals.get("X"), away=away, bookmaker="SofaScore")
        return None

    def event_statistics(self, event_id: int) -> Optional[dict]:
        """Oyun statistikası; yoxdursa None (404 da keşlənir ki, təkrar soruşulmasın)."""
        path = f"/event/{event_id}/statistics"
        hit = self.cache.get(path)
        if hit is not None:
            return None if hit == _NONE_MARKER else hit
        try:
            data = self._request(path)
        except NotFoundError:
            self.cache.set(path, _NONE_MARKER, TTL_STATS)
            return None
        self.cache.set(path, data, TTL_STATS)
        return data

    def event_xg(self, event_id: int) -> Optional[tuple[float, float]]:
        """(ev sahibi xG, qonaq xG) — məlumat yoxdursa None."""
        stats = self.event_statistics(event_id)
        if not stats:
            return None
        return parse_xg(stats)

    def event_cards(self, event_id: int) -> Optional[tuple[int, int]]:
        """(ev sahibinin sarı vərəqəsi, qonağın sarı vərəqəsi) — yoxdursa None."""
        stats = self.event_statistics(event_id)
        if not stats:
            return None
        for period in stats.get("statistics") or []:
            if period.get("period") not in (None, "ALL"):
                continue
            for group in period.get("groups") or []:
                for item in group.get("statisticsItems") or []:
                    key = str(item.get("key") or "").lower()
                    name = str(item.get("name") or "").lower()
                    if key == "yellowcards" or name == "yellow cards":
                        h = item.get("homeValue") if item.get("homeValue") is not None else _to_float(item.get("home"))
                        a = item.get("awayValue") if item.get("awayValue") is not None else _to_float(item.get("away"))
                        if h is None or a is None:
                            return None
                        return int(h), int(a)
        return None

    def event_incidents(self, event_id: int) -> Optional[list]:
        """Oyun hadisələri (kartlar, qollar, penaltilər); yoxdursa None."""
        path = f"/event/{event_id}/incidents"
        hit = self.cache.get(path)
        if hit is not None:
            return None if hit == _NONE_MARKER else hit.get("incidents")
        try:
            data = self._request(path)
        except NotFoundError:
            self.cache.set(path, _NONE_MARKER, TTL_STATS)
            return None
        self.cache.set(path, data, TTL_STATS)
        return (data or {}).get("incidents")

    def event_discipline(self, event_id: int) -> dict:
        """{"red": (ev, qonaq) | None, "pen": (ev, qonaq) | None} — qırmızı vərəqə və penalti (vurulan + vurulmayan)."""
        incidents = self.event_incidents(event_id)
        if not incidents:
            return {"red": None, "pen": None, "var": None}
        red, pen, var = [0, 0], [0, 0], [0, 0]
        for inc in incidents:
            if not isinstance(inc, dict):
                continue
            idx = 0 if inc.get("isHome") else 1
            itype = str(inc.get("incidentType") or "").lower()
            iclass = str(inc.get("incidentClass") or "").lower()
            if itype == "card" and iclass in ("red", "yellowred"):
                red[idx] += 1
            elif itype == "goal" and str(inc.get("from") or "").lower() == "penalty":
                pen[idx] += 1
            elif itype == "ingamepenalty":                      # vurulmayan penalti
                pen[idx] += 1
            elif itype == "vardecision":                        # VAR baxışı
                var[idx] += 1
        return {"red": (red[0], red[1]), "pen": (pen[0], pen[1]), "var": (var[0], var[1])}

    def standings_points(self, league_id, season, home_id: int, away_id: int, event: Optional[dict] = None) -> Optional[dict]:
        """Eyni cədvəldəki xal: {"home": (xal, yer), "away": (xal, yer), "group": ad}; yoxdursa None."""
        ut_id = league_id
        season_id = season
        if event:
            ut_id = ut_id or ((event.get("tournament") or {}).get("uniqueTournament") or {}).get("id")
            season_id = season_id or (event.get("season") or {}).get("id")
        if ut_id is None or season_id is None:
            return None
        try:
            data = self._get_cached(f"/unique-tournament/{ut_id}/season/{season_id}/standings/total", TTL_STANDINGS)
        except NotFoundError:
            return None
        for table in data.get("standings") or []:
            rows = {}
            for row in table.get("rows") or []:
                tid = (row.get("team") or {}).get("id")
                if tid is not None:
                    rows[tid] = (row.get("points"), row.get("position"))
            h, a = rows.get(home_id), rows.get(away_id)
            if h and a and h[0] is not None and a[0] is not None:
                return {"home": (int(h[0]), h[1]), "away": (int(a[0]), a[1]), "group": table.get("name") or ""}
        return None


# ---- əl ilə yoxlama -----------------------------------------------------------

def _cli(argv: list[str]) -> None:
    import json

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    client = SofaScoreClient(Cache(":memory:"))
    cmd = argv[1] if len(argv) > 1 else ""
    arg = argv[2] if len(argv) > 2 else ""
    print(f"curl_cffi: {'var' if HAVE_CFFI else 'yoxdur (adi requests)'}")

    if cmd == "gun" and arg:
        events = client.scheduled_events(arg)
        print(f"{arg}: {len(events)} oyun")
        if events:
            ev = events[0]
            print("Nümunə oyunun açarları:", sorted(ev.keys()))
            print(json.dumps(ev, indent=2, ensure_ascii=False)[:2500])
    elif cmd == "komanda" and arg:
        for ev in client.team_last_events(int(arg))[:6]:
            hs = (ev.get("homeScore") or {}).get("current")
            as_ = (ev.get("awayScore") or {}).get("current")
            print(
                ev.get("id"),
                time.strftime("%Y-%m-%d", time.gmtime(ev.get("startTimestamp") or 0)),
                f"{ev['homeTeam']['name']} {hs}:{as_} {ev['awayTeam']['name']}",
                "| hasXg =", ev.get("hasXg"),
            )
    elif cmd == "xg" and arg:
        print("xG (ev sahibi, qonaq):", client.event_xg(int(arg)))
    else:
        print("İstifadə: python sofascore.py gun YYYY-MM-DD | komanda TEAM_ID | xg EVENT_ID")


if __name__ == "__main__":
    _cli(sys.argv)
