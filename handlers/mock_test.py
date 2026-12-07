import html
import logging
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest, Forbidden, TelegramError
from telegram.ext import ContextTypes

from database import crud
from database.db import get_session
from services.mock_test_service import (
    ADMIN_SUPPORT_URL,
    ADMIN_SUPPORT_USERNAME,
    MOCK_TEST_CATEGORIES,
    mock_test_manager,
)

logger = logging.getLogger(__name__)

# In-memory lightweight wizard state for authorized admins (file/title/delivery flow)
_ADMIN_MOCK_STATE: dict[int, dict[str, Any]] = {}

CATEGORY_ICONS: dict[str, str] = {
    "Reading": "📖",
    "Writing": "✍️",
    "Listening": "🎧",
}


# ==============================================================================
# TRILINGUAL TEXT HELPERS (UZ / RU / EN)
# ==============================================================================


def _prompt_choose_category(lang: str) -> str:
    if lang == "ru":
        return "📚 <b>Какой Mock Test вам нужен?</b>"
    if lang == "en":
        return "📚 <b>Which Mock Test do you need?</b>"
    return "📚 <b>Sizga qanday Mock Test kerak?</b>"


def _empty_category_text(lang: str) -> str:
    if lang == "ru":
        return "Пока в этой категории нет доступных Mock Test."
    if lang == "en":
        return "There are no Mock Tests available in this category yet."
    return "Hozircha ushbu turkumda Mock Test mavjud emas."


def _back_label(lang: str) -> str:
    if lang == "ru":
        return "🔙 Назад"
    if lang == "en":
        return "🔙 Back"
    return "🔙 Orqaga"


def _write_admin_label(lang: str) -> str:
    if lang == "ru":
        return "💬 НАПИСАТЬ АДМИНУ"
    if lang == "en":
        return "💬 CONTACT ADMIN"
    return "💬 ADMINGA YOZISH"


def build_public_test_detail_text(test_name: str, user_id: int, lang: str = "uz") -> str:
    safe_name = html.escape(test_name)
    if lang == "ru":
        return (
            f"📄 Mock Test: <b>{safe_name}</b>\n\n"
            f"Для получения подробной информации о Mock Test свяжитесь с администратором.\n\n"
            f"ADMIN: {ADMIN_SUPPORT_USERNAME}\n\n"
            f"🆔 Ваш Telegram ID: <code>{user_id}</code>"
        )
    if lang == "en":
        return (
            f"📄 Mock Test: <b>{safe_name}</b>\n\n"
            f"To get more details about this Mock Test, please contact the admin.\n\n"
            f"ADMIN: {ADMIN_SUPPORT_USERNAME}\n\n"
            f"🆔 Your Telegram ID: <code>{user_id}</code>"
        )
    # Exact verbatim Uzbek template required by Section 19.3
    return (
        f"📄 Mock Test: <b>{safe_name}</b>\n\n"
        f"Mock Test haqida batafsil ma’lumot olish uchun admin bilan bog‘laning.\n\n"
        f"ADMIN: {ADMIN_SUPPORT_USERNAME}\n\n"
        f"🆔 Sizning Telegram ID raqamingiz: <code>{user_id}</code>"
    )


def build_user_delivery_notification(test_name: str, lang: str = "uz") -> str:
    safe_name = html.escape(test_name)
    if lang == "ru":
        return (
            f"🎉 Вам предоставлен новый Mock Test!\n\n"
            f"📄 Mock Test: <b>{safe_name}</b>\n\n"
            f"Пожалуйста, скачайте ваш файл."
        )
    if lang == "en":
        return (
            f"🎉 You have been granted a new Mock Test!\n\n"
            f"📄 Mock Test: <b>{safe_name}</b>\n\n"
            f"Please download your file below."
        )
    # Exact verbatim Uzbek template required by Section 19.6
    return (
        f"🎉 Sizga yangi Mock Test taqdim etildi!\n\n"
        f"📄 Mock Test: <b>{safe_name}</b>\n\n"
        f"Marhamat, faylingizni yuklab oling."
    )


# ==============================================================================
# KEYBOARDS (PUBLIC + SIMPLE 5-BUTTON ADMIN PANEL)
# ==============================================================================


def build_public_categories_keyboard(
    counts: dict[str, int], lang: str = "uz"
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for cat in MOCK_TEST_CATEGORIES:
        icon = CATEGORY_ICONS.get(cat, "📄")
        cnt = counts.get(cat, 0)
        rows.append(
            [
                InlineKeyboardButton(
                    f"{icon} {cat} ({cnt})",
                    callback_data=f"mock:cat:{cat}",
                )
            ]
        )
    rows.append(
        [InlineKeyboardButton(_back_label(lang), callback_data="mock:back_main")]
    )
    return InlineKeyboardMarkup(rows)


def build_admin_mock_panel_keyboard() -> InlineKeyboardMarkup:
    """Strictly ONLY the 5 required buttons (Section 19.4)."""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "➕ Mock Test qo‘shish", callback_data="adm_mock:add"
                )
            ],
            [
                InlineKeyboardButton(
                    "📤 Foydalanuvchiga Mock Test berish",
                    callback_data="adm_mock:deliver",
                )
            ],
            [
                InlineKeyboardButton(
                    "📚 Yuklangan Mock Testlar", callback_data="adm_mock:list"
                )
            ],
            [
                InlineKeyboardButton(
                    "🗑 Mock Testni o‘chirish", callback_data="adm_mock:delete_menu"
                )
            ],
            [InlineKeyboardButton("🔙 Orqaga", callback_data="admin:home")],
        ]
    )


# ==============================================================================
# SHARED DIRECT FILE DELIVERY HELPER (BUTTON FLOW + /give_mock COMMAND)
# ==============================================================================


async def execute_mock_test_delivery(
    bot: Any,
    session: Any,
    admin_id: int,
    test_id: int,
    target_user_id: int,
) -> tuple[bool, str]:
    """
    Validate test & user, prevent duplicate delivery, send the exact notification
    AND actual Telegram file to `target_user_id`, log delivery in PostgreSQL,
    and return `(ok, admin_report_html)`.
    """
    test = await mock_test_manager.get_admin_test_by_id_pg(session, test_id)
    if test is None:
        return False, f"⚠️ <b>ID #{test_id}</b> raqamli faol Mock Test topilmadi."

    target_user = await crud.get_user_by_telegram_id(session, target_user_id)
    if target_user is None:
        return (
            False,
            f"⚠️ <code>{target_user_id}</code> Telegram ID bazada topilmadi.\n"
            f"Foydalanuvchi avval botga kirib <code>/start</code> bosgan bo‘lishi kerak.",
        )

    already_sent = await mock_test_manager.has_already_delivered_pg(
        session, target_user_id, test_id
    )
    if already_sent:
        return (
            False,
            f"ℹ️ <b>{html.escape(test['title'])}</b> (ID #{test_id}) ushbu foydalanuvchiga "
            f"(<code>{target_user_id}</code>) avval muvaffaqiyatli yuborilgan. Takroriy yuborish bloklandi.",
        )

    target_lang = await crud.get_user_language(session, target_user_id)
    notif_text = build_user_delivery_notification(test["title"], lang=target_lang)
    fid = test["telegram_file_id"]
    ftype = (test.get("file_type") or "document").lower()

    try:
        await bot.send_message(
            chat_id=target_user_id,
            text=notif_text,
            parse_mode="HTML",
        )
        caption = f"📄 <b>{html.escape(test['title'])}</b> ({html.escape(test['category'])})"
        if ftype == "audio":
            await bot.send_audio(
                chat_id=target_user_id,
                audio=fid,
                caption=caption,
                parse_mode="HTML",
            )
        elif ftype == "voice":
            await bot.send_voice(
                chat_id=target_user_id,
                voice=fid,
                caption=caption,
                parse_mode="HTML",
            )
        else:
            await bot.send_document(
                chat_id=target_user_id,
                document=fid,
                caption=caption,
                parse_mode="HTML",
            )
    except Forbidden as exc:
        err_msg = f"Foydalanuvchi botni bloklagan: {exc}"
        await mock_test_manager.record_delivery_and_grant_access_pg(
            session=session,
            admin_id=admin_id,
            user_id=target_user_id,
            mock_test_id=test_id,
            delivery_status="failed",
            error_message=err_msg,
        )
        return (
            False,
            f"❌ <b>Yuborib bo‘lmadi!</b>\nFoydalanuvchi (<code>{target_user_id}</code>) botni bloklagan.",
        )
    except (BadRequest, TelegramError) as exc:
        err_msg = f"Telegram xatosi: {exc}"
        await mock_test_manager.record_delivery_and_grant_access_pg(
            session=session,
            admin_id=admin_id,
            user_id=target_user_id,
            mock_test_id=test_id,
            delivery_status="failed",
            error_message=err_msg,
        )
        return (
            False,
            f"❌ <b>Telegram yuborish xatosi!</b>\n<code>{html.escape(str(exc)[:180])}</code>",
        )
    except Exception as exc:
        err_msg = f"Kutilmagan xato: {exc}"
        await mock_test_manager.record_delivery_and_grant_access_pg(
            session=session,
            admin_id=admin_id,
            user_id=target_user_id,
            mock_test_id=test_id,
            delivery_status="failed",
            error_message=err_msg,
        )
        return (
            False,
            f"❌ <b>Yuborishda xatolik:</b> <code>{html.escape(str(exc)[:180])}</code>",
        )

    await mock_test_manager.record_delivery_and_grant_access_pg(
        session=session,
        admin_id=admin_id,
        user_id=target_user_id,
        mock_test_id=test_id,
        delivery_status="delivered",
    )
    uname = (
        f"@{html.escape(target_user.username)}"
        if target_user.username
        else html.escape(target_user.full_name)
    )
    return (
        True,
        f"✅ <b>Mock Test muvaffaqiyatli yuborildi!</b>\n\n"
        f"📄 Test: <b>{html.escape(test['title'])}</b> (ID #{test_id})\n"
        f"📚 Turkum: <b>{html.escape(test['category'])}</b>\n"
        f"👤 Qabul qiluvchi: <b>{uname}</b> (<code>{target_user_id}</code>)\n"
        f"📎 Fayl foydalanuvchining shaxsiy chatiga yetkazildi.",
    )


# ==============================================================================
# PUBLIC USER HANDLERS (📝 MOCK TEST)
# ==============================================================================


async def show_mock_test_catalog(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    if not update.effective_user or not update.message:
        return
    user_id = update.effective_user.id
    async with get_session() as session:
        lang = await crud.get_user_language(session, user_id)
        counts = await mock_test_manager.get_public_category_counts_pg(session)

    await update.message.reply_text(
        text=_prompt_choose_category(lang),
        parse_mode="HTML",
        reply_markup=build_public_categories_keyboard(counts, lang=lang),
    )


async def mock_user_callback_handler(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    if not query or not query.data or not update.effective_user:
        return

    user_id = update.effective_user.id
    data = query.data

    async with get_session() as session:
        lang = await crud.get_user_language(session, user_id)

        if data in {"mock:catalog", "mock:home"}:
            await query.answer()
            counts = await mock_test_manager.get_public_category_counts_pg(session)
            await query.edit_message_text(
                text=_prompt_choose_category(lang),
                parse_mode="HTML",
                reply_markup=build_public_categories_keyboard(counts, lang=lang),
            )
            return

        if data == "mock:back_main":
            await query.answer()
            try:
                await query.delete_message()
            except Exception:
                await query.edit_message_text(
                    text="🏠 Asosiy menyudan kerakli bo‘limni tanlang."
                )
            return

        if data.startswith("mock:cat:"):
            cat = data.split(":", 2)[2]
            if cat not in MOCK_TEST_CATEGORIES:
                await query.answer("⚠️ Noto‘g‘ri turkum.", show_alert=True)
                return
            await query.answer()
            tests = await mock_test_manager.list_public_tests_by_category_pg(
                session, cat
            )
            icon = CATEGORY_ICONS.get(cat, "📄")
            rows: list[list[InlineKeyboardButton]] = []
            if not tests:
                text = (
                    f"{icon} <b>{html.escape(cat)} Mock Test</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"{html.escape(_empty_category_text(lang))}"
                )
            else:
                text = (
                    f"{icon} <b>{html.escape(cat)} Mock Test</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"Quyidagi Mock Testlardan birini tanlang:"
                )
                if lang == "ru":
                    text = (
                        f"{icon} <b>{html.escape(cat)} Mock Test</b>\n"
                        f"━━━━━━━━━━━━━━━━━━━━\n"
                        f"Выберите один из доступных Mock Test:"
                    )
                elif lang == "en":
                    text = (
                        f"{icon} <b>{html.escape(cat)} Mock Test</b>\n"
                        f"━━━━━━━━━━━━━━━━━━━━\n"
                        f"Select an available Mock Test below:"
                    )
                for t in tests:
                    rows.append(
                        [
                            InlineKeyboardButton(
                                f"📄 {t['title'][:48]}",
                                callback_data=f"mock:view:{t['id']}:{cat}",
                            )
                        ]
                    )

            rows.append(
                [InlineKeyboardButton(_back_label(lang), callback_data="mock:catalog")]
            )
            await query.edit_message_text(
                text=text,
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(rows),
            )
            return

        if data.startswith("mock:view:"):
            parts = data.split(":")
            tid = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
            back_cat = parts[3] if len(parts) > 3 and parts[3] in MOCK_TEST_CATEGORIES else None
            test = await mock_test_manager.get_public_test_detail_pg(session, tid)
            if test is None:
                await query.answer("⚠️ Mock Test topilmadi.", show_alert=True)
                return

            await query.answer()
            text = build_public_test_detail_text(test["title"], user_id, lang=lang)
            back_cb = f"mock:cat:{back_cat or test['category']}"
            kb = InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            _write_admin_label(lang),
                            url=ADMIN_SUPPORT_URL,
                        )
                    ],
                    [InlineKeyboardButton(_back_label(lang), callback_data=back_cb)],
                ]
            )
            await query.edit_message_text(
                text=text, parse_mode="HTML", reply_markup=kb
            )
            return


# ==============================================================================
# ADMIN COMMAND: /give_mock TEST_ID USER_ID (SECTION 19.7)
# ==============================================================================


async def give_mock_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    if not update.effective_user or not update.message:
        return
    admin_id = update.effective_user.id
    async with get_session() as session:
        role = await crud.get_admin_role(session, admin_id)
        if role is None:
            await update.message.reply_text("⛔ Sizda admin huquqi yo‘q.")
            return

        args = context.args or []
        if len(args) != 2 or not args[0].isdigit() or not args[1].isdigit():
            await update.message.reply_text(
                "ℹ️ <b>Foydalanish tartibi:</b>\n"
                "<code>/give_mock TEST_ID USER_ID</code>\n\n"
                "Misol: <code>/give_mock 1 123456789</code>",
                parse_mode="HTML",
            )
            return

        test_id = int(args[0])
        target_user_id = int(args[1])
        _, report_html = await execute_mock_test_delivery(
            bot=context.bot,
            session=session,
            admin_id=admin_id,
            test_id=test_id,
            target_user_id=target_user_id,
        )
        await update.message.reply_text(text=report_html, parse_mode="HTML")


# ==============================================================================
# SIMPLE ADMIN MOCK TEST HANDLERS (5 BUTTONS + 3-STEP ADD + DELIVERY)
# ==============================================================================


async def admin_mock_callback_handler(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    if not query or not query.data or not update.effective_user:
        return

    admin_id = update.effective_user.id
    async with get_session() as session:
        role = await crud.get_admin_role(session, admin_id)

    if role is None:
        await query.answer("⛔ Sizda admin huquqi yo‘q!", show_alert=True)
        return

    data = query.data

    if data == "adm_mock:home":
        _ADMIN_MOCK_STATE.pop(admin_id, None)
        await query.answer()
        await query.edit_message_text(
            text=(
                "📝 <b>MOCK TEST BOSHQARUVI</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "Kerakli amalni tanlang:"
            ),
            parse_mode="HTML",
            reply_markup=build_admin_mock_panel_keyboard(),
        )
        return

    # 1. ➕ Mock Test qo‘shish — STEP 1: Ask for file
    if data == "adm_mock:add":
        await query.answer()
        _ADMIN_MOCK_STATE[admin_id] = {"step": "add_file"}
        await query.edit_message_text(
            text="📎 <b>Mock Test faylini yuboring.</b>\n\n<i>(PDF/hujjat yoki audio fayl)</i>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("❌ Bekor qilish", callback_data="adm_mock:home")]]
            ),
        )
        return

    # 3-step Add Mock Test — STEP 3: Category chosen -> save & publish immediately!
    if data.startswith("adm_mock:add_cat:"):
        cat = data.split(":", 2)[2]
        st = _ADMIN_MOCK_STATE.get(admin_id)
        if not st or st.get("step") != "add_category" or cat not in MOCK_TEST_CATEGORIES:
            await query.answer("⚠️ Ma’lumot topilmadi, qaytadan boshlang.", show_alert=True)
            return

        async with get_session() as session:
            created = await mock_test_manager.create_mock_test_pg(
                session=session,
                admin_id=admin_id,
                title=st["title"],
                category=cat,
                telegram_file_id=st["file_id"],
                file_type=st["file_type"],
                file_name=st.get("file_name"),
            )
        _ADMIN_MOCK_STATE.pop(admin_id, None)
        await query.answer("✅ Mock Test qo‘shildi!")
        await query.edit_message_text(
            text=(
                f"✅ <b>Mock Test muvaffaqiyatli qo‘shildi!</b>\n\n"
                f"🆔 ID: <code>{created['id']}</code>\n"
                f"📄 Nomi: <b>{html.escape(created['title'])}</b>\n"
                f"📚 Turkum: <b>{html.escape(created['category'])}</b>"
            ),
            parse_mode="HTML",
            reply_markup=build_admin_mock_panel_keyboard(),
        )
        return

    # 2. 📤 Foydalanuvchiga Mock Test berish — select test
    if data == "adm_mock:deliver":
        _ADMIN_MOCK_STATE.pop(admin_id, None)
        await query.answer()
        async with get_session() as session:
            tests = await mock_test_manager.list_admin_uploaded_tests_pg(session)

        if not tests:
            await query.edit_message_text(
                text="📭 Hozircha yuklangan Mock Testlar yo‘q. Avval Mock Test qo‘shing.",
                parse_mode="HTML",
                reply_markup=build_admin_mock_panel_keyboard(),
            )
            return

        rows = [
            [
                InlineKeyboardButton(
                    f"#{t['id']} {CATEGORY_ICONS.get(t['category'], '📄')} {t['title'][:40]}",
                    callback_data=f"adm_mock:deliver_pick:{t['id']}",
                )
            ]
            for t in tests
        ]
        rows.append([InlineKeyboardButton("🔙 Orqaga", callback_data="adm_mock:home")])
        await query.edit_message_text(
            text="📤 <b>Qaysi Mock Testni foydalanuvchiga yubormoqchisiz?</b>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    if data.startswith("adm_mock:deliver_pick:"):
        tid = int(data.split(":")[2])
        await query.answer()
        _ADMIN_MOCK_STATE[admin_id] = {"step": "deliver_user_id", "test_id": tid}
        await query.edit_message_text(
            text="👤 <b>Mock Test yuboriladigan foydalanuvchining Telegram ID raqamini yozing.</b>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("❌ Bekor qilish", callback_data="adm_mock:home")]]
            ),
        )
        return

    if data.startswith("adm_mock:deliver_confirm:"):
        parts = data.split(":")
        tid = int(parts[2])
        target_uid = int(parts[3])
        _ADMIN_MOCK_STATE.pop(admin_id, None)
        await query.answer("📤 Yuborilmoqda...")
        async with get_session() as session:
            _, report_html = await execute_mock_test_delivery(
                bot=context.bot,
                session=session,
                admin_id=admin_id,
                test_id=tid,
                target_user_id=target_uid,
            )
        await query.edit_message_text(
            text=report_html,
            parse_mode="HTML",
            reply_markup=build_admin_mock_panel_keyboard(),
        )
        return

    # 3. 📚 Yuklangan Mock Testlar
    if data == "adm_mock:list":
        await query.answer()
        async with get_session() as session:
            tests = await mock_test_manager.list_admin_uploaded_tests_pg(session)

        if not tests:
            text = "📚 <b>Yuklangan Mock Testlar</b>\n━━━━━━━━━━━━━━━━━━━━\n<i>Hozircha yuklangan Mock Test yo‘q.</i>"
            kb = InlineKeyboardMarkup(
                [[InlineKeyboardButton("🔙 Orqaga", callback_data="adm_mock:home")]]
            )
        else:
            lines = [
                f"• <b>ID #{t['id']}</b> | {CATEGORY_ICONS.get(t['category'], '📄')} <b>{html.escape(t['category'])}</b> — {html.escape(t['title'])}"
                for t in tests
            ]
            text = (
                f"📚 <b>Yuklangan Mock Testlar ({len(tests)} ta)</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                + "\n".join(lines)
                + "\n\n<i>Faylni ko‘rish uchun quyidan testni tanlang:</i>"
            )
            rows = [
                [
                    InlineKeyboardButton(
                        f"👁 #{t['id']} {t['title'][:40]}",
                        callback_data=f"adm_mock:inspect:{t['id']}",
                    )
                ]
                for t in tests
            ]
            rows.append([InlineKeyboardButton("🔙 Orqaga", callback_data="adm_mock:home")])
            kb = InlineKeyboardMarkup(rows)

        await query.edit_message_text(text=text, parse_mode="HTML", reply_markup=kb)
        return

    if data.startswith("adm_mock:inspect:"):
        tid = int(data.split(":")[2])
        async with get_session() as session:
            test = await mock_test_manager.get_admin_test_by_id_pg(session, tid)
        if test is None:
            await query.answer("⚠️ Mock Test topilmadi.", show_alert=True)
            return

        await query.answer("📎 Fayl yuborilmoqda...")
        fid = test["telegram_file_id"]
        ftype = (test.get("file_type") or "document").lower()
        caption = f"👁 <b>ID #{test['id']}</b> | {html.escape(test['category'])} — <b>{html.escape(test['title'])}</b>"
        try:
            if ftype == "audio":
                await context.bot.send_audio(
                    chat_id=admin_id, audio=fid, caption=caption, parse_mode="HTML"
                )
            elif ftype == "voice":
                await context.bot.send_voice(
                    chat_id=admin_id, voice=fid, caption=caption, parse_mode="HTML"
                )
            else:
                await context.bot.send_document(
                    chat_id=admin_id, document=fid, caption=caption, parse_mode="HTML"
                )
        except Exception as exc:
            await context.bot.send_message(
                chat_id=admin_id,
                text=f"⚠️ Faylni ko‘rishda xatolik: <code>{html.escape(str(exc)[:180])}</code>",
                parse_mode="HTML",
            )
        return

    # 4. 🗑 Mock Testni o‘chirish (Soft Delete)
    if data == "adm_mock:delete_menu":
        await query.answer()
        async with get_session() as session:
            tests = await mock_test_manager.list_admin_uploaded_tests_pg(session)

        if not tests:
            await query.edit_message_text(
                text="🗑 <b>O‘chirish uchun faol Mock Test mavjud emas.</b>",
                parse_mode="HTML",
                reply_markup=build_admin_mock_panel_keyboard(),
            )
            return

        rows = [
            [
                InlineKeyboardButton(
                    f"🗑 #{t['id']} [{t['category']}] {t['title'][:36]}",
                    callback_data=f"adm_mock:delete_ask:{t['id']}",
                )
            ]
            for t in tests
        ]
        rows.append([InlineKeyboardButton("🔙 Orqaga", callback_data="adm_mock:home")])
        await query.edit_message_text(
            text="🗑 <b>O‘chirmoqchi bo‘lgan Mock Testni tanlang:</b>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    if data.startswith("adm_mock:delete_ask:"):
        tid = int(data.split(":")[2])
        async with get_session() as session:
            test = await mock_test_manager.get_admin_test_by_id_pg(session, tid)
        if test is None:
            await query.answer("⚠️ Mock Test topilmadi.", show_alert=True)
            return
        await query.answer()
        await query.edit_message_text(
            text=(
                f"🗑 <b>Mock Testni o‘chirishni tasdiqlaysizmi?</b>\n\n"
                f"🆔 ID: <code>{test['id']}</code>\n"
                f"📄 Nomi: <b>{html.escape(test['title'])}</b>\n"
                f"📚 Turkum: <b>{html.escape(test['category'])}</b>\n\n"
                f"<i>(Eski yetkazib berish yozuvlari saqlanib qoladi.)</i>"
            ),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            "✅ Ha, o‘chirish",
                            callback_data=f"adm_mock:delete_confirm:{test['id']}",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            "❌ Bekor qilish", callback_data="adm_mock:home"
                        )
                    ],
                ]
            ),
        )
        return

    if data.startswith("adm_mock:delete_confirm:"):
        tid = int(data.split(":")[2])
        async with get_session() as session:
            ok, title = await mock_test_manager.soft_delete_test_pg(
                session, admin_id, tid
            )
        if not ok:
            await query.answer("⚠️ Mock Test topilmadi.", show_alert=True)
            return
        await query.answer("🗑 O‘chirildi!")
        await query.edit_message_text(
            text=f"✅ <b>Mock Test o‘chirildi:</b> {html.escape(title or str(tid))}",
            parse_mode="HTML",
            reply_markup=build_admin_mock_panel_keyboard(),
        )
        return


# ==============================================================================
# ADMIN MESSAGE INPUT ROUTER (FILE UPLOAD, TEST NAME, TARGET USER ID)
# ==============================================================================


async def handle_admin_mock_input(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> bool:
    if not update.effective_user or not update.message:
        return False

    admin_id = update.effective_user.id
    st = _ADMIN_MOCK_STATE.get(admin_id)
    if not st:
        return False

    async with get_session() as session:
        role = await crud.get_admin_role(session, admin_id)
    if role is None:
        _ADMIN_MOCK_STATE.pop(admin_id, None)
        return False

    msg = update.message
    step = st.get("step")

    # Step 1: Upload single document / audio / voice file
    if step == "add_file":
        file_id: str | None = None
        file_type = "document"
        file_name: str | None = None

        if msg.document:
            file_id = msg.document.file_id
            file_type = "document"
            file_name = msg.document.file_name
        elif msg.audio:
            file_id = msg.audio.file_id
            file_type = "audio"
            file_name = msg.audio.file_name or msg.audio.title
        elif msg.voice:
            file_id = msg.voice.file_id
            file_type = "voice"
            file_name = "voice_recording.ogg"

        if not file_id:
            await msg.reply_text(
                "⚠️ Iltimos, hujjat (PDF/DOCX) yoki audio fayl yuboring.\n"
                "📎 <b>Mock Test faylini yuboring.</b>",
                parse_mode="HTML",
            )
            return True

        st["file_id"] = file_id
        st["file_type"] = file_type
        st["file_name"] = file_name
        st["step"] = "add_name"

        # Step 2: Ask for Mock Test name
        await msg.reply_text(
            text="✏️ <b>Mock Test nomini yozing.</b>",
            parse_mode="HTML",
        )
        return True

    # Step 2: Enter Mock Test name
    if step == "add_name":
        title = (msg.text or "").strip()
        if not title:
            await msg.reply_text("✏️ Iltimos, Mock Test nomini matn ko‘rinishida yozing.")
            return True
        st["title"] = title[:255]
        st["step"] = "add_category"

        # Step 3: Choose category (ONLY 3 buttons)
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("📖 Reading", callback_data="adm_mock:add_cat:Reading")],
                [InlineKeyboardButton("✍️ Writing", callback_data="adm_mock:add_cat:Writing")],
                [InlineKeyboardButton("🎧 Listening", callback_data="adm_mock:add_cat:Listening")],
            ]
        )
        await msg.reply_text(
            text="📚 <b>Mock Test turkumini tanlang.</b>",
            parse_mode="HTML",
            reply_markup=kb,
        )
        return True

    # Manual delivery: Enter target user Telegram ID
    if step == "deliver_user_id":
        raw_uid = (msg.text or "").strip()
        if not raw_uid.isdigit():
            await msg.reply_text(
                "⚠️ Telegram ID faqat raqamlardan iborat bo‘lishi kerak. Qaytadan yozing:"
            )
            return True

        target_uid = int(raw_uid)
        tid = int(st["test_id"])

        async with get_session() as session:
            target_user = await crud.get_user_by_telegram_id(session, target_uid)
            test = await mock_test_manager.get_admin_test_by_id_pg(session, tid)

        if test is None:
            _ADMIN_MOCK_STATE.pop(admin_id, None)
            await msg.reply_text("⚠️ Tanlangan Mock Test topilmadi.")
            return True

        if target_user is None:
            await msg.reply_text(
                f"⚠️ <code>{target_uid}</code> Telegram ID bazada topilmadi.\n"
                f"Foydalanuvchi avval botga kirib <code>/start</code> bosgan bo‘lishi kerak. Boshqa ID kiriting:",
                parse_mode="HTML",
            )
            return True

        _ADMIN_MOCK_STATE.pop(admin_id, None)
        uname = (
            f"@{html.escape(target_user.username)}"
            if target_user.username
            else html.escape(target_user.full_name)
        )
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        "✅ YUBORISH",
                        callback_data=f"adm_mock:deliver_confirm:{tid}:{target_uid}",
                    )
                ],
                [InlineKeyboardButton("❌ Bekor qilish", callback_data="adm_mock:home")],
            ]
        )
        await msg.reply_text(
            text=(
                f"📤 <b>Mock Test yuborishni tasdiqlang</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"📄 Test: <b>{html.escape(test['title'])}</b> (ID #{tid})\n"
                f"📚 Turkum: <b>{html.escape(test['category'])}</b>\n"
                f"👤 Foydalanuvchi: <b>{uname}</b> (<code>{target_uid}</code>)"
            ),
            parse_mode="HTML",
            reply_markup=kb,
        )
        return True

    return False
