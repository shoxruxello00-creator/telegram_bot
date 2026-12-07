import asyncio
import html
import logging
from datetime import date
from telegram import Bot
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from database import crud
from database.models import Vocabulary
from services.ai_vocabulary_generator import GenerationResult, ai_generator

logger = logging.getLogger(__name__)

# Per-date lock to guarantee concurrent startup/scheduler/user requests
# NEVER trigger duplicate daily lesson generation or duplicate notifications.
_LESSON_DATE_LOCKS: dict[date, asyncio.Lock] = {}


def _get_lock_for_date(target_date: date) -> asyncio.Lock:
    lock = _LESSON_DATE_LOCKS.get(target_date)
    if lock is None:
        lock = asyncio.Lock()
        _LESSON_DATE_LOCKS[target_date] = lock
    return lock


async def notify_admins(bot: Bot | None, message_html: str) -> None:
    if bot is None:
        return
    admin_ids = set(settings.ADMIN_IDS)
    if settings.ADMIN_ID:
        admin_ids.add(settings.ADMIN_ID)
    for admin_id in admin_ids:
        if not admin_id:
            continue
        try:
            await bot.send_message(
                chat_id=admin_id,
                text=message_html,
                parse_mode="HTML",
            )
        except Exception as exc:
            logger.warning("Could not send alert to admin %s: %s", admin_id, exc)


async def ensure_daily_lesson(
    session: AsyncSession,
    target_date: date | None = None,
    bot: Bot | None = None,
) -> tuple[list[Vocabulary], GenerationResult | None]:
    """
    Retrieve the 10 vocabulary items for `target_date`.
    If not yet created in PostgreSQL, automatically runs the 3/3/2/2 generator once
    under a per-date asyncio.Lock. Idempotent across restarts and concurrent calls.
    Never claims success before 10/10 items are committed to PostgreSQL.
    """
    lesson_date = target_date or settings.today()
    existing_words = await crud.get_daily_lesson_words(session, lesson_date)
    if existing_words:
        return existing_words, None

    lock = _get_lock_for_date(lesson_date)
    async with lock:
        # Re-check inside lock for strict idempotency
        existing_words = await crud.get_daily_lesson_words(session, lesson_date)
        if existing_words:
            return existing_words, None

        gen_result = await ai_generator.generate_daily_lesson(
            session=session,
            target_date=lesson_date,
            word_count=settings.DAILY_WORD_COUNT,
            bot=bot,
        )

        if not gen_result.success:
            reserve_stats = await crud.get_reserve_detailed_stats(session)
            cats = reserve_stats["category_counts"]
            alert_text = (
                f"🚨 <b>AI Vocabulary Generator Ogohlantirishi</b>\n\n"
                f"📅 Sana: <b>{lesson_date}</b>\n"
                f"❌ Holat: <b>{html.escape(gen_result.status)}</b>\n"
                f"🔢 Topilgan noyob so‘zlar: <b>{gen_result.generated_count}/{settings.DAILY_WORD_COUNT}</b>\n"
                f"♻️ Rad etilgan takrorlar: <b>{gen_result.rejected_duplicates}</b>\n"
                f"🚫 Rad etilgan phrasal verblar: <b>{gen_result.rejected_phrasal_verbs}</b>\n"
                f"🔄 Qayta urinishlar: <b>{gen_result.retry_count}</b>\n"
                f"🏦 Haqiqiy yaroqli zaxira: <b>{reserve_stats['eligible_unused']} ta</b> "
                f"(Adj: {cats['adjective']} | Verb: {cats['verb']} | Noun: {cats['noun']} | Expr: {cats['expression']})\n"
                f"⚠️ Xato: <code>{html.escape(str(gen_result.error_message or 'Unknown'))}</code>\n\n"
                f"<i>✅ Qisman topilgan yaroqli so‘zlar qoralamada saqlandi; eski so‘zlar takrorlanmadi.</i>"
            )
            await notify_admins(bot, alert_text)
            return [], gen_result

        words = await crud.get_daily_lesson_words(session, lesson_date)
        if gen_result.status in {"FALLBACK_RESERVE", "FALLBACK_OFFLINE"} and bot is not None:
            reserve_stats = await crud.get_reserve_detailed_stats(session)
            cats = reserve_stats["category_counts"]
            note_text = (
                f"ℹ️ <b>Kunlik dars zaxiradan muvaffaqiyatli tayyorlandi ({lesson_date})</b>\n\n"
                f"🔹 Holat: <b>{html.escape(gen_result.status)}</b>\n"
                f"📚 Saqlangan noyob so‘zlar: <b>{len(words)}/10</b> "
                f"(3 Adj / 3 Verb / 2 Noun / 2 Expr | 0 Phrasal Verb)\n"
                f"🏦 Qolgan yaroqli zaxira: <b>{reserve_stats['eligible_unused']} ta</b> "
                f"(~{reserve_stats['days_available_3322']} kunlik | "
                f"Adj: {cats['adjective']}, Verb: {cats['verb']}, Noun: {cats['noun']}, Expr: {cats['expression']})\n"
                f"ℹ️ Sabab: <code>{html.escape(str(gen_result.error_message or 'Reserve mode')[:180])}</code>"
            )
            await notify_admins(bot, note_text)

        return words, gen_result
