"""Əmsal köməkçiləri — mənbələr üçün ortaq."""
from __future__ import annotations

from typing import Any, Optional

from analyzer import Odds


def to_decimal(value: Any) -> Optional[float]:
    """'1.65' -> 1.65; '13/10' (fraksiya) -> 2.3; boş -> None."""
    if value is None:
        return None
    text = str(value).strip().replace(",", ".")
    if "/" in text:
        try:
            num, den = text.split("/", 1)
            return round(1 + float(num) / float(den), 3)
        except (ValueError, ZeroDivisionError):
            return None
    try:
        return float(text)
    except ValueError:
        return None


def pick_bookmaker(offers: list[dict], preferred: list[int]) -> Optional[Odds]:
    """
    offers: [{"id", "name", "home", "draw", "away"}, ...]
    Üstünlük sırasındakı ilk bukmeker; heç biri yoxdursa mövcud olanların ortalaması.
    """
    valid = []
    for o in offers:
        home, away = to_decimal(o.get("home")), to_decimal(o.get("away"))
        if home and away and home > 1 and away > 1:
            valid.append({**o, "home": home, "away": away, "draw": to_decimal(o.get("draw"))})
    if not valid:
        return None
    for bm_id in preferred:
        for o in valid:
            if o.get("id") == bm_id:
                return Odds(home=o["home"], draw=o["draw"], away=o["away"], bookmaker=o.get("name") or str(bm_id))
    n = len(valid)
    draws = [o["draw"] for o in valid if o["draw"]]
    return Odds(
        home=round(sum(o["home"] for o in valid) / n, 2),
        draw=round(sum(draws) / len(draws), 2) if draws else None,
        away=round(sum(o["away"] for o in valid) / n, 2),
        bookmaker=f"ortalama ({n} bukmeker)",
    )
