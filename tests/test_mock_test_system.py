"""
Automated Test Suite — Simplified File-Based Mock Test System (Section 19.13):
1. Only 3 categories (Reading, Writing, Listening) & zero fake seed tests.
2. Exact public user messages with [TEST_NAME], @n0omg, [USER_ID], and https://t.me/n0omg.
3. Protected telegram_file_id NEVER exposed to public callers.
4. Simple 5-button Admin Mock Test panel & 3-step upload workflow.
5. Manual delivery & /give_mock TEST_ID USER_ID validation (valid, unknown user, blocked bot, duplicate).
6. Soft delete preserves historical delivery records while removing test from public catalog.
"""
import asyncio
import sys
import types
from pathlib import Path
from types import SimpleNamespace

from services.mock_test_service import (
    ADMIN_SUPPORT_URL,
    ADMIN_SUPPORT_USERNAME,
    MOCK_TEST_CATEGORIES,
    MockTestManager,
)


def _import_mock_handler_safely():
    """Import handlers.mock_test even in stdlib-only local environments without python-telegram-bot/sqlalchemy."""
    try:
        import handlers.mock_test as hm
        return hm
    except ModuleNotFoundError:
        class _Btn:
            def __init__(self, text: str, callback_data: str | None = None, url: str | None = None):
                self.text = text
                self.callback_data = callback_data
                self.url = url

        class _Markup:
            def __init__(self, inline_keyboard):
                self.inline_keyboard = inline_keyboard

        tg = types.ModuleType("telegram")
        tg.InlineKeyboardButton = _Btn  # type: ignore[attr-defined]
        tg.InlineKeyboardMarkup = _Markup  # type: ignore[attr-defined]
        tg.Update = object  # type: ignore[attr-defined]

        tg_err = types.ModuleType("telegram.error")
        tg_err.TelegramError = type("TelegramError", (Exception,), {})  # type: ignore[attr-defined]
        tg_err.BadRequest = type("BadRequest", (tg_err.TelegramError,), {})  # type: ignore[attr-defined]
        tg_err.Forbidden = type("Forbidden", (tg_err.TelegramError,), {})  # type: ignore[attr-defined]

        tg_ext = types.ModuleType("telegram.ext")
        tg_ext.ContextTypes = SimpleNamespace(DEFAULT_TYPE=object)  # type: ignore[attr-defined]

        db_pkg = sys.modules.get("database") or types.ModuleType("database")
        db_crud = types.ModuleType("database.crud")
        db_db = types.ModuleType("database.db")
        db_db.get_session = lambda: None  # type: ignore[attr-defined]
        setattr(db_pkg, "crud", db_crud)

        sys.modules.setdefault("telegram", tg)
        sys.modules.setdefault("telegram.error", tg_err)
        sys.modules.setdefault("telegram.ext", tg_ext)
        sys.modules.setdefault("database", db_pkg)
        sys.modules.setdefault("database.crud", db_crud)
        sys.modules.setdefault("database.db", db_db)

        import handlers.mock_test as hm
        return hm


def test_only_three_categories_and_zero_fake_seed_tests() -> None:
    assert MOCK_TEST_CATEGORIES == ("Reading", "Writing", "Listening")
    tmp_path = Path("data/.test_tmp_simple_mock.json")
    if tmp_path.exists():
        tmp_path.unlink()
    try:
        mgr = MockTestManager(local_state_path=tmp_path)
        counts = mgr.list_public_categories_local()
        assert counts == {"Reading": 0, "Writing": 0, "Listening": 0}
        assert mgr.list_public_tests_by_category_local("Reading") == []
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


def test_public_keyboards_and_verbatim_uzbek_messages() -> None:
    hm = _import_mock_handler_safely()
    kb = hm.build_public_categories_keyboard({"Reading": 2, "Writing": 1, "Listening": 0}, lang="uz")
    btn_texts = [btn.text for row in kb.inline_keyboard for btn in row]
    assert btn_texts == [
        "📖 Reading (2)",
        "✍️ Writing (1)",
        "🎧 Listening (0)",
        "🔙 Orqaga",
    ]

    detail = hm.build_public_test_detail_text("Cambridge Reading Test #1", 777123456, lang="uz")
    assert "📄 Mock Test: <b>Cambridge Reading Test #1</b>" in detail
    assert "Mock Test haqida batafsil ma’lumot olish uchun admin bilan bog‘laning." in detail
    assert f"ADMIN: {ADMIN_SUPPORT_USERNAME}" in detail
    assert "🆔 Sizning Telegram ID raqamingiz: <code>777123456</code>" in detail

    notif = hm.build_user_delivery_notification("Cambridge Reading Test #1", lang="uz")
    assert "🎉 Sizga yangi Mock Test taqdim etildi!" in notif
    assert "📄 Mock Test: <b>Cambridge Reading Test #1</b>" in notif
    assert "Marhamat, faylingizni yuklab oling." in notif


def test_simple_admin_panel_has_only_5_buttons() -> None:
    hm = _import_mock_handler_safely()
    kb = hm.build_admin_mock_panel_keyboard()
    btn_texts = [btn.text for row in kb.inline_keyboard for btn in row]
    assert btn_texts == [
        "➕ Mock Test qo‘shish",
        "📤 Foydalanuvchiga Mock Test berish",
        "📚 Yuklangan Mock Testlar",
        "🗑 Mock Testni o‘chirish",
        "🔙 Orqaga",
    ]
    assert len(btn_texts) == 5


def test_three_step_upload_file_protection_and_soft_delete() -> None:
    tmp_path = Path("data/.test_tmp_simple_mock_2.json")
    if tmp_path.exists():
        tmp_path.unlink()
    try:
        mgr = MockTestManager(local_state_path=tmp_path)
        created = mgr.create_mock_test_local(
            admin_id=1001,
            title="IELTS Academic Reading Pack A",
            category="Reading",
            telegram_file_id="SECRET_FILE_ID_XYZ",
            file_type="document",
            file_name="reading_a.pdf",
        )
        assert created["id"] == 1
        assert created["category"] == "Reading"

        pub_list = mgr.list_public_tests_by_category_local("Reading")
        assert len(pub_list) == 1
        assert pub_list[0]["title"] == "IELTS Academic Reading Pack A"
        assert "telegram_file_id" not in pub_list[0]

        pub_detail = mgr.get_public_test_detail_local(1)
        assert pub_detail is not None
        assert "telegram_file_id" not in pub_detail

        mgr.record_delivery_local(1001, 555001, 1, "delivered")
        assert mgr.has_successful_delivery_local(555001, 1) is True

        assert mgr.soft_delete_test_local(1001, 1) is True
        assert mgr.list_public_tests_by_category_local("Reading") == []
        assert mgr.has_successful_delivery_local(555001, 1) is True
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


def test_direct_delivery_validation_and_duplicate_prevention() -> None:
    hm = _import_mock_handler_safely()
    from services.mock_test_service import mock_test_manager

    sent_messages: list[tuple[int, str]] = []
    sent_docs: list[tuple[int, str]] = []
    recorded: list[tuple[int, int, str]] = []
    delivered_pairs: set[tuple[int, int]] = set()

    class _FakeBot:
        async def send_message(self, chat_id: int, text: str, parse_mode: str = "HTML"):
            sent_messages.append((chat_id, text))

        async def send_document(self, chat_id: int, document: str, caption: str = "", parse_mode: str = "HTML"):
            sent_docs.append((chat_id, document))

    orig_get_test = mock_test_manager.get_admin_test_by_id_pg
    orig_has_deliv = mock_test_manager.has_already_delivered_pg
    orig_rec = mock_test_manager.record_delivery_and_grant_access_pg
    orig_crud = hm.crud

    async def _fake_get_test(_s, tid):
        if tid == 1:
            return {
                "id": 1,
                "title": "Listening Mock #1",
                "category": "Listening",
                "telegram_file_id": "TG_DOC_123",
                "file_type": "document",
            }
        return None

    async def _fake_has_deliv(_s, uid, tid):
        return (uid, tid) in delivered_pairs

    async def _fake_rec(session, admin_id, user_id, mock_test_id, delivery_status, error_message=None):
        recorded.append((user_id, mock_test_id, delivery_status))
        if delivery_status == "delivered":
            delivered_pairs.add((user_id, mock_test_id))

    async def _fake_get_user(_s, uid):
        if uid == 999111:
            return SimpleNamespace(user_id=999111, username="student1", full_name="Ali")
        return None

    async def _fake_get_lang(_s, _uid):
        return "uz"

    try:
        mock_test_manager.get_admin_test_by_id_pg = _fake_get_test
        mock_test_manager.has_already_delivered_pg = _fake_has_deliv
        mock_test_manager.record_delivery_and_grant_access_pg = _fake_rec
        hm.crud = SimpleNamespace(
            get_user_by_telegram_id=_fake_get_user,
            get_user_language=_fake_get_lang,
        )

        bot = _FakeBot()

        # 1. Unknown user rejected cleanly
        ok_bad, msg_bad = asyncio.run(
            hm.execute_mock_test_delivery(bot, SimpleNamespace(), 1001, 1, 123456)
        )
        assert ok_bad is False and "bazada topilmadi" in msg_bad

        # 2. Valid user receives notification + actual file
        ok_good, msg_good = asyncio.run(
            hm.execute_mock_test_delivery(bot, SimpleNamespace(), 1001, 1, 999111)
        )
        assert ok_good is True
        assert "muvaffaqiyatli yuborildi" in msg_good
        assert len(sent_messages) == 1 and sent_messages[0][0] == 999111
        assert len(sent_docs) == 1 and sent_docs[0] == (999111, "TG_DOC_123")
        assert recorded[-1] == (999111, 1, "delivered")

        # 3. Duplicate delivery prevented!
        ok_dup, msg_dup = asyncio.run(
            hm.execute_mock_test_delivery(bot, SimpleNamespace(), 1001, 1, 999111)
        )
        assert ok_dup is False and "Takroriy yuborish bloklandi" in msg_dup
    finally:
        mock_test_manager.get_admin_test_by_id_pg = orig_get_test
        mock_test_manager.has_already_delivered_pg = orig_has_deliv
        mock_test_manager.record_delivery_and_grant_access_pg = orig_rec
        hm.crud = orig_crud
