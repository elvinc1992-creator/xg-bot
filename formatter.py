"""Analiz nəticəsinin Telegram (HTML parse mode) mesajına çevrilməsi."""
from __future__ import annotations

import html
from datetime import date
from typing import Optional

from analyzer import AnalysisResult, PastMatch, StreakCheck, TeamCheck, btts_no

AZ_DAYS = ["Bazar ertəsi", "Çərşənbə axşamı", "Çərşənbə", "Cümə axşamı", "Cümə", "Şənbə", "Bazar"]
TG_LIMIT = 4000  # Telegram limiti 4096 simvoldur, ehtiyat saxlayırıq


def esc(text: object) -> str:
    return html.escape(str(text), quote=False)


def fmt_num(x: float) -> str:
    """1.0 -> '1.0', 1.25 -> '1.25', 1.5 -> '1.5'."""
    s = f"{x:.2f}".rstrip("0")
    return s + "0" if s.endswith(".") else s


def _score(p: PastMatch) -> str:
    h = "?" if p.home_goals is None else p.home_goals
    a = "?" if p.away_goals is None else p.away_goals
    return f"{h}:{a}"


def _team_block(f: TeamCheck) -> list[str]:
    lines = [
        f"   🎯 <b>{esc(f.team_name)}</b> — son {len(f.last_matches)} oyunda qolsuz, "
        f"son oyunda xG <b>{f.last_xg:.2f}</b>"
    ]
    for p in f.last_matches:
        xg = f"  ·  xG {p.xg_for:.2f}" if p.xg_for is not None else ""
        lines.append(f"      • {p.start:%d.%m}  {esc(p.home)} {_score(p)} {esc(p.away)}{xg}")
    return lines


def format_result(res: AnalysisResult) -> str:
    dates_txt = ", ".join(f"{d:%d.%m} {AZ_DAYS[d.weekday()]}" for d in res.dates)
    flagged_ids = {f.team_id for m in res.matches for f in m.flags}
    lines = [
        f"📊 <b>xG analizi</b> — {dates_txt}",
        f"Meyar: son {res.scoreless_matches} oyunda 0 qol  +  son oyunda xG &gt; {fmt_num(res.xg_threshold)}",
        f"Yoxlanıldı: {res.events_checked} oyun, {res.teams_checked} komanda · "
        f"qolsuz: {res.scoreless_teams} · uyğun: <b>{len(flagged_ids)}</b>",
    ]
    if res.no_xg_teams:
        lines.append(f"ℹ️ {res.no_xg_teams} qolsuz komandanın son oyunu üçün xG məlumatı yoxdur")
    if res.errors:
        lines.append(f"⚠️ {res.errors} komanda xəta səbəbindən yoxlanıla bilmədi")

    if not res.matches:
        lines += ["", "Meyara uyğun komanda tapılmadı."]
    else:
        cur_date: Optional[date] = None
        cur_league: Optional[str] = None
        for m in res.matches:
            d = m.start.date()
            if d != cur_date:
                cur_date, cur_league = d, None
                lines += ["", f"📅 <b>{AZ_DAYS[d.weekday()]}, {d:%d.%m.%Y}</b>"]
            league = f"{m.country} · {m.tournament}" if m.country else m.tournament
            if league != cur_league:
                cur_league = league
                lines += ["", f"🏆 <i>{esc(league)}</i>"]
            ids = {f.team_id for f in m.flags}
            home = f"<b>{esc(m.home_name)}</b>" if m.home_id in ids else esc(m.home_name)
            away = f"<b>{esc(m.away_name)}</b>" if m.away_id in ids else esc(m.away_name)
            lines.append(f"⚽ {m.start:%H:%M}  {home} — {away}")
            for f in m.flags:
                lines += _team_block(f)

    lines += ["", f"⏱ {res.duration_sec:.0f} san · {res.requests_made} sorğu"]
    return "\n".join(lines)


def _streak_block(c: StreakCheck) -> list[str]:
    prev = f", əvvəl {c.previous_at_max} dəfə" if c.previous_at_max else ", ilk dəfə"
    lines = [
        f"   🔁 <b>{esc(c.team_name)}</b> — {c.current} oyun ardıcıl qol-qol yox "
        f"(son {c.evaluated} oyunda maksimum {c.longest}{prev})"
    ]
    for p in c.matches[:c.current]:
        mark = "✖" if btts_no(p) else "✔"
        lines.append(f"      • {p.start:%d.%m}  {esc(p.home)} {_score(p)} {esc(p.away)}  {mark}")
    return lines


def format_streak(res: AnalysisResult) -> str:
    dates_txt = ", ".join(f"{d:%d.%m} {AZ_DAYS[d.weekday()]}" for d in res.dates)
    flagged_ids = {c.team_id for m in res.streak_matches for c in m.streak_flags}
    lines = [
        f"🔁 <b>Seriya analizi (qol-qol yox)</b> — {dates_txt}",
        f"Meyar: son ≥{res.streak_min} oyun ardıcıl qol-qol olmayıb və bu seriya komandanın "
        f"son {res.streak_lookback} oyundakı maksimumuna bərabərdir",
        f"Yoxlanıldı: {res.events_checked} oyun, {res.streak_teams_evaluated} komanda · uyğun: <b>{len(flagged_ids)}</b>",
    ]
    if res.streak_errors:
        lines.append(f"⚠️ {res.streak_errors} komanda xəta səbəbindən yoxlanıla bilmədi")

    if not res.streak_matches:
        lines += ["", "Meyara uyğun komanda tapılmadı."]
    else:
        cur_date: Optional[date] = None
        cur_league: Optional[str] = None
        for m in res.streak_matches:
            d = m.start.date()
            if d != cur_date:
                cur_date, cur_league = d, None
                lines += ["", f"📅 <b>{AZ_DAYS[d.weekday()]}, {d:%d.%m.%Y}</b>"]
            league = f"{m.country} · {m.tournament}" if m.country else m.tournament
            if league != cur_league:
                cur_league = league
                lines += ["", f"🏆 <i>{esc(league)}</i>"]
            ids = {c.team_id for c in m.streak_flags}
            home = f"<b>{esc(m.home_name)}</b>" if m.home_id in ids else esc(m.home_name)
            away = f"<b>{esc(m.away_name)}</b>" if m.away_id in ids else esc(m.away_name)
            lines.append(f"⚽ {m.start:%H:%M}  {home} — {away}")
            for c in m.streak_flags:
                lines += _streak_block(c)
    return "\n".join(lines)


def format_reports(res: AnalysisResult) -> list[str]:
    """Aktiv ekranların hesabatları — hər biri ayrıca Telegram mesajı (lazım olsa bölünür)."""
    reports: list[str] = []
    if res.screen_xg:
        reports.append(format_result(res))
    if res.screen_streak:
        reports.append(format_streak(res))
    return reports


def split_message(text: str, limit: int = TG_LIMIT) -> list[str]:
    """Uzun mətni sətir sərhədlərindən Telegram limitinə uyğun hissələrə bölür."""
    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit and current:
            chunks.append(current)
            current = line
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks
