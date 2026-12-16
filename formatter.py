"""Analiz nəticəsinin Telegram (HTML parse mode) mesajına çevrilməsi."""
from __future__ import annotations

import html
from datetime import date
from typing import Optional

from analyzer import (AnalysisResult, BttsCheck, GgCheck, HbCheck, HtCheck, O25Check, O35Check, PastMatch, PrCheck,
                      StreakCheck, TbCheck, TeamCheck, UsCheck, UsTeam, VarCheck, YcCheck, btts_no, disc_count, ht_btts,
                      o35_need, parse_ht_rules, streak_flags, streak_metric_label, yellow_count)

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


def _dates_range(res: AnalysisResult) -> str:
    if len(res.dates) <= 3:
        return ", ".join(f"{d:%d.%m} {AZ_DAYS[d.weekday()]}" for d in res.dates)
    a, b = res.dates[0], res.dates[-1]
    return f"{a:%d.%m} {AZ_DAYS[a.weekday()]} – {b:%d.%m} {AZ_DAYS[b.weekday()]}"


def _btts_mark(p: PastMatch) -> str:
    v = btts_no(p)
    return "?" if v is None else ("✖" if v else "✔")


def _match_line(p: PastMatch, mark: bool = False, with_year: bool = False) -> str:
    tail = f"  {_btts_mark(p)}" if mark else ""
    when = f"{p.start:%d.%m.%Y}" if with_year else f"{p.start:%d.%m}"
    return f"      • {when}  {esc(p.home)} {_score(p)} {esc(p.away)}{tail}"


def _cond_text(scoreless: int, no_btts: int, lost: int, max_odds: float, min_xg: float = 0,
               lost_of: int = 0, lost_min: int = 0) -> str:
    parts = []
    if scoreless:
        parts.append(f"son {scoreless} oyunda qolsuz")
    if no_btts:
        parts.append(f"son {no_btts} oyunda qol-qol yox")
    if lost:
        parts.append(f"son {lost} oyunda məğlub")
    if lost_of and lost_min:
        parts.append(f"son {lost_of} oyunun ən azı {lost_min}-sində məğlub")
    if max_odds > 0:
        parts.append(f"qələbə əmsalı &lt; {fmt_num(max_odds)}")
    if min_xg > 0:
        parts.append(f"son oyunda xG &gt; {fmt_num(min_xg)}")
    return ", ".join(parts) or "şərt yoxdur"


def _btts_block(m, c: BttsCheck, s) -> list[str]:
    o = c.odds
    home_odds = f", əmsal <b>{o.home:.2f}</b>" if o else ""
    away_odds = f", əmsal <b>{o.away:.2f}</b>" if o else ""
    if c.home_matches and c.home_matches[0].xg_for is not None:
        home_odds += f", son oyunda xG <b>{c.home_matches[0].xg_for:.2f}</b>"
    if c.away_matches and c.away_matches[0].xg_for is not None:
        away_odds += f", son oyunda xG <b>{c.away_matches[0].xg_for:.2f}</b>"
    n_home = max(s.btts_home_scoreless, s.btts_home_no_btts, s.btts_home_lost, s.btts_home_lost_of, 1)
    n_away = max(s.btts_away_scoreless, s.btts_away_no_btts, s.btts_away_lost, s.btts_away_lost_of, 1)
    lines = [f"   🏠 <b>{esc(m.home_name)}</b>: "
             f"{_cond_text(s.btts_home_scoreless, s.btts_home_no_btts, s.btts_home_lost, 0, 0, s.btts_home_lost_of, s.btts_home_lost_min)}{home_odds}"]
    lines += [_match_line(p, mark=bool(s.btts_home_no_btts)) for p in c.home_matches[:n_home]]
    lines.append(f"   🚌 <b>{esc(m.away_name)}</b>: "
                 f"{_cond_text(s.btts_away_scoreless, s.btts_away_no_btts, s.btts_away_lost, 0, 0, s.btts_away_lost_of, s.btts_away_lost_min)}{away_odds}")
    lines += [_match_line(p, mark=bool(s.btts_away_no_btts)) for p in c.away_matches[:n_away]]
    if o:
        draw = f"  X {o.draw:.2f}" if o.draw else ""
        lines.append(f"   💰 1 {o.home:.2f}{draw}  2 {o.away:.2f}  ({esc(o.bookmaker)})")
    lines.append(f"   🔄 Qarşılıqlı son {len(c.h2h)} oyun: <b>{c.h2h_btts}</b> dəfə qol-qol")
    lines += [_match_line(p, mark=True, with_year=True) for p in c.h2h]   # qarşılıqlı oyunlar illərə yayılır
    return lines


def format_btts(res: AnalysisResult, settings=None) -> str:
    from config import Settings
    s = settings or Settings()
    lines = [
        f"🎯 <b>BTTS nəticələri</b> — {_dates_range(res)}",
        f"Meyar: ev sahibi {_cond_text(s.btts_home_scoreless, s.btts_home_no_btts, s.btts_home_lost, s.btts_home_max_odds, s.btts_home_min_xg, s.btts_home_lost_of, s.btts_home_lost_min)} · "
        f"qonaq {_cond_text(s.btts_away_scoreless, s.btts_away_no_btts, s.btts_away_lost, s.btts_away_max_odds, s.btts_away_min_xg, s.btts_away_lost_of, s.btts_away_lost_min)} · "
        f"aralarındakı son {s.btts_h2h_last} oyunun ən azı {s.btts_h2h_min}-si qol-qol",
        f"Yoxlanıldı: {res.events_checked} oyun · forma şərtini keçən: {res.btts_candidates} · "
        f"uyğun: <b>{len(res.btts_matches)}</b>",
    ]
    if res.btts_odds_missing:
        lines.append(f"ℹ️ {res.btts_odds_missing} oyunda forma şərti keçib, amma əmsal tapılmayıb")
    if res.btts_xg_missing:
        lines.append(f"ℹ️ {res.btts_xg_missing} oyunda son oyunun xG məlumatı tapılmayıb")
    if res.btts_errors:
        lines.append(f"⚠️ {res.btts_errors} oyun xəta səbəbindən yoxlanıla bilmədi")

    if not res.btts_matches:
        lines += ["", "Meyara uyğun oyun tapılmadı."]
    else:
        cur_date: Optional[date] = None
        cur_league: Optional[str] = None
        for m in res.btts_matches:
            d = m.start.date()
            if d != cur_date:
                cur_date, cur_league = d, None
                lines += ["", f"📅 <b>{AZ_DAYS[d.weekday()]}, {d:%d.%m.%Y}</b>"]
            league = f"{m.country} · {m.tournament}" if m.country else m.tournament
            if league != cur_league:
                cur_league = league
                lines += ["", f"🏆 <i>{esc(league)}</i>"]
            lines.append(f"⚽ {m.start:%H:%M}  <b>{esc(m.home_name)}</b> — <b>{esc(m.away_name)}</b>")
            lines += _btts_block(m, m.btts, s)
    return "\n".join(lines)


def _ht_text(p: PastMatch) -> str:
    """(HT 1-ci hissə hesabı)."""
    if p.home_ht is None or p.away_ht is None:
        return "(HT ?)"
    return f"(HT {p.home_ht}:{p.away_ht})"


def _ht_line(p: PastMatch, mark_ht: bool = True, mark_over15: bool = False, with_year: bool = False,
             show_ht: bool = True) -> str:
    when = f"{p.start:%d.%m.%Y}" if with_year else f"{p.start:%d.%m}"
    marks = ""
    if mark_ht:
        marks += "  " + ("?" if p.ht_total is None else ("HT✖" if p.ht_total == 0 else "HT✔"))
    if mark_over15:
        marks += "  " + ("?" if p.total_goals is None else ("1.5✔" if p.total_goals >= 2 else "1.5✖"))
    ht = f" {_ht_text(p)}" if show_ht else ""
    return f"      • {when}  {esc(p.home)} {_score(p)} {esc(p.away)}{ht}{marks}"


def _rule_text(rule) -> str:
    n, k = rule
    parts = []
    if n:
        parts.append(f"ev sahibi son {n} oyunda 1-ci hissə 0.5 alt")
    if k:
        parts.append(f"qonaq son {k} oyunda 1-ci hissə 0.5 alt")
    return " və ".join(parts)


def _extra_text(s) -> str:
    parts = []
    if s.ht_home_under15:
        parts.append(f"ev sahibi son {s.ht_home_under15} oyunda 1.5 alt")
    if s.ht_away_under15:
        parts.append(f"qonaq son {s.ht_away_under15} oyunda 1.5 alt")
    return ", ".join(parts)


def _ht_block(m, c: HtCheck, s) -> list[str]:
    n, k = c.rule or (0, 0)
    form = _rule_text(c.rule) if c.rule else ""
    extra = _extra_text(s)
    lines = [f"   ✅ Forma: {form}{' · ' if form and extra else ''}{extra}"]
    n_show, k_show = max(n, s.ht_home_under15), max(k, s.ht_away_under15)
    if n_show:
        lines.append(f"   🏠 <b>{esc(m.home_name)}</b>:")
        lines += [_ht_line(p, mark_ht=bool(n), mark_over15=bool(s.ht_home_under15)) for p in c.home_matches[:n_show]]
    if k_show:
        lines.append(f"   🚌 <b>{esc(m.away_name)}</b>:")
        lines += [_ht_line(p, mark_ht=bool(k), mark_over15=bool(s.ht_away_under15)) for p in c.away_matches[:k_show]]
    last = ""
    if s.ht_h2h_last_ht_over and c.h2h:
        last = f", son oyunun 1-ci hissəsi {'0.5 üst ✔' if c.last_h2h_ht_over else '0.5 alt ✖'}"
    lines.append(f"   🔄 Qarşılıqlı son {len(c.h2h)} oyun: <b>{c.h2h_over15}</b> dəfə 1.5 üst{last}")
    lines += [_ht_line(p, mark_ht=True, mark_over15=True, with_year=True) for p in c.h2h]
    return lines


def format_ht(res: AnalysisResult, settings=None) -> str:
    from config import Settings
    s = settings or Settings()
    rules = parse_ht_rules(s.ht_form_rules)
    rules_txt = " / ".join(_rule_text(r) for r in rules)
    if len(rules) > 1:
        rules_txt = f"(biri kifayətdir) {rules_txt}"
    extra = _extra_text(s)
    extra_txt = f" · {extra}" if extra else ""
    last_txt = " · son qarşılıqlı oyunun 1-ci hissəsi 0.5 üst" if s.ht_h2h_last_ht_over else ""
    lines = [
        f"⏱ <b>HT 0.5+ nəticələri</b> — {_dates_range(res)}",
        f"Meyar: {rules_txt}{extra_txt} · aralarındakı son {s.ht_h2h_last} oyunun ən azı "
        f"{s.ht_h2h_over15_min}-ü 1.5 üst{last_txt}",
        f"Yoxlanıldı: {res.events_checked} oyun · forma şərtini keçən: {res.ht_candidates} · "
        f"uyğun: <b>{len(res.ht_matches)}</b>",
    ]
    if res.ht_missing:
        lines.append(f"ℹ️ {res.ht_missing} oyunda 1-ci hissə hesabı tam tapılmadı")
    if res.ht_errors:
        lines.append(f"⚠️ {res.ht_errors} oyun xəta səbəbindən yoxlanıla bilmədi")

    if not res.ht_matches:
        lines += ["", "Meyara uyğun oyun tapılmadı."]
    else:
        cur_date: Optional[date] = None
        cur_league: Optional[str] = None
        for m in res.ht_matches:
            d = m.start.date()
            if d != cur_date:
                cur_date, cur_league = d, None
                lines += ["", f"📅 <b>{AZ_DAYS[d.weekday()]}, {d:%d.%m.%Y}</b>"]
            league = f"{m.country} · {m.tournament}" if m.country else m.tournament
            if league != cur_league:
                cur_league = league
                lines += ["", f"🏆 <i>{esc(league)}</i>"]
            lines.append(f"⚽ {m.start:%H:%M}  <b>{esc(m.home_name)}</b> — <b>{esc(m.away_name)}</b>")
            lines += _ht_block(m, m.ht, s)
    return "\n".join(lines)


def _goals_mark(p: PastMatch) -> str:
    t = p.total_goals
    if t is None:
        return "?"
    if t >= 4:
        return "3.5✔"
    if t == 3:
        return "2.5✔"
    return "2.5✖"


def _o25_line(p: PastMatch, with_year: bool = False) -> str:
    when = f"{p.start:%d.%m.%Y}" if with_year else f"{p.start:%d.%m}"
    return f"      • {when}  {esc(p.home)} {_score(p)} {esc(p.away)}  {_goals_mark(p)}"


def _o25_block(m, c: O25Check, s) -> list[str]:
    n = c.under_streak
    k = s.o25_home_over_before
    lines = [f"   🏠 <b>{esc(m.home_name)}</b>: son {n} oyun 2.5 alt, ondan əvvəlki {k} oyun 2.5 üst"]
    lines += [_o25_line(p) for p in c.home_matches[:n + k]]
    away_cond = _cond_text(s.o25_away_scoreless, 0, s.o25_away_lost, 0)
    lines.append(f"   🚌 <b>{esc(m.away_name)}</b>: {away_cond}")
    lines += [_match_line(p) for p in c.away_matches[:max(s.o25_away_scoreless, s.o25_away_lost, 1)]]
    lines.append(f"   🔄 Qarşılıqlı son {len(c.h2h)} oyun: <b>{c.h2h_over25}</b> dəfə 2.5 üst, <b>{c.h2h_over35}</b> dəfə 3.5 üst")
    lines += [_o25_line(p, with_year=True) for p in c.h2h]
    return lines


def format_o25(res: AnalysisResult, settings=None) -> str:
    from config import Settings
    s = settings or Settings()
    lines = [
        f"📈 <b>Over 2.5 nəticələri</b> — {_dates_range(res)}",
        f"Meyar: ev sahibi son {s.o25_home_under_min}–{s.o25_home_under_max} oyun 2.5 alt və seriyadan əvvəlki "
        f"{s.o25_home_over_before} oyun 2.5 üst · qonaq {_cond_text(s.o25_away_scoreless, 0, s.o25_away_lost, 0)} · "
        f"aralarındakı son {s.o25_h2h_last} oyunun ən azı {s.o25_h2h_over25_min}-i 2.5 üst və ən azı "
        f"{s.o25_h2h_over35_min}-i 3.5 üst",
        f"Yoxlanıldı: {res.events_checked} oyun · forma şərtini keçən: {res.o25_candidates} · "
        f"uyğun: <b>{len(res.o25_matches)}</b>",
    ]
    if res.o25_errors:
        lines.append(f"⚠️ {res.o25_errors} oyun xəta səbəbindən yoxlanıla bilmədi")

    if not res.o25_matches:
        lines += ["", "Meyara uyğun oyun tapılmadı."]
    else:
        cur_date: Optional[date] = None
        cur_league: Optional[str] = None
        for m in res.o25_matches:
            d = m.start.date()
            if d != cur_date:
                cur_date, cur_league = d, None
                lines += ["", f"📅 <b>{AZ_DAYS[d.weekday()]}, {d:%d.%m.%Y}</b>"]
            league = f"{m.country} · {m.tournament}" if m.country else m.tournament
            if league != cur_league:
                cur_league = league
                lines += ["", f"🏆 <i>{esc(league)}</i>"]
            lines.append(f"⚽ {m.start:%H:%M}  <b>{esc(m.home_name)}</b> — <b>{esc(m.away_name)}</b>")
            lines += _o25_block(m, m.o25, s)
    return "\n".join(lines)


def poss(n: int) -> str:
    """Rəqəmə mənsubiyyət şəkilçisi: 1-i, 2-si, 3-ü, 4-ü, 5-i, 6-sı, 7-si, 8-i, 9-u, 10-u, 20-si, 30-u ..."""
    units = {1: "i", 2: "si", 3: "ü", 4: "ü", 5: "i", 6: "sı", 7: "si", 8: "i", 9: "u"}
    tens = {10: "u", 20: "si", 30: "u", 40: "ı", 50: "si", 60: "ı", 70: "i", 80: "i", 90: "ı"}
    n = abs(int(n))
    if n % 10:
        return f"{n}-{units[n % 10]}"
    if n % 100 in tens:
        return f"{n}-{tens[n % 100]}"
    return f"{n}-ü" if n % 1000 == 0 and n else f"{n}-ü"   # yüz-ü, min-i (nadir hal)


def o35_home_text(s, c: Optional[O35Check] = None) -> str:
    """Ev sahibinin aktiv şərtləri (0 = şərt yoxdur); c verilsə saylar da göstərilir."""
    parts = []
    if s.o35_home_scoreless:
        parts.append(f"son {s.o35_home_scoreless} oyunda qolsuz")
    if s.o35_home_under25:
        parts.append(f"son {s.o35_home_under25} oyun 2.5 alt")
    if s.o35_home_under35:
        parts.append(f"son {s.o35_home_under35} oyun 3.5 alt")
    if s.o35_home_over25_of and s.o35_home_over25_min:
        parts.append(f"son {s.o35_home_over25_of} oyunda <b>{c.home_over25_count}</b> dəfə 2.5 üst" if c
                     else f"son {s.o35_home_over25_of} oyunun ən azı {poss(s.o35_home_over25_min)} 2.5 üst")
    if s.o35_home_over35_of and s.o35_home_over35_min:
        parts.append(f"son {s.o35_home_over35_of} oyunda <b>{c.home_over35_count}</b> dəfə 3.5 üst" if c
                     else f"son {s.o35_home_over35_of} oyunun ən azı {poss(s.o35_home_over35_min)} 3.5 üst")
    return ", ".join(parts) or "şərt yoxdur"


def o35_away_text(s, c: Optional[O35Check] = None) -> str:
    parts = []
    if s.o35_away_lost:
        parts.append(f"son {s.o35_away_lost} oyunda məğlub")
    if s.o35_away_max_goals >= 0:
        parts.append(f"son oyunda ≤{s.o35_away_max_goals} qol")
    if s.o35_away_under25:
        parts.append(f"son {s.o35_away_under25} oyun 2.5 alt")
    if s.o35_away_under35:
        parts.append(f"son {s.o35_away_under35} oyun 3.5 alt")
    if s.o35_away_over35_of and s.o35_away_over35_min:
        parts.append(f"son {s.o35_away_over35_of} oyunda <b>{c.away_over35_count}</b> dəfə 3.5 üst" if c
                     else f"son {s.o35_away_over35_of} oyunun ən azı {poss(s.o35_away_over35_min)} 3.5 üst")
    return ", ".join(parts) or "şərt yoxdur"


def _o35_line(p: PastMatch, pos: int, side: str, s) -> str:
    marks = [_goals_mark(p)]
    if side == "home" and pos <= s.o35_home_scoreless:
        marks.append("?" if p.goals_for is None else ("qolsuz ✔" if p.goals_for == 0 else "qolsuz ✖"))
    if side == "away":
        if pos <= s.o35_away_lost:
            marks.append("?" if p.lost is None else ("məğlub ✔" if p.lost else "məğlub ✖"))
        if pos == 1 and s.o35_away_max_goals >= 0:
            marks.append("?" if p.goals_for is None else
                         (f"≤{s.o35_away_max_goals} qol ✔" if p.goals_for <= s.o35_away_max_goals else f"≤{s.o35_away_max_goals} qol ✖"))
    return f"      • {p.start:%d.%m}  {esc(p.home)} {_score(p)} {esc(p.away)}  {' · '.join(marks)}"


def _o35_block(m, c: O35Check, s) -> list[str]:
    n_home, n_away = o35_need(s)
    lines = [f"   🏠 <b>{esc(m.home_name)}</b>: {o35_home_text(s, c)}"]
    lines += [_o35_line(p, i + 1, "home", s) for i, p in enumerate(c.home_matches[:n_home])]
    lines.append(f"   🚌 <b>{esc(m.away_name)}</b>: {o35_away_text(s, c)}")
    lines += [_o35_line(p, i + 1, "away", s) for i, p in enumerate(c.away_matches[:n_away])]
    lines.append(f"   🔄 Qarşılıqlı son {len(c.h2h)} oyun: <b>{c.h2h_over35}</b> dəfə 3.5 üst")
    lines += [_o25_line(p, with_year=True) for p in c.h2h]
    return lines


def format_o35(res: AnalysisResult, settings=None) -> str:
    from config import Settings
    s = settings or Settings()
    lines = [
        f"📊 <b>Over 3.5 nəticələri</b> — {_dates_range(res)}",
        f"Meyar: ev sahibi {o35_home_text(s)} · qonaq {o35_away_text(s)} · aralarındakı son "
        f"{s.o35_h2h_last} oyunun ən azı {poss(s.o35_h2h_over35_min)} 3.5 üst",
        f"Yoxlanıldı: {res.events_checked} oyun · forma şərtini keçən: {res.o35_candidates} · "
        f"uyğun: <b>{len(res.o35_matches)}</b>",
    ]
    if res.o35_errors:
        lines.append(f"⚠️ {res.o35_errors} oyun xəta səbəbindən yoxlanıla bilmədi")

    if not res.o35_matches:
        lines += ["", "Meyara uyğun oyun tapılmadı."]
    else:
        cur_date: Optional[date] = None
        cur_league: Optional[str] = None
        for m in res.o35_matches:
            d = m.start.date()
            if d != cur_date:
                cur_date, cur_league = d, None
                lines += ["", f"📅 <b>{AZ_DAYS[d.weekday()]}, {d:%d.%m.%Y}</b>"]
            league = f"{m.country} · {m.tournament}" if m.country else m.tournament
            if league != cur_league:
                cur_league = league
                lines += ["", f"🏆 <i>{esc(league)}</i>"]
            lines.append(f"⚽ {m.start:%H:%M}  <b>{esc(m.home_name)}</b> — <b>{esc(m.away_name)}</b>")
            lines += _o35_block(m, m.o35, s)
    return "\n".join(lines)


def _yc_line(p: PastMatch, pos: int, s) -> str:
    v = yellow_count(p, s.yc_count)
    if v is None:
        yc = "?"
    elif s.yc_count == "own":
        yc = str(v)
    else:
        yc = f"{v} ({p.yellow_home}+{p.yellow_away})"      # cəmi (ev sahibi + qonaq)
    if pos <= s.yc_under_n:
        mark = "?" if v is None else ("✔" if v <= s.yc_under_max else "✖")
        tag = f"2.5 alt {mark}"
    elif pos in s.yc_over_positions:
        mark = "?" if v is None else ("✔" if v >= s.yc_over_min else "✖")
        tag = f"3.5 üst {mark}"
    else:
        tag = ""
    return f"      • {p.start:%d.%m}  {esc(p.home)} {_score(p)} {esc(p.away)}  🟨 {yc}  {tag}".rstrip()


def yc_count_label(s) -> str:
    return "komandanın öz sarı vərəqəsi" if s.yc_count == "own" else "oyundakı cəmi sarı vərəqə"


def _rank(r) -> str:
    return f", {r}-ci" if r else ""


def _yc_block(m, c: YcCheck, s) -> list[str]:
    st = c.standings or {}
    h, a = st.get("home"), st.get("away")
    lines = []
    if h and a:
        grp = f" ({esc(st.get('group'))})" if st.get("group") else ""
        lines.append(f"   📋 Cədvəl{grp}: {esc(m.home_name)} {h[0]} xal{_rank(h[1])} · {esc(m.away_name)} {a[0]} xal{_rank(a[1])} "
                     f"→ fərq <b>{c.points_diff}</b>")
    n_show = max([s.yc_under_n] + list(s.yc_over_positions) + [1])
    pos_txt = " və ya ".join(f"{p}-cü" for p in s.yc_over_positions)
    lines.append(f"   🏠 <b>{esc(m.home_name)}</b>: son {s.yc_under_n} oyun 2.5 alt, {pos_txt} oyun 3.5 üst")
    lines += [_yc_line(p, i + 1, s) for i, p in enumerate(c.home_matches[:n_show])]
    lines.append(f"   🚌 <b>{esc(m.away_name)}</b>: son {s.yc_under_n} oyun 2.5 alt, {pos_txt} oyun 3.5 üst")
    lines += [_yc_line(p, i + 1, s) for i, p in enumerate(c.away_matches[:n_show])]
    return lines


def format_yc(res: AnalysisResult, settings=None) -> str:
    from config import Settings
    s = settings or Settings()
    pos_txt = " və ya ".join(f"{p}-cü" for p in s.yc_over_positions)
    lines = [
        f"🟨 <b>Yellow Card nəticələri</b> — {_dates_range(res)}",
        f"Meyar: hər iki komanda son {s.yc_under_n} oyunda {yc_count_label(s)} 2.5 alt (≤{s.yc_under_max}) və "
        f"{pos_txt} oyunda 3.5 üst (≥{s.yc_over_min}) · cədvəldə xal fərqi &lt; {s.yc_points_diff_max}",
        f"Yoxlanıldı: {res.events_checked} oyun · cədvəl şərtini keçən: {res.yc_candidates} · "
        f"uyğun: <b>{len(res.yc_matches)}</b>",
    ]
    if res.yc_no_table:
        lines.append(f"ℹ️ {res.yc_no_table} oyunun cədvəli yoxdur (kubok və s.) — yoxlanılmır")
    if res.yc_cards_missing:
        lines.append(f"ℹ️ {res.yc_cards_missing} oyunda sarı vərəqə statistikası tam tapılmadı")
    if res.yc_errors:
        lines.append(f"⚠️ {res.yc_errors} oyun xəta səbəbindən yoxlanıla bilmədi")

    if not res.yc_matches:
        lines += ["", "Meyara uyğun oyun tapılmadı."]
    else:
        cur_date: Optional[date] = None
        cur_league: Optional[str] = None
        for m in res.yc_matches:
            d = m.start.date()
            if d != cur_date:
                cur_date, cur_league = d, None
                lines += ["", f"📅 <b>{AZ_DAYS[d.weekday()]}, {d:%d.%m.%Y}</b>"]
            league = f"{m.country} · {m.tournament}" if m.country else m.tournament
            if league != cur_league:
                cur_league = league
                lines += ["", f"🏆 <i>{esc(league)}</i>"]
            lines.append(f"⚽ {m.start:%H:%M}  <b>{esc(m.home_name)}</b> — <b>{esc(m.away_name)}</b>")
            lines += _yc_block(m, m.yc, s)
    return "\n".join(lines)


def us_line_label(s) -> str:
    return streak_metric_label(s.streak_cfg("us"))


STREAK_ICONS = {"under": "📉", "over": "📈", "btts": "🔁", "no_btts": "🚫"}


def _streak_pattern(t: UsTeam, cfg) -> str:
    """Son oyunlar ən yenisi birinci: 🟩 = meyar ödənir, ⬜ = ödənmir, ❔ = bilinmir; '|' hazırkı seriyanın sonu."""
    cells = []
    for i, f in enumerate(streak_flags(t.matches, cfg.metric, cfg.max_goals)):
        cells.append("❔" if f is None else ("🟩" if f else "⬜"))
        if i + 1 == t.current and i + 1 < len(t.matches):
            cells.append("|")
    return " ".join(cells)


def _streak_match_tail(p: PastMatch, cfg) -> str:
    if cfg.metric in ("btts", "no_btts"):
        v = btts_no(p)
        return "?" if v is None else ("qol/qol ✔" if not v else "qol/qol yox")
    return "?" if p.total_goals is None else f"{p.total_goals} qol"


def _streak_team_lines(name: str, icon: str, t: UsTeam, cfg) -> list[str]:
    label = streak_metric_label(cfg)
    status = "✔" if t.ok else ("✖" if len(t.matches) >= cfg.min_needed else f"? ({len(t.matches)} oyun)")
    lines = [f"   {icon} <b>{esc(name)}</b> {status}: hazırkı seriya <b>{t.current}</b> oyun {label} · "
             f"əvvəlki ən uzun seriya <b>{t.prev_max}</b> (son {len(t.matches)} oyunda)",
             f"      {_streak_pattern(t, cfg)}"]
    if t.ok:
        lines += [f"      • {p.start:%d.%m}  {esc(p.home)} {_score(p)} {esc(p.away)}  {_streak_match_tail(p, cfg)}"
                  for p in t.matches[:t.current]]
    return lines


def _streak_screen_block(m, c: UsCheck, cfg) -> list[str]:
    return _streak_team_lines(m.home_name, "🏠", c.home, cfg) + _streak_team_lines(m.away_name, "🚌", c.away, cfg)


def format_streak_screen(res: AnalysisResult, settings, key: str) -> str:
    from config import Settings
    s = settings or Settings()
    cfg = s.streak_cfg(key)
    label = streak_metric_label(cfg)
    matches = getattr(res, f"{key}_matches")
    side = {"home": "yalnız ev sahibi", "away": "yalnız qonaq", "both": "hər iki komanda"}.get(cfg.side, "ev sahibi və ya qonaq")
    lines = [
        f"{STREAK_ICONS.get(cfg.metric, '📉')} <b>{label} seriya nəticələri</b> — {_dates_range(res)}",
        f"Meyar: komandanın son {cfg.window} oyununda (bütün turnirlər) hazırkı ardıcıl {label} seriyası "
        f"≥ {cfg.current_min}, ondan əvvəlki ən uzun seriya ≤ {cfg.prev_max} · {side}",
        f"Yoxlanıldı: {res.events_checked} oyun · uyğun komanda: {getattr(res, f'{key}_teams')} · "
        f"uyğun oyun: <b>{len(matches)}</b>",
    ]
    short, errors = getattr(res, f"{key}_short"), getattr(res, f"{key}_errors")
    if short:
        lines.append(f"ℹ️ {short} komandanın hovuzda {cfg.min_needed}-dan az oyunu var — yoxlanılmadı")
    if errors:
        lines.append(f"⚠️ {errors} oyun xəta səbəbindən yoxlanıla bilmədi")

    if not matches:
        lines += ["", "Meyara uyğun oyun tapılmadı."]
    else:
        cur_date: Optional[date] = None
        cur_league: Optional[str] = None
        for m in matches:
            d = m.start.date()
            if d != cur_date:
                cur_date, cur_league = d, None
                lines += ["", f"📅 <b>{AZ_DAYS[d.weekday()]}, {d:%d.%m.%Y}</b>"]
            league = f"{m.country} · {m.tournament}" if m.country else m.tournament
            if league != cur_league:
                cur_league = league
                lines += ["", f"🏆 <i>{esc(league)}</i>"]
            lines.append(f"⚽ {m.start:%H:%M}  <b>{esc(m.home_name)}</b> — <b>{esc(m.away_name)}</b>")
            lines += _streak_screen_block(m, getattr(m, key), cfg)
    return "\n".join(lines)


def format_us(res: AnalysisResult, settings=None) -> str:
    return format_streak_screen(res, settings, "us")


def format_bs(res: AnalysisResult, settings=None) -> str:
    return format_streak_screen(res, settings, "bs")


def _tb_line(p: PastMatch, pos: int, scoreless_n: int, lost_n: int) -> str:
    marks = []
    if pos <= scoreless_n:
        marks.append("?" if p.goals_for is None else ("qolsuz ✔" if p.goals_for == 0 else "qolsuz ✖"))
    if pos <= lost_n:
        marks.append("?" if p.lost is None else ("məğlub ✔" if p.lost else "məğlub ✖"))
    return f"      • {p.start:%d.%m}  {esc(p.home)} {_score(p)} {esc(p.away)}  {' · '.join(marks)}".rstrip()


def _tb_team_text(scoreless_n: int, lost_n: int) -> str:
    parts = []
    if scoreless_n:
        parts.append(f"son {scoreless_n} oyunda qolsuz")
    if lost_n:
        parts.append(f"son {lost_n} oyunda məğlub")
    return ", ".join(parts) or "şərt yoxdur"


def tb_table_text(s) -> str:
    top, low = ("qonaq", "ev sahibi") if s.tb_top_side == "away" else ("ev sahibi", "qonaq")
    return f"cədvəldə {top} ilk {s.tb_top_n}-da, {low} {s.tb_top_n}-dan aşağıda"


def _tb_block(m, c: TbCheck, s) -> list[str]:
    lines = [f"   🏠 <b>{esc(m.home_name)}</b>: {_tb_team_text(s.tb_home_scoreless, s.tb_home_lost)}"]
    lines += [_tb_line(p, i + 1, s.tb_home_scoreless, s.tb_home_lost)
              for i, p in enumerate(c.home_matches[:max(s.tb_home_scoreless, s.tb_home_lost, 1)])]
    lines.append(f"   🚌 <b>{esc(m.away_name)}</b>: {_tb_team_text(s.tb_away_scoreless, s.tb_away_lost)}")
    lines += [_tb_line(p, i + 1, s.tb_away_scoreless, s.tb_away_lost)
              for i, p in enumerate(c.away_matches[:max(s.tb_away_scoreless, s.tb_away_lost, 1)])]
    if c.standings:
        (hp, hr), (ap, ar) = c.standings["home"], c.standings["away"]
        grp = f" ({esc(c.standings['group'])})" if c.standings.get("group") else ""
        lines.append(f"   📋 Cədvəl{grp}: {esc(m.home_name)} {hr}-ci ({hp} xal) · {esc(m.away_name)} {ar}-ci ({ap} xal)")
    lines.append(f"   🔄 Qarşılıqlı son {len(c.h2h)} oyun: <b>{c.h2h_btts}</b> dəfə qol/qol")
    lines += [_match_line(p, mark=True, with_year=True) for p in c.h2h]
    return lines


def format_tb(res: AnalysisResult, settings=None) -> str:
    from config import Settings
    s = settings or Settings()
    lines = [
        f"📋 <b>Cədvəl nəticələri</b> — {_dates_range(res)}",
        f"Meyar: ev sahibi {_tb_team_text(s.tb_home_scoreless, s.tb_home_lost)} · qonaq "
        f"{_tb_team_text(s.tb_away_scoreless, s.tb_away_lost)} · {tb_table_text(s)} · aralarındakı son {s.tb_h2h_last} "
        f"oyunun ən azı {poss(s.tb_h2h_btts_min)} qol/qol",
        f"Yoxlanıldı: {res.events_checked} oyun · forma şərtini keçən: {res.tb_candidates} · "
        f"uyğun: <b>{len(res.tb_matches)}</b>",
    ]
    if res.tb_no_table:
        lines.append(f"ℹ️ {res.tb_no_table} oyunun cədvəli yoxdur (kubok / eyni qrupda deyil) — yoxlanılmadı")
    if res.tb_errors:
        lines.append(f"⚠️ {res.tb_errors} oyun xəta səbəbindən yoxlanıla bilmədi")

    if not res.tb_matches:
        lines += ["", "Meyara uyğun oyun tapılmadı."]
    else:
        cur_date: Optional[date] = None
        cur_league: Optional[str] = None
        for m in res.tb_matches:
            d = m.start.date()
            if d != cur_date:
                cur_date, cur_league = d, None
                lines += ["", f"📅 <b>{AZ_DAYS[d.weekday()]}, {d:%d.%m.%Y}</b>"]
            league = f"{m.country} · {m.tournament}" if m.country else m.tournament
            if league != cur_league:
                cur_league = league
                lines += ["", f"🏆 <i>{esc(league)}</i>"]
            lines.append(f"⚽ {m.start:%H:%M}  <b>{esc(m.home_name)}</b> — <b>{esc(m.away_name)}</b>")
            lines += _tb_block(m, m.tb, s)
    return "\n".join(lines)


def _gg_line(p: PastMatch, pos: int, scoreless_n: int) -> str:
    mark = ""
    if pos <= scoreless_n:
        mark = "  " + ("?" if p.goals_for is None else ("qolsuz ✔" if p.goals_for == 0 else "qolsuz ✖"))
    return f"      • {p.start:%d.%m}  {esc(p.home)} {_score(p)} {esc(p.away)}{mark}"


def _gg_h2h_line(p: PastMatch, pos: int, s) -> str:
    v = btts_no(p)
    if v is None:
        tag = "qol/qol ?"
    elif pos == 1 and s.gg_h2h_last_no_btts:
        tag = "qol/qol yox ✔" if v else "qol/qol var ✖"
    else:
        tag = "qol/qol ✔" if not v else "qol/qol —"
    return f"      • {p.start:%d.%m.%Y}  {esc(p.home)} {_score(p)} {esc(p.away)}  {tag}"


def _gg_block(m, c: GgCheck, s) -> list[str]:
    lines = [f"   🏠 <b>{esc(m.home_name)}</b>: son {s.gg_home_scoreless} oyunda qolsuz"]
    lines += [_gg_line(p, i + 1, s.gg_home_scoreless) for i, p in enumerate(c.home_matches[:max(s.gg_home_scoreless, 1)])]
    lines.append(f"   🚌 <b>{esc(m.away_name)}</b>: son {s.gg_away_scoreless} oyunda qolsuz")
    lines += [_gg_line(p, i + 1, s.gg_away_scoreless) for i, p in enumerate(c.away_matches[:max(s.gg_away_scoreless, 1)])]
    last = "✔" if c.h2h_last_no_btts else ("?" if c.h2h_last_no_btts is None else "✖")
    lines.append(f"   🔄 Qarşılıqlı son {len(c.h2h)} oyun: sonuncu qol/qol yox {last} · ondan əvvəlkilərdə qol/qol: "
                 f"<b>{c.h2h_btts}</b> / {max(len(c.h2h) - 1, 0)}")
    lines += [_gg_h2h_line(p, i + 1, s) for i, p in enumerate(c.h2h)]
    return lines


def format_gg(res: AnalysisResult, settings=None) -> str:
    from config import Settings
    s = settings or Settings()
    last_txt = "sonuncu qol/qol olmayıb, " if s.gg_h2h_last_no_btts else ""
    lines = [
        f"🤝 <b>H2H BTTS nəticələri</b> — {_dates_range(res)}",
        f"Meyar: ev sahibi son {s.gg_home_scoreless} oyunda qolsuz · qonaq son {s.gg_away_scoreless} oyunda qolsuz · "
        f"aralarındakı son {s.gg_h2h_last} oyun: {last_txt}ondan əvvəlkilərin ən azı {poss(s.gg_h2h_btts_min)} qol/qol olub",
        f"Yoxlanıldı: {res.events_checked} oyun · qolsuz şərtini keçən: {res.gg_candidates} · "
        f"uyğun: <b>{len(res.gg_matches)}</b>",
    ]
    if res.gg_errors:
        lines.append(f"⚠️ {res.gg_errors} oyun xəta səbəbindən yoxlanıla bilmədi")

    if not res.gg_matches:
        lines += ["", "Meyara uyğun oyun tapılmadı."]
    else:
        cur_date: Optional[date] = None
        cur_league: Optional[str] = None
        for m in res.gg_matches:
            d = m.start.date()
            if d != cur_date:
                cur_date, cur_league = d, None
                lines += ["", f"📅 <b>{AZ_DAYS[d.weekday()]}, {d:%d.%m.%Y}</b>"]
            league = f"{m.country} · {m.tournament}" if m.country else m.tournament
            if league != cur_league:
                cur_league = league
                lines += ["", f"🏆 <i>{esc(league)}</i>"]
            lines.append(f"⚽ {m.start:%H:%M}  <b>{esc(m.home_name)}</b> — <b>{esc(m.away_name)}</b>")
            lines += _gg_block(m, m.gg, s)
    return "\n".join(lines)


def _var_txt(p: PastMatch) -> str:
    if p.var_total is None:
        return "VAR ?"
    h, a = p.home_away("var")
    return f"VAR {p.var_total} ({h}+{a})" if p.var_total else "VAR 0"


def _var_line(p: PastMatch, pos: int, lost_n: int, no_var_n: int) -> str:
    marks = []
    if pos <= lost_n:
        marks.append("?" if p.lost is None else ("məğlub ✔" if p.lost else "məğlub ✖"))
    if pos <= no_var_n:
        marks.append(_var_txt(p) + ("" if p.var_total is None else (" ✔" if p.var_total == 0 else " ✖")))
    return f"      • {p.start:%d.%m}  {esc(p.home)} {_score(p)} {esc(p.away)}  {' · '.join(marks)}".rstrip()


def _var_h2h_line(p: PastMatch) -> str:
    mark = "" if not p.var_total else "  ✔"
    return f"      • {p.start:%d.%m.%Y}  {esc(p.home)} {_score(p)} {esc(p.away)}  {_var_txt(p)}{mark}"


def _var_block(m, c: VarCheck, s) -> list[str]:
    n_home = max(s.var_home_lost, s.var_no_var_n, 1)
    n_away = max(s.var_away_lost, s.var_no_var_n, 1)
    lines = [f"   🏠 <b>{esc(m.home_name)}</b>: son {s.var_home_lost} oyunda məğlub, son {s.var_no_var_n} oyunda VAR baxışı yox"]
    lines += [_var_line(p, i + 1, s.var_home_lost, s.var_no_var_n) for i, p in enumerate(c.home_matches[:n_home])]
    lines.append(f"   🚌 <b>{esc(m.away_name)}</b>: son {s.var_away_lost} oyunda məğlub, son {s.var_no_var_n} oyunda VAR baxışı yox")
    lines += [_var_line(p, i + 1, s.var_away_lost, s.var_no_var_n) for i, p in enumerate(c.away_matches[:n_away])]
    lines.append(f"   🔄 Qarşılıqlı son {len(c.h2h)} oyun: VAR baxışı olan <b>{c.h2h_var}</b> oyun")
    lines += [_var_h2h_line(p) for p in c.h2h]
    return lines


def format_var(res: AnalysisResult, settings=None) -> str:
    from config import Settings
    s = settings or Settings()
    lines = [
        f"📺 <b>VAR nəticələri</b> — {_dates_range(res)}",
        f"Meyar: ev sahibi son {s.var_home_lost} oyunda məğlub · qonaq son {s.var_away_lost} oyunda məğlub · hər ikisinin son "
        f"{s.var_no_var_n} oyununun heç birində VAR baxışı yoxdur · aralarındakı son {s.var_h2h_last} oyunun ən azı "
        f"{poss(s.var_h2h_min)}ndə VAR baxışı olub",
        f"Yoxlanıldı: {res.events_checked} oyun · məğlubiyyət şərtini keçən: {res.var_candidates} · "
        f"uyğun: <b>{len(res.var_matches)}</b>",
    ]
    if res.var_missing:
        lines.append(f"ℹ️ {res.var_missing} oyunda VAR/hadisə məlumatı tam tapılmadı")
    if res.var_errors:
        lines.append(f"⚠️ {res.var_errors} oyun xəta səbəbindən yoxlanıla bilmədi")

    if not res.var_matches:
        lines += ["", "Meyara uyğun oyun tapılmadı."]
    else:
        cur_date: Optional[date] = None
        cur_league: Optional[str] = None
        for m in res.var_matches:
            d = m.start.date()
            if d != cur_date:
                cur_date, cur_league = d, None
                lines += ["", f"📅 <b>{AZ_DAYS[d.weekday()]}, {d:%d.%m.%Y}</b>"]
            league = f"{m.country} · {m.tournament}" if m.country else m.tournament
            if league != cur_league:
                cur_league = league
                lines += ["", f"🏆 <i>{esc(league)}</i>"]
            lines.append(f"⚽ {m.start:%H:%M}  <b>{esc(m.home_name)}</b> — <b>{esc(m.away_name)}</b>")
            lines += _var_block(m, m.var, s)
    return "\n".join(lines)


def _hb_line(p: PastMatch, pos: int, scoreless_n: int, lost_n: int, n_ht: int) -> str:
    marks = []
    if pos <= scoreless_n:
        marks.append("?" if p.goals_for is None else ("qolsuz ✔" if p.goals_for == 0 else "qolsuz ✖"))
    if pos <= lost_n:
        marks.append("?" if p.lost is None else ("məğlub ✔" if p.lost else "məğlub ✖"))
    if pos <= n_ht:
        hb = ht_btts(p)
        marks.append("1-ci h. q/q ?" if hb is None else ("1-ci h. q/q ✔" if hb else "1-ci h. q/q —"))
    return f"      • {p.start:%d.%m}  {esc(p.home)} {_score(p)} {esc(p.away)} {_ht_text(p)}  {' · '.join(marks)}".rstrip()


def _hb_team_text(scoreless_n: int, lost_n: int, s) -> str:
    parts = []
    if scoreless_n:
        parts.append(f"son {scoreless_n} oyunda qolsuz")
    if lost_n:
        parts.append(f"son {lost_n} oyunda məğlub")
    if s.hb_ht_no_btts_n:
        parts.append(f"son {s.hb_ht_no_btts_n} oyunda 1-ci hissə qol/qol yox")
    if s.hb_ht_btts_min > 0:
        parts.append(f"son {s.hb_ht_btts_of} oyunun ən azı {s.hb_ht_btts_min}-sində 1-ci hissə qol/qol")
    return ", ".join(parts)


def _hb_block(m, c: HbCheck, s) -> list[str]:
    n_ht = max(s.hb_ht_no_btts_n, s.hb_ht_btts_of if s.hb_ht_btts_min > 0 else 0)
    n_home = max(s.hb_home_scoreless, s.hb_home_lost, n_ht, 1)
    n_away = max(s.hb_away_scoreless, s.hb_away_lost, n_ht, 1)
    lines = [f"   🏠 <b>{esc(m.home_name)}</b>: {_hb_team_text(s.hb_home_scoreless, s.hb_home_lost, s)} "
             f"(1-ci hissə qol/qol: <b>{c.home_ht_btts}</b> / {min(len(c.home_matches), s.hb_ht_btts_of)})"]
    lines += [_hb_line(p, i + 1, s.hb_home_scoreless, s.hb_home_lost, n_ht) for i, p in enumerate(c.home_matches[:n_home])]
    lines.append(f"   🚌 <b>{esc(m.away_name)}</b>: {_hb_team_text(s.hb_away_scoreless, s.hb_away_lost, s)} "
                 f"(1-ci hissə qol/qol: <b>{c.away_ht_btts}</b> / {min(len(c.away_matches), s.hb_ht_btts_of)})")
    lines += [_hb_line(p, i + 1, s.hb_away_scoreless, s.hb_away_lost, n_ht) for i, p in enumerate(c.away_matches[:n_away])]
    lines.append(f"   🔄 Qarşılıqlı son {len(c.h2h)} oyun: <b>{c.h2h_over35}</b> dəfə 3.5 üst, <b>{c.h2h_over25}</b> dəfə 2.5 üst")
    lines += [_o25_line(p, with_year=True) for p in c.h2h]
    return lines


def format_hb(res: AnalysisResult, settings=None) -> str:
    from config import Settings
    s = settings or Settings()
    lines = [
        f"⏱ <b>HT BTTS nəticələri</b> — {_dates_range(res)}",
        f"Meyar: ev sahibi {_hb_team_text(s.hb_home_scoreless, s.hb_home_lost, s)} · "
        f"qonaq {_hb_team_text(s.hb_away_scoreless, s.hb_away_lost, s)} · "
        f"aralarındakı son {s.hb_h2h_last} oyunun ən azı {s.hb_h2h_over35_min}-i 3.5 üst və ən azı "
        f"{s.hb_h2h_over25_min}-i 2.5 üst",
        f"Yoxlanıldı: {res.events_checked} oyun · forma şərtini keçən: {res.hb_candidates} · "
        f"uyğun: <b>{len(res.hb_matches)}</b>",
    ]
    if res.hb_ht_missing:
        lines.append(f"ℹ️ {res.hb_ht_missing} oyunda 1-ci hissə hesabı tam tapılmadı")
    if res.hb_errors:
        lines.append(f"⚠️ {res.hb_errors} oyun xəta səbəbindən yoxlanıla bilmədi")

    if not res.hb_matches:
        lines += ["", "Meyara uyğun oyun tapılmadı."]
    else:
        cur_date: Optional[date] = None
        cur_league: Optional[str] = None
        for m in res.hb_matches:
            d = m.start.date()
            if d != cur_date:
                cur_date, cur_league = d, None
                lines += ["", f"📅 <b>{AZ_DAYS[d.weekday()]}, {d:%d.%m.%Y}</b>"]
            league = f"{m.country} · {m.tournament}" if m.country else m.tournament
            if league != cur_league:
                cur_league = league
                lines += ["", f"🏆 <i>{esc(league)}</i>"]
            lines.append(f"⚽ {m.start:%H:%M}  <b>{esc(m.home_name)}</b> — <b>{esc(m.away_name)}</b>")
            lines += _hb_block(m, m.hb, s)
    return "\n".join(lines)


def _disc_txt(p: PastMatch, kind: str, s) -> str:
    """"🟥 1 (1+0)" / "⚽P 2 (1+1)" — cəmi və (ev + qonaq); "own" rejimində yalnız komandanın özü."""
    v = disc_count(p, kind, s.pr_count)
    if v is None:
        return "?"
    if s.pr_count == "own":
        return str(v)
    h, a = p.home_away(kind)
    return f"{v} ({h}+{a})"


def _pr_line(p: PastMatch, pos: int, s, with_year: bool = False) -> str:
    when = f"{p.start:%d.%m.%Y}" if with_year else f"{p.start:%d.%m}"
    red = disc_count(p, "red", s.pr_count)
    if pos <= s.pr_no_red_n:
        mark = "?" if red is None else ("✔" if red == 0 else "✖")
        tag = f"qırmızısız {mark}"
    elif pos <= s.pr_no_red_n + s.pr_red_next_n:
        tag = "🟥 var" if red else ("?" if red is None else "—")
    else:
        tag = ""
    return f"      • {when}  {esc(p.home)} {_score(p)} {esc(p.away)}  🟥 {_disc_txt(p, 'red', s)}  {tag}".rstrip()


def _pr_h2h_line(p: PastMatch, s) -> str:
    red, pen = disc_count(p, "red", s.pr_count), disc_count(p, "pen", s.pr_count)
    marks = []
    if red and pen:
        marks.append("🟥+⚽P ✔")
    if p.total_goals is not None and p.total_goals >= 4:
        marks.append("3.5 üst ✔")
    return (f"      • {p.start:%d.%m.%Y}  {esc(p.home)} {_score(p)} {esc(p.away)}  "
            f"🟥 {_disc_txt(p, 'red', s)} · ⚽P {_disc_txt(p, 'pen', s)}  {' '.join(marks)}").rstrip()


def _pr_block(m, c: PrCheck, s) -> list[str]:
    n_show = s.pr_no_red_n + (s.pr_red_next_n if s.pr_red_next_min > 0 else 0)
    form = f"son {s.pr_no_red_n} oyun qırmızısız, ondan əvvəlki {s.pr_red_next_n} oyunda ≥{s.pr_red_next_min} qırmızı"
    lines = [f"   🏠 <b>{esc(m.home_name)}</b>: {form}"]
    lines += [_pr_line(p, i + 1, s) for i, p in enumerate(c.home_matches[:n_show])]
    lines.append(f"   🚌 <b>{esc(m.away_name)}</b>: {form}")
    lines += [_pr_line(p, i + 1, s) for i, p in enumerate(c.away_matches[:n_show])]
    last = "✔" if c.h2h_last_clean else ("?" if c.h2h_last_clean is None else "✖")
    lines.append(f"   🔄 Qarşılıqlı son {len(c.h2h)} oyun: sonuncu qırmızısız və penaltisiz {last} · "
                 f"həm qırmızı, həm penalti: <b>{c.h2h_red_pen}</b> oyun · 3.5 üst: <b>{c.h2h_over35}</b> oyun")
    lines += [_pr_h2h_line(p, s) for p in c.h2h]
    return lines


def pr_count_label(s) -> str:
    return "yalnız komandanın özü üzrə" if s.pr_count == "own" else "oyundakı hər iki komanda üzrə"


def format_pr(res: AnalysisResult, settings=None) -> str:
    from config import Settings
    s = settings or Settings()
    same = "eyni oyunda " if s.pr_h2h_red_pen_same else ""
    clean = "sonuncuda nə qırmızı, nə penalti · " if s.pr_h2h_last_clean else ""
    lines = [
        f"🟥 <b>Penalty &amp; Red nəticələri</b> — {_dates_range(res)}",
        f"Meyar: hər iki komanda son {s.pr_no_red_n} oyunda qırmızı vərəqə görməyib, ondan əvvəlki {s.pr_red_next_n} "
        f"oyunun ən azı {s.pr_red_next_min}-ində qırmızı var · aralarındakı son {s.pr_h2h_last} oyun: {clean}"
        f"ən azı {s.pr_h2h_red_pen_min}-ində {same}həm qırmızı, həm penalti · ən azı {s.pr_h2h_over35_min}-i 3.5 üst "
        f"(qırmızı/penalti sayı {pr_count_label(s)})",
        f"Yoxlanıldı: {res.events_checked} oyun · forma şərtini keçən: {res.pr_candidates} · "
        f"uyğun: <b>{len(res.pr_matches)}</b>",
    ]
    if res.pr_events_missing:
        lines.append(f"ℹ️ {res.pr_events_missing} oyunda qırmızı/penalti məlumatı tam tapılmadı")
    if res.pr_errors:
        lines.append(f"⚠️ {res.pr_errors} oyun xəta səbəbindən yoxlanıla bilmədi")

    if not res.pr_matches:
        lines += ["", "Meyara uyğun oyun tapılmadı."]
    else:
        cur_date: Optional[date] = None
        cur_league: Optional[str] = None
        for m in res.pr_matches:
            d = m.start.date()
            if d != cur_date:
                cur_date, cur_league = d, None
                lines += ["", f"📅 <b>{AZ_DAYS[d.weekday()]}, {d:%d.%m.%Y}</b>"]
            league = f"{m.country} · {m.tournament}" if m.country else m.tournament
            if league != cur_league:
                cur_league = league
                lines += ["", f"🏆 <i>{esc(league)}</i>"]
            lines.append(f"⚽ {m.start:%H:%M}  <b>{esc(m.home_name)}</b> — <b>{esc(m.away_name)}</b>")
            lines += _pr_block(m, m.pr, s)
    return "\n".join(lines)


def format_reports(res: AnalysisResult, settings=None) -> list[str]:
    """Aktiv ekranların hesabatları — hər biri ayrıca Telegram mesajı (lazım olsa bölünür)."""
    reports: list[str] = []
    if res.screen_us:
        reports.append(format_us(res, settings))
    if res.screen_bs:
        reports.append(format_bs(res, settings))
    if res.screen_tb:
        reports.append(format_tb(res, settings))
    if res.screen_gg:
        reports.append(format_gg(res, settings))
    if res.screen_var:
        reports.append(format_var(res, settings))
    if res.screen_hb:
        reports.append(format_hb(res, settings))
    if res.screen_pr:
        reports.append(format_pr(res, settings))
    if res.screen_yc:
        reports.append(format_yc(res, settings))
    if res.screen_o35:
        reports.append(format_o35(res, settings))
    if res.screen_o25:
        reports.append(format_o25(res, settings))
    if res.screen_ht:
        reports.append(format_ht(res, settings))
    if res.screen_btts:
        reports.append(format_btts(res, settings))
    if res.screen_xg:
        reports.append(format_result(res))
    if res.screen_streak:
        reports.append(format_streak(res))
    if not reports:
        reports.append(
            "⚠️ Heç bir ekran aktiv deyil — SCREEN_US, SCREEN_BS, SCREEN_TB, SCREEN_GG, SCREEN_VAR, SCREEN_HB, SCREEN_PR, SCREEN_YC, "
            "SCREEN_O35, SCREEN_O25, SCREEN_HT, SCREEN_BTTS, SCREEN_XG və ya SCREEN_STREAK dəyərlərindən "
            "ən azı birini \"true\" edin (daily.yml-də env bölməsi / .env faylı)."
        )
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
