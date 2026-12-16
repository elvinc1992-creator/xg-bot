"""
xG Telegram botu — giriş nöqtəsi.

İşə salma:
    python bot.py                 # bot daim işləyir: /analiz komandası + gündəlik hesabat (DAILY_TIME)
    python bot.py --once          # bir dəfə analiz edib abunəçilərə göndərir və çıxır
                                  # (cron / Windows Task Scheduler / GitHub Actions üçün)
    python bot.py --once --tarix 2026-12-06 --tarix 2026-12-07
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import logging
import threading
import time
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError, TelegramRetryAfter
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import BotCommand, Message
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from analyzer import Analyzer, AnalysisResult, parse_date_args, streak_metric_label
from apifootball import ApiFootballClient, ApiFootballError
from cache import Cache
from config import settings
from formatter import (esc, fmt_num, format_reports, o35_away_text, o35_home_text, poss, pr_count_label, split_message,
                       tb_table_text, yc_count_label)
from sofascore import HAVE_CFFI, SofaScoreClient

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("apscheduler").setLevel(logging.WARNING)
log = logging.getLogger("bot")

TZ = ZoneInfo(settings.timezone)
DATA_DIR = Path(settings.data_dir)
DATA_DIR.mkdir(parents=True, exist_ok=True)
SUBS_FILE = DATA_DIR / "subscribers.json"

cache = Cache(str(DATA_DIR / "cache.sqlite"))


def make_client():
    if settings.data_provider == "apifootball":
        try:
            return ApiFootballClient(
                cache,
                settings.api_football_key,
                timezone=settings.timezone,
                min_interval=settings.api_football_interval,
                past_days=settings.past_days,
                max_requests=settings.max_requests_per_run,
            )
        except ApiFootballError as exc:
            raise SystemExit(str(exc))
    if settings.data_provider == "sofascore":
        return SofaScoreClient(cache, min_interval=settings.min_request_interval)
    raise SystemExit(f"DATA_PROVIDER tanınmadı: {settings.data_provider!r} (apifootball | sofascore)")


client = make_client()
analyzer = Analyzer(client, settings)

dp = Dispatcher()
analysis_lock = asyncio.Lock()


# ---- abunəçilər --------------------------------------------------------------

_subs_lock = threading.Lock()


def load_subscribers() -> set[int]:
    with _subs_lock:
        if not SUBS_FILE.exists():
            return set()
        try:
            return {int(x) for x in json.loads(SUBS_FILE.read_text("utf-8"))}
        except Exception:
            log.exception("subscribers.json oxunmadı")
            return set()


def save_subscribers(subs: set[int]) -> None:
    with _subs_lock:
        SUBS_FILE.write_text(json.dumps(sorted(subs)), "utf-8")


def recipients() -> set[int]:
    subs = load_subscribers()
    if settings.chat_id:
        try:
            subs.add(int(settings.chat_id))
        except ValueError:
            log.warning("TELEGRAM_CHAT_ID rəqəm deyil: %r", settings.chat_id)
    return subs


# ---- köməkçilər --------------------------------------------------------------

def make_bot() -> Bot:
    if not settings.bot_token:
        raise SystemExit("TELEGRAM_BOT_TOKEN təyin edilməyib (.env faylına baxın).")
    return Bot(token=settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))


def allowed(message: Message) -> bool:
    if not settings.allowed_user_ids:
        return True
    return bool(message.from_user and message.from_user.id in settings.allowed_user_ids)


def today_local() -> date:
    return datetime.now(TZ).date()


def help_text(chat_id: int) -> str:
    daily = f"hər gün {settings.daily_time}" if settings.daily_time else "DAILY_TIME təyin edilməyib"
    s = settings
    screens = []
    for key, flag in (("us", s.screen_us), ("bs", s.screen_bs)):
        if flag:
            cfg = s.streak_cfg(key)
            label = streak_metric_label(cfg)
            screens.append(
                f"• <b>{label} seriya</b>: komandanın son {cfg.window} oyununda hazırkı ardıcıl {label} seriyası "
                f"≥{cfg.current_min}, ondan əvvəlki ən uzun seriya ≤{cfg.prev_max} (ev sahibi və ya qonaq)")
    if s.screen_tb:
        screens.append(
            f"• <b>Cədvəl</b>: ev sahibi son {s.tb_home_scoreless} oyunda qolsuz, son {s.tb_home_lost} oyunda məğlub; qonaq son "
            f"{s.tb_away_scoreless} oyunda qolsuz, son {s.tb_away_lost} oyunda məğlub; {tb_table_text(s)}; aralarındakı son "
            f"{s.tb_h2h_last} oyunun ən azı {poss(s.tb_h2h_btts_min)} qol/qol")
    if s.screen_gg:
        screens.append(
            f"• <b>H2H BTTS</b>: ev sahibi son {s.gg_home_scoreless} oyunda qolsuz, qonaq son {s.gg_away_scoreless} oyunda qolsuz; "
            f"aralarındakı son {s.gg_h2h_last} oyun: {'sonuncu qol/qol olmayıb, ' if s.gg_h2h_last_no_btts else ''}"
            f"ondan əvvəlkilərin ən azı {poss(s.gg_h2h_btts_min)} qol/qol")
    if s.screen_var:
        screens.append(
            f"• <b>VAR</b>: ev sahibi son {s.var_home_lost} oyunda məğlub, qonaq son {s.var_away_lost} oyunda məğlub; hər ikisinin "
            f"son {s.var_no_var_n} oyununda VAR baxışı yox; aralarındakı son {s.var_h2h_last} oyunun ən azı "
            f"{poss(s.var_h2h_min)}ndə VAR baxışı")
    if s.screen_hb:
        screens.append(
            f"• <b>HT BTTS</b>: ev sahibi son {s.hb_home_scoreless} oyunda qolsuz, son {s.hb_home_lost} oyunda məğlub; "
            f"qonaq son {s.hb_away_scoreless} oyunda qolsuz, son {s.hb_away_lost} oyunda məğlub; hər ikisi son "
            f"{s.hb_ht_no_btts_n} oyunda 1-ci hissə qol/qol yox, son {s.hb_ht_btts_of}-da ≥{s.hb_ht_btts_min} dəfə 1-ci hissə "
            f"qol/qol; aralarındakı son {s.hb_h2h_last} oyunun ≥{s.hb_h2h_over35_min}-i 3.5 üst, ≥{s.hb_h2h_over25_min}-i 2.5 üst")
    if s.screen_pr:
        screens.append(
            f"• <b>Penalty &amp; Red</b>: hər iki komanda son {s.pr_no_red_n} oyunda qırmızısız, ondan əvvəlki "
            f"{s.pr_red_next_n} oyunun ≥{s.pr_red_next_min}-ində qırmızı; aralarındakı son {s.pr_h2h_last} oyun: "
            f"{'sonuncuda nə qırmızı, nə penalti; ' if s.pr_h2h_last_clean else ''}≥{s.pr_h2h_red_pen_min}-ində "
            f"{'eyni oyunda ' if s.pr_h2h_red_pen_same else ''}həm qırmızı, həm penalti; ≥{s.pr_h2h_over35_min}-i 3.5 üst "
            f"(sayım {pr_count_label(s)})")
    if s.screen_yc:
        pos = " və ya ".join(f"{p}-cü" for p in s.yc_over_positions)
        screens.append(
            f"• <b>Yellow Card</b>: hər iki komanda son {s.yc_under_n} oyunda {yc_count_label(s)} 2.5 alt və {pos} oyunda 3.5 üst; "
            f"cədvəldə xal fərqi &lt; {s.yc_points_diff_max}")
    if s.screen_o35:
        screens.append(
            f"• <b>Over 3.5</b>: ev sahibi {o35_home_text(s)}; qonaq {o35_away_text(s)}; aralarındakı son "
            f"{s.o35_h2h_last} oyunun ən azı {poss(s.o35_h2h_over35_min)} 3.5 üst")
    if s.screen_o25:
        from formatter import _cond_text as _ct
        screens.append(
            f"• <b>Over 2.5</b>: ev sahibi son {s.o25_home_under_min}–{s.o25_home_under_max} oyun 2.5 alt, seriyadan "
            f"əvvəlki {s.o25_home_over_before} oyun 2.5 üst; qonaq {_ct(s.o25_away_scoreless, 0, s.o25_away_lost, 0)}; "
            f"aralarındakı son {s.o25_h2h_last} oyunun ən azı {s.o25_h2h_over25_min}-i 2.5 üst və ən azı "
            f"{s.o25_h2h_over35_min}-i 3.5 üst")
    if s.screen_ht:
        from analyzer import parse_ht_rules
        rules = " / ".join(f"ev {a}, qonaq {b}" for a, b in parse_ht_rules(s.ht_form_rules))
        extra = []
        if s.ht_home_under15:
            extra.append(f"ev sahibi son {s.ht_home_under15} oyunda 1.5 alt")
        if s.ht_away_under15:
            extra.append(f"qonaq son {s.ht_away_under15} oyunda 1.5 alt")
        screens.append(
            f"• <b>HT 0.5+</b>: 1-ci hissə 0.5 alt qaydaları: {rules}"
            + (f"; {', '.join(extra)}" if extra else "")
            + f"; aralarındakı son {s.ht_h2h_last} oyunun ən azı {s.ht_h2h_over15_min}-ü 1.5 üst"
            + ("; son qarşılıqlı oyunun 1-ci hissəsi 0.5 üst" if s.ht_h2h_last_ht_over else ""))
    if s.screen_btts:
        from formatter import _cond_text
        screens.append(
            f"• <b>BTTS nəticələri</b>: ev sahibi "
            f"{_cond_text(s.btts_home_scoreless, s.btts_home_no_btts, s.btts_home_lost, s.btts_home_max_odds, s.btts_home_min_xg, s.btts_home_lost_of, s.btts_home_lost_min)}; qonaq "
            f"{_cond_text(s.btts_away_scoreless, s.btts_away_no_btts, s.btts_away_lost, s.btts_away_max_odds, s.btts_away_min_xg, s.btts_away_lost_of, s.btts_away_lost_min)}; "
            f"aralarındakı son {s.btts_h2h_last} oyunun ən azı {s.btts_h2h_min}-si qol-qol")
    if s.screen_xg:
        screens.append(f"• <b>xG</b>: son {s.scoreless_matches} oyunda qolsuz, son oyunda xG &gt; {fmt_num(s.xg_threshold)}")
    if s.screen_streak:
        screens.append(f"• <b>Seriya</b>: ≥{s.streak_min} ardıcıl qol-qol yox = son {s.streak_lookback} oyundakı maksimum")
    return (
        "⚽ <b>Futbol analiz botu</b>\n\n"
        "Aktiv ekranlar:\n" + ("\n".join(screens) or "— (heç biri)") + "\n\n"
        "<b>Komandalar</b>\n"
        "/analiz — standart aralıq (TARGET_DAYS: bu həftənin sonuna qədər)\n"
        "/analiz bugun | sabah | bazar | hefte — ayrı-ayrılıqda\n"
        "/analiz 2026-12-06 — konkret tarix(lər)\n"
        "/analiz 3 — növbəti 3 gün\n"
        f"/abune — gündəlik hesabata abunə ol ({daily})\n"
        "/abune_legv — abunəlikdən çıx\n"
        "/ayarlar — cari parametrlər\n"
        "/kes_temizle — keşi təmizlə (təzə məlumat üçün)\n\n"
        f"Bu çatın ID-si: <code>{chat_id}</code>"
    )


# Telegram-a qoşulma bəzən müvəqqəti kəsilir (GitHub runner-də "Connection reset by peer");
# 4-5 dəqiqəlik analizi itirməmək üçün göndərişi bu fasilələrlə təkrarlayırıq (cəmi ~4 dəq).
SEND_RETRY_DELAYS = (5, 15, 30, 60, 120)


async def send_with_retry(bot: Bot, chat_id: int, text: str) -> None:
    for attempt, delay in enumerate((*SEND_RETRY_DELAYS, None), start=1):
        try:
            await bot.send_message(chat_id, text)
            return
        except TelegramRetryAfter as exc:            # flood limiti: Telegram özü nə qədər gözləməyi deyir
            wait = exc.retry_after + 1
            log.warning("Telegram flood limiti, %d s gözlənilir", wait)
        except TelegramNetworkError as exc:
            if delay is None:
                raise
            wait = delay
            log.warning("Telegram şəbəkə xətası (%d-ci cəhd): %s — %d s sonra təkrar", attempt, exc, wait)
        await asyncio.sleep(wait)


async def send_long(bot: Bot, chat_id: int, text: str) -> None:
    for chunk in split_message(text):
        await send_with_retry(bot, chat_id, chunk)


async def send_reports(bot: Bot, chat_id: int, result: AnalysisResult) -> None:
    for text in format_reports(result, settings):
        await send_long(bot, chat_id, text)


async def _safe_edit(message: Message, text: str) -> None:
    try:
        await message.edit_text(text)
    except TelegramBadRequest:
        pass  # "message is not modified" və s. — vacib deyil
    except Exception:
        log.exception("Status mesajı yenilənmədi")


def _log_progress(done: int, total: int, stage: str) -> None:
    if total == 0 or done == total or done % 25 == 0:
        log.info("%s: %d/%d", stage, done, total)


async def run_analysis(dates: list[date] | None, status: Message | None = None) -> AnalysisResult:
    """Sinxron analizi ayrıca thread-də işlədir; status mesajını arabir yeniləyir."""
    loop = asyncio.get_running_loop()
    last_edit = {"t": 0.0}

    def progress(done: int, total: int, stage: str) -> None:
        _log_progress(done, total, stage)
        if status is None:
            return
        now = time.monotonic()
        if now - last_edit["t"] < 15 and not (total and done == total):
            return
        last_edit["t"] = now
        text = f"⏳ {stage}… {done}/{total}" if total else f"⏳ {stage}…"
        asyncio.run_coroutine_threadsafe(_safe_edit(status, text), loop)

    return await asyncio.to_thread(analyzer.run, dates, progress)


# ---- handler-lər -------------------------------------------------------------

@dp.message(CommandStart())
@dp.message(Command("komek", "help"))
async def cmd_start(message: Message) -> None:
    if not allowed(message):
        await message.answer("⛔ Bu botdan istifadə icazəniz yoxdur.")
        return
    await message.answer(help_text(message.chat.id))


@dp.message(Command("analiz"))
async def cmd_analiz(message: Message, command: CommandObject) -> None:
    if not allowed(message):
        return
    try:
        dates = parse_date_args(command.args, today_local(), settings.target_days)
    except ValueError as exc:
        await message.answer(esc(str(exc)))
        return
    if analysis_lock.locked():
        await message.answer("⏳ Artıq bir analiz gedir, bitməsini gözləyin.")
        return

    async with analysis_lock:
        status = await message.answer(
            "⏳ Analiz başladı… Liqaların sayından asılı olaraq bir neçə dəqiqə çəkə bilər."
        )
        try:
            result = await run_analysis(dates, status)
            await send_reports(message.bot, message.chat.id, result)
        except Exception as exc:
            log.exception("Analiz xətası")
            await message.answer(f"❌ Xəta: {esc(exc)}")
        finally:
            try:
                await status.delete()
            except Exception:
                pass


@dp.message(Command("abune"))
async def cmd_subscribe(message: Message) -> None:
    if not allowed(message):
        return
    subs = load_subscribers()
    subs.add(message.chat.id)
    save_subscribers(subs)
    if settings.daily_time:
        await message.answer(f"✅ Abunə oldunuz. Hesabat hər gün {settings.daily_time}-da gələcək.")
    else:
        await message.answer(
            "✅ Abunə oldunuz. Amma DAILY_TIME təyin edilməyib — "
            "ya .env-də DAILY_TIME=09:00 yazın, ya da botu cron ilə `--once` rejimində işlədin."
        )


@dp.message(Command("abune_legv"))
async def cmd_unsubscribe(message: Message) -> None:
    if not allowed(message):
        return
    subs = load_subscribers()
    subs.discard(message.chat.id)
    save_subscribers(subs)
    await message.answer("Abunəlik ləğv edildi.")


@dp.message(Command("ayarlar"))
async def cmd_settings(message: Message) -> None:
    if not allowed(message):
        return
    s = settings
    source = "API-Football" if s.data_provider == "apifootball" else "SofaScore"
    await message.answer(
        "<b>Cari parametrlər</b>\n"
        f"Mənbə: {source}\n"
        f"xG həddi: {fmt_num(s.xg_threshold)}\n"
        f"Qolsuz oyun sayı: {s.scoreless_matches}\n"
        f"Günlər: {s.target_days}\n"
        f"Ekranlar: US {'açıq' if s.screen_us else 'bağlı'}, BS {'açıq' if s.screen_bs else 'bağlı'}, "
        f"TB {'açıq' if s.screen_tb else 'bağlı'}, "
        f"GG {'açıq' if s.screen_gg else 'bağlı'}, "
        f"VAR {'açıq' if s.screen_var else 'bağlı'}, "
        f"HB {'açıq' if s.screen_hb else 'bağlı'}, "
        f"PR {'açıq' if s.screen_pr else 'bağlı'}, "
        f"YC {'açıq' if s.screen_yc else 'bağlı'}, "
        f"Over3.5 {'açıq' if s.screen_o35 else 'bağlı'}, "
        f"Over2.5 {'açıq' if s.screen_o25 else 'bağlı'}, "
        f"HT {'açıq' if s.screen_ht else 'bağlı'}, "
        f"BTTS {'açıq' if s.screen_btts else 'bağlı'}, "
        f"xG {'açıq' if s.screen_xg else 'bağlı'}, seriya {'açıq' if s.screen_streak else 'bağlı'}\n"
        f"HT: qaydalar {', '.join(s.ht_form_rules)}; 1.5 alt: ev {s.ht_home_under15} / qonaq {s.ht_away_under15}; "
        f"h2h son {s.ht_h2h_last}-dən ≥{s.ht_h2h_over15_min} 1.5 üst; "
        f"son h2h HT 0.5 üst: {'bəli' if s.ht_h2h_last_ht_over else 'xeyr'}\n"
        f"BTTS: ev sahibi {s.btts_home_scoreless} qolsuz / {s.btts_home_no_btts} qol-qol yox / {s.btts_home_lost} məğlub / "
        f"{s.btts_home_lost_of}-dən {s.btts_home_lost_min} məğlub / əmsal &lt;{fmt_num(s.btts_home_max_odds)} / xG &gt;{fmt_num(s.btts_home_min_xg)}; "
        f"qonaq {s.btts_away_scoreless} qolsuz / {s.btts_away_no_btts} qol-qol yox / {s.btts_away_lost} məğlub / "
        f"{s.btts_away_lost_of}-dən {s.btts_away_lost_min} məğlub / əmsal &lt;{fmt_num(s.btts_away_max_odds)} / "
        f"xG &gt;{fmt_num(s.btts_away_min_xg)}; h2h son {s.btts_h2h_last}-dən ≥{s.btts_h2h_min} qol-qol\n"
        f"Seriya: ≥{s.streak_min} ardıcıl qol-qol yox, son {s.streak_lookback} oyunda maksimum olmalı"
        f"{', əvvəl də olmalı' if s.streak_require_previous else ''}\n"
        f"Yoldaşlıq oyunları nəzərə alınmır: {'bəli' if s.ignore_friendlies else 'xeyr'}\n"
        f"Yalnız statistikalı liqalar: {'bəli' if s.only_leagues_with_stats else 'xeyr'}\n"
        f"Kənar sözlər: {esc(', '.join(s.exclude_keywords) or '—')}\n"
        f"Yalnız bu liqalar: {esc(', '.join(s.include_keywords) or 'hamısı')}\n"
        f"Gündəlik hesabat: {s.daily_time or 'söndürülüb'} ({s.timezone})\n"
        f"Abunəçi sayı: {len(load_subscribers())}\n"
        f"Paralel sorğu: {s.workers}, fasilə: {s.min_request_interval}s\n"
        f"curl_cffi: {'var' if HAVE_CFFI else 'yoxdur'}"
    )


@dp.message(Command("kes_temizle"))
async def cmd_clear_cache(message: Message) -> None:
    if not allowed(message):
        return
    n = cache.clear()
    await message.answer(f"🧹 Keş təmizləndi ({n} yazı).")


# ---- gündəlik hesabat ----------------------------------------------------------

async def daily_job(bot: Bot, dates: list[date] | None = None) -> bool:
    """Analiz edib abunəçilərə göndərir. Uğurlu olubsa True."""
    targets = recipients()
    if not targets:
        log.warning("Gündəlik hesabat: göndəriləcək chat yoxdur (/abune və ya TELEGRAM_CHAT_ID).")
        return False
    if analysis_lock.locked():
        log.warning("Gündəlik hesabat: artıq analiz gedir, bu dəfə ötürülür.")
        return False
    async with analysis_lock:
        try:
            result = await run_analysis(dates)
        except Exception as exc:
            log.exception("Gündəlik analiz xətası")
            for chat_id in targets:
                try:
                    await send_with_retry(bot, chat_id, f"❌ Gündəlik analiz xəta ilə bitdi:\n<code>{esc(exc)}</code>")
                except Exception:
                    log.exception("Xəta mesajı göndərilmədi: %s", chat_id)
            return False
        ok = True
        for chat_id in targets:
            try:
                await send_reports(bot, chat_id, result)
            except Exception:
                ok = False
                log.exception("Hesabat göndərilmədi: %s", chat_id)
        return ok


# ---- giriş nöqtələri ----------------------------------------------------------

async def main_polling() -> None:
    bot = make_bot()
    await bot.set_my_commands(
        [
            BotCommand(command="analiz", description="xG analizi (bugün, sabah, bazar)"),
            BotCommand(command="abune", description="Gündəlik hesabata abunə ol"),
            BotCommand(command="abune_legv", description="Abunəlikdən çıx"),
            BotCommand(command="ayarlar", description="Cari parametrlər"),
            BotCommand(command="kes_temizle", description="Keşi təmizlə"),
            BotCommand(command="komek", description="Kömək"),
        ]
    )

    if settings.daily_time:
        try:
            hh, mm = (int(x) for x in settings.daily_time.split(":"))
        except ValueError:
            raise SystemExit(f"DAILY_TIME formatı səhvdir: {settings.daily_time!r} (nümunə: 09:00)")
        scheduler = AsyncIOScheduler(timezone=settings.timezone)
        scheduler.add_job(
            daily_job, CronTrigger(hour=hh, minute=mm), args=[bot], misfire_grace_time=3600
        )
        scheduler.start()
        log.info("Gündəlik hesabat planlaşdırıldı: %02d:%02d %s", hh, mm, settings.timezone)

    log.info("Bot işə düşdü (curl_cffi: %s)", "var" if HAVE_CFFI else "yoxdur")
    await bot.delete_webhook(drop_pending_updates=True)
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


async def main_once(dates: list[date] | None) -> bool:
    if not recipients():
        log.warning("Göndəriləcək chat yoxdur — nəticə ekrana yazılır.")
        result = await run_analysis(dates)
        print("\n\n".join(format_reports(result, settings)))
        return True
    bot = make_bot()
    try:
        return await daily_job(bot, dates)
    finally:
        await bot.session.close()


def _parse_cli() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="xG Telegram botu")
    parser.add_argument("--once", action="store_true", help="bir dəfə analiz et, göndər və çıx")
    parser.add_argument(
        "--tarix", action="append", default=[], metavar="YYYY-MM-DD",
        help="--once üçün konkret tarix (bir neçə dəfə yazmaq olar); boşdursa bugün+sabah+bazar",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_cli()
    if args.once:
        chosen = [date.fromisoformat(d) for d in args.tarix] or None
        ok = asyncio.run(main_once(chosen))
        sys.exit(0 if ok else 1)      # GitHub Actions / cron xətanı qırmızı göstərsin
    else:
        asyncio.run(main_polling())
