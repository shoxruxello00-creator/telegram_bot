import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

ROOT_DIR = Path(__file__).resolve().parent.parent
LOCAL_MOCK_STATE_PATH = ROOT_DIR / "data" / ".local_mock_tests.json"

ADMIN_SUPPORT_USERNAME = "@n0omg"
ADMIN_SUPPORT_URL = "https://t.me/n0omg"

# Strictly ONLY 3 simplified categories (Section 19)
MOCK_TEST_CATEGORIES: tuple[str, ...] = (
    "Reading",
    "Writing",
    "Listening",
)


def normalize_mock_category(raw_cat: str) -> str:
    cleaned = (raw_cat or "").strip().lower()
    if cleaned.startswith("read"):
        return "Reading"
    if cleaned.startswith("writ"):
        return "Writing"
    if cleaned.startswith("listen"):
        return "Listening"
    raise ValueError(f"Unsupported mock test category '{raw_cat}'. Must be Reading, Writing, or Listening.")


class MockTestManager:
    """
    Simplified File-Based IELTS Mock Test Manager (Section 19):
    - NO prices, descriptions, durations, question counts, preview images, online exams, or fake seed tests.
    - Stores ONLY uploaded file (`telegram_file_id`, `file_type`, `file_name`), `title`, and `category`
      (Reading | Writing | Listening).
    - Protects `telegram_file_id` from public responses; exposes it ONLY to authorized admins or during
      validated direct delivery.
    - Soft-deletes tests (`is_active = FALSE`, `is_published = FALSE`) while preserving historical
      access & delivery records.
    """

    def __init__(self, local_state_path: Path | None = None) -> None:
        self._local_path = local_state_path or LOCAL_MOCK_STATE_PATH

    # ------------------------------------------------------------------
    # LOCAL FALLBACK STORE (FOR MINI APP DEV & UNIT TESTS WITHOUT PG)
    # ------------------------------------------------------------------

    def _load_local_state(self) -> dict[str, Any]:
        if self._local_path.exists():
            try:
                data = json.loads(self._local_path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("tests"), list):
                    return data
            except Exception:
                pass
        return {
            "next_test_id": 1,
            "tests": [],
            "access": [],
            "deliveries": [],
            "admin_logs": [],
        }

    def _save_local_state(self, state: dict[str, Any]) -> None:
        try:
            self._local_path.parent.mkdir(parents=True, exist_ok=True)
            self._local_path.write_text(
                json.dumps(state, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            logger.debug("Could not persist local mock test state: %s", exc)

    def create_mock_test_local(
        self,
        admin_id: int,
        title: str,
        category: str,
        telegram_file_id: str,
        file_type: str = "document",
        file_name: str | None = None,
    ) -> dict[str, Any]:
        norm_cat = normalize_mock_category(category)
        clean_title = (title or "").strip()[:255]
        if not clean_title:
            raise ValueError("Mock test title cannot be empty.")
        if not (telegram_file_id or "").strip():
            raise ValueError("Mock test file_id is required.")

        state = self._load_local_state()
        tid = int(state.get("next_test_id", 1))
        state["next_test_id"] = tid + 1
        rec = {
            "id": tid,
            "title": clean_title,
            "category": norm_cat,
            "telegram_file_id": telegram_file_id.strip(),
            "file_type": (file_type or "document").strip().lower(),
            "file_name": (file_name or "").strip()[:255] or None,
            "is_published": True,
            "is_active": True,
            "created_by": int(admin_id),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        state["tests"].append(rec)
        state.setdefault("admin_logs", []).append(
            {
                "admin_id": int(admin_id),
                "mock_test_id": tid,
                "action": "create_mock_test",
                "details": f"{clean_title} ({norm_cat})",
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        self._save_local_state(state)
        return rec

    def list_public_categories_local(self) -> dict[str, int]:
        state = self._load_local_state()
        counts = {c: 0 for c in MOCK_TEST_CATEGORIES}
        for t in state.get("tests", []):
            if t.get("is_active", True) and t.get("is_published", True):
                cat = t.get("category")
                if cat in counts:
                    counts[cat] += 1
        return counts

    def list_public_tests_by_category_local(self, category: str) -> list[dict[str, Any]]:
        norm_cat = normalize_mock_category(category)
        state = self._load_local_state()
        out: list[dict[str, Any]] = []
        for t in state.get("tests", []):
            if (
                t.get("is_active", True)
                and t.get("is_published", True)
                and t.get("category") == norm_cat
            ):
                # NEVER expose telegram_file_id in public responses!
                out.append(
                    {
                        "id": int(t["id"]),
                        "title": t["title"],
                        "category": t["category"],
                        "file_type": t.get("file_type", "document"),
                    }
                )
        return out

    def get_public_test_detail_local(self, mock_test_id: int) -> dict[str, Any] | None:
        state = self._load_local_state()
        for t in state.get("tests", []):
            if (
                int(t["id"]) == int(mock_test_id)
                and t.get("is_active", True)
                and t.get("is_published", True)
            ):
                return {
                    "id": int(t["id"]),
                    "title": t["title"],
                    "category": t["category"],
                    "file_type": t.get("file_type", "document"),
                }
        return None

    def get_admin_test_local(self, mock_test_id: int) -> dict[str, Any] | None:
        state = self._load_local_state()
        for t in state.get("tests", []):
            if int(t["id"]) == int(mock_test_id) and t.get("is_active", True):
                return dict(t)
        return None

    def list_admin_tests_local(self) -> list[dict[str, Any]]:
        state = self._load_local_state()
        return [dict(t) for t in state.get("tests", []) if t.get("is_active", True)]

    def soft_delete_test_local(self, admin_id: int, mock_test_id: int) -> bool:
        state = self._load_local_state()
        for t in state.get("tests", []):
            if int(t["id"]) == int(mock_test_id) and t.get("is_active", True):
                t["is_active"] = False
                t["is_published"] = False
                state.setdefault("admin_logs", []).append(
                    {
                        "admin_id": int(admin_id),
                        "mock_test_id": int(mock_test_id),
                        "action": "soft_delete_mock_test",
                        "details": t["title"],
                        "created_at": datetime.now(timezone.utc).isoformat(),
                    }
                )
                self._save_local_state(state)
                return True
        return False

    def has_successful_delivery_local(self, user_id: int, mock_test_id: int) -> bool:
        state = self._load_local_state()
        for d in state.get("deliveries", []):
            if (
                int(d.get("user_id", 0)) == int(user_id)
                and int(d.get("mock_test_id", 0)) == int(mock_test_id)
                and d.get("delivery_status") == "delivered"
            ):
                return True
        return False

    def record_delivery_local(
        self,
        admin_id: int,
        user_id: int,
        mock_test_id: int,
        delivery_status: str,
        error_message: str | None = None,
    ) -> dict[str, Any]:
        state = self._load_local_state()
        now_iso = datetime.now(timezone.utc).isoformat()
        rec = {
            "mock_test_id": int(mock_test_id),
            "user_id": int(user_id),
            "delivered_by": int(admin_id),
            "delivery_status": delivery_status,
            "error_message": error_message,
            "delivered_at": now_iso,
        }
        state.setdefault("deliveries", []).append(rec)
        if delivery_status == "delivered":
            existing_acc = next(
                (
                    a
                    for a in state.setdefault("access", [])
                    if int(a["user_id"]) == int(user_id)
                    and int(a["mock_test_id"]) == int(mock_test_id)
                ),
                None,
            )
            if existing_acc is None:
                state["access"].append(
                    {
                        "user_id": int(user_id),
                        "mock_test_id": int(mock_test_id),
                        "granted_by": int(admin_id),
                        "is_active": True,
                        "granted_at": now_iso,
                    }
                )
            else:
                existing_acc["is_active"] = True
        self._save_local_state(state)
        return rec

    # ------------------------------------------------------------------
    # POSTGRESQL OPERATIONS (PRODUCTION SOURCE OF TRUTH)
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_file_info_from_pg_test(test_obj: Any) -> tuple[str | None, str, str | None]:
        """
        Retrieve primary Telegram file_id, file_type, and file_name from `mock_tests`,
        falling back gracefully to legacy `mock_test_files` rows so previously uploaded
        admin files remain 100% preserved!
        """
        fid = getattr(test_obj, "telegram_file_id", None)
        ftype = getattr(test_obj, "file_type", None) or "document"
        fname = getattr(test_obj, "file_name", None)
        if fid:
            return str(fid), str(ftype), fname
        files = getattr(test_obj, "files", None) or []
        for f in files:
            if getattr(f, "telegram_file_id", None):
                return (
                    str(f.telegram_file_id),
                    str(getattr(f, "file_type", "document") or "document"),
                    getattr(f, "file_name", None),
                )
        return None, str(ftype), fname

    async def create_mock_test_pg(
        self,
        session: Any,
        admin_id: int,
        title: str,
        category: str,
        telegram_file_id: str,
        file_type: str = "document",
        file_name: str | None = None,
    ) -> dict[str, Any]:
        from database.models import MockTest, MockTestAdminLog

        norm_cat = normalize_mock_category(category)
        clean_title = (title or "").strip()[:255]
        if not clean_title:
            raise ValueError("Mock test title cannot be empty.")
        if not (telegram_file_id or "").strip():
            raise ValueError("Mock test file_id is required.")

        mt = MockTest(
            title=clean_title,
            category=norm_cat,
            description="",
            price_uzs=0,
            duration_minutes=60,
            questions_count=0,
            telegram_file_id=telegram_file_id.strip(),
            file_type=(file_type or "document").strip().lower(),
            file_name=(file_name or "").strip()[:255] or None,
            is_published=True,
            is_active=True,
            created_by=int(admin_id),
        )
        session.add(mt)
        await session.flush()

        session.add(
            MockTestAdminLog(
                admin_id=int(admin_id),
                mock_test_id=mt.id,
                action="create_mock_test",
                details=f"{clean_title} ({norm_cat})",
            )
        )
        await session.commit()
        await session.refresh(mt)
        return {
            "id": mt.id,
            "title": mt.title,
            "category": mt.category,
            "telegram_file_id": mt.telegram_file_id,
            "file_type": mt.file_type,
            "file_name": mt.file_name,
        }

    async def get_public_category_counts_pg(self, session: Any) -> dict[str, int]:
        """
        Count ONLY real uploaded active Mock Tests in PostgreSQL across the 3 categories
        (Reading, Writing, Listening). Never includes fake seed tests without files.
        """
        from sqlalchemy import select
        from sqlalchemy.orm import selectinload
        from database.models import MockTest

        stmt = (
            select(MockTest)
            .options(selectinload(MockTest.files))
            .where(
                MockTest.is_active.is_(True),
                MockTest.is_published.is_(True),
                MockTest.category.in_(MOCK_TEST_CATEGORIES),
            )
        )
        rows = list((await session.execute(stmt)).scalars().all())
        counts = {c: 0 for c in MOCK_TEST_CATEGORIES}
        for mt in rows:
            fid, _, _ = self._extract_file_info_from_pg_test(mt)
            if fid:
                counts[mt.category] = counts.get(mt.category, 0) + 1
        return counts

    async def list_public_tests_by_category_pg(
        self, session: Any, category: str
    ) -> list[dict[str, Any]]:
        """
        List actual uploaded active tests in `category` from PostgreSQL.
        NEVER includes `telegram_file_id` in public output!
        """
        from sqlalchemy import select
        from sqlalchemy.orm import selectinload
        from database.models import MockTest

        norm_cat = normalize_mock_category(category)
        stmt = (
            select(MockTest)
            .options(selectinload(MockTest.files))
            .where(
                MockTest.is_active.is_(True),
                MockTest.is_published.is_(True),
                MockTest.category == norm_cat,
            )
            .order_by(MockTest.id)
        )
        rows = list((await session.execute(stmt)).scalars().all())
        result: list[dict[str, Any]] = []
        for mt in rows:
            fid, ftype, _ = self._extract_file_info_from_pg_test(mt)
            if not fid:
                continue
            result.append(
                {
                    "id": mt.id,
                    "title": mt.title,
                    "category": mt.category,
                    "file_type": ftype,
                }
            )
        return result

    async def get_public_test_detail_pg(
        self, session: Any, mock_test_id: int
    ) -> dict[str, Any] | None:
        from sqlalchemy import select
        from sqlalchemy.orm import selectinload
        from database.models import MockTest

        stmt = (
            select(MockTest)
            .options(selectinload(MockTest.files))
            .where(
                MockTest.id == int(mock_test_id),
                MockTest.is_active.is_(True),
                MockTest.is_published.is_(True),
            )
        )
        mt = (await session.execute(stmt)).scalar_one_or_none()
        if mt is None:
            return None
        fid, ftype, _ = self._extract_file_info_from_pg_test(mt)
        if not fid:
            return None
        return {
            "id": mt.id,
            "title": mt.title,
            "category": mt.category,
            "file_type": ftype,
        }

    async def list_admin_uploaded_tests_pg(self, session: Any) -> list[dict[str, Any]]:
        """Admin-only list of uploaded active Mock Tests with file metadata."""
        from sqlalchemy import select
        from sqlalchemy.orm import selectinload
        from database.models import MockTest

        stmt = (
            select(MockTest)
            .options(selectinload(MockTest.files))
            .where(MockTest.is_active.is_(True))
            .order_by(MockTest.id)
        )
        rows = list((await session.execute(stmt)).scalars().all())
        out: list[dict[str, Any]] = []
        for mt in rows:
            fid, ftype, fname = self._extract_file_info_from_pg_test(mt)
            if not fid:
                continue
            out.append(
                {
                    "id": mt.id,
                    "title": mt.title,
                    "category": mt.category,
                    "telegram_file_id": fid,
                    "file_type": ftype,
                    "file_name": fname,
                    "created_at": mt.created_at.isoformat() if mt.created_at else None,
                }
            )
        return out

    async def get_admin_test_by_id_pg(
        self, session: Any, mock_test_id: int
    ) -> dict[str, Any] | None:
        from sqlalchemy import select
        from sqlalchemy.orm import selectinload
        from database.models import MockTest

        stmt = (
            select(MockTest)
            .options(selectinload(MockTest.files))
            .where(
                MockTest.id == int(mock_test_id),
                MockTest.is_active.is_(True),
            )
        )
        mt = (await session.execute(stmt)).scalar_one_or_none()
        if mt is None:
            return None
        fid, ftype, fname = self._extract_file_info_from_pg_test(mt)
        if not fid:
            return None
        return {
            "id": mt.id,
            "title": mt.title,
            "category": mt.category,
            "telegram_file_id": fid,
            "file_type": ftype,
            "file_name": fname,
        }

    async def soft_delete_test_pg(
        self, session: Any, admin_id: int, mock_test_id: int
    ) -> tuple[bool, str | None]:
        """
        Soft-delete a Mock Test (`is_active = FALSE`, `is_published = FALSE`) while
        preserving historical `mock_test_access` and `mock_test_deliveries` records.
        """
        from sqlalchemy import select
        from database.models import MockTest, MockTestAdminLog

        stmt = select(MockTest).where(
            MockTest.id == int(mock_test_id),
            MockTest.is_active.is_(True),
        )
        mt = (await session.execute(stmt)).scalar_one_or_none()
        if mt is None:
            return False, None

        title = mt.title
        mt.is_active = False
        mt.is_published = False
        session.add(
            MockTestAdminLog(
                admin_id=int(admin_id),
                mock_test_id=mt.id,
                action="soft_delete_mock_test",
                details=title,
            )
        )
        await session.commit()
        return True, title

    async def has_already_delivered_pg(
        self, session: Any, user_id: int, mock_test_id: int
    ) -> bool:
        from sqlalchemy import select
        from database.models import MockTestDelivery

        stmt = (
            select(MockTestDelivery.id)
            .where(
                MockTestDelivery.user_id == int(user_id),
                MockTestDelivery.mock_test_id == int(mock_test_id),
                MockTestDelivery.delivery_status == "delivered",
            )
            .limit(1)
        )
        return (await session.execute(stmt)).scalar_one_or_none() is not None

    async def record_delivery_and_grant_access_pg(
        self,
        session: Any,
        admin_id: int,
        user_id: int,
        mock_test_id: int,
        delivery_status: str,
        error_message: str | None = None,
    ) -> None:
        from sqlalchemy import select
        from database.models import MockTestAccess, MockTestAdminLog, MockTestDelivery

        session.add(
            MockTestDelivery(
                mock_test_id=int(mock_test_id),
                user_id=int(user_id),
                delivered_by=int(admin_id),
                delivery_status=delivery_status,
                error_message=error_message[:300] if error_message else None,
            )
        )

        if delivery_status == "delivered":
            acc_stmt = select(MockTestAccess).where(
                MockTestAccess.user_id == int(user_id),
                MockTestAccess.mock_test_id == int(mock_test_id),
            )
            acc = (await session.execute(acc_stmt)).scalar_one_or_none()
            if acc is None:
                session.add(
                    MockTestAccess(
                        user_id=int(user_id),
                        mock_test_id=int(mock_test_id),
                        granted_by=int(admin_id),
                        access_type="admin_delivery",
                        access_reason="Manual admin Mock Test delivery",
                        duration_label="Permanent",
                        is_active=True,
                    )
                )
            else:
                acc.is_active = True
                acc.granted_by = int(admin_id)
                acc.revoked_at = None
                acc.revoked_by = None

        session.add(
            MockTestAdminLog(
                admin_id=int(admin_id),
                target_user_id=int(user_id),
                mock_test_id=int(mock_test_id),
                action=f"deliver_mock_{delivery_status}",
                details=error_message[:200] if error_message else "File sent via Telegram Bot API",
            )
        )
        await session.commit()


mock_test_manager = MockTestManager()
