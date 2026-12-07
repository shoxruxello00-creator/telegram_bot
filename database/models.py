from datetime import date, datetime
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Vocabulary(Base):
    __tablename__ = "vocabulary"
    __table_args__ = (
        UniqueConstraint("normalized_expression", name="uq_vocabulary_normalized_expression"),
        CheckConstraint("correct_option >= 0 AND correct_option <= 3", name="ck_vocabulary_correct_option"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    simple_word: Mapped[str] = mapped_column(String(255), nullable=False)
    advanced_word: Mapped[str] = mapped_column(String(255), nullable=False)
    normalized_expression: Mapped[str] = mapped_column(
        String(255), nullable=False, unique=True, index=True
    )
    translation_uz: Mapped[str] = mapped_column(Text, nullable=False)
    translation_ru: Mapped[str] = mapped_column(Text, nullable=False)
    definition_en: Mapped[str] = mapped_column(Text, nullable=False)
    basic_example_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    example_en: Mapped[str] = mapped_column(Text, nullable=False)
    example_uz: Mapped[str] = mapped_column(Text, nullable=False)
    example_ru: Mapped[str] = mapped_column(Text, nullable=False)
    cefr_level: Mapped[str] = mapped_column(String(32), nullable=False, default="B2–C1")
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="adjective")
    part_of_speech: Mapped[str | None] = mapped_column(String(32), nullable=True)
    speaking_example_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    writing_example_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    usage_explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    contextual_restrictions: Mapped[str | None] = mapped_column(Text, nullable=True)
    publication_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="published"
    )
    ielts_usage: Mapped[str | None] = mapped_column(
        String(128), nullable=True, default="Writing Task 2 & Speaking Part 3"
    )
    source_name: Mapped[str] = mapped_column(
        String(128), nullable=False, default="Cambridge Dictionary"
    )
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)

    # A/B/C/D Quiz fields associated with this vocabulary item
    quiz_question_uz: Mapped[str | None] = mapped_column(Text, nullable=True)
    quiz_question_ru: Mapped[str | None] = mapped_column(Text, nullable=True)
    quiz_question_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    option_a: Mapped[str] = mapped_column(String(255), nullable=False)
    option_b: Mapped[str] = mapped_column(String(255), nullable=False)
    option_c: Mapped[str] = mapped_column(String(255), nullable=False)
    option_d: Mapped[str] = mapped_column(String(255), nullable=False)
    correct_option: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    def get_options(self) -> list[str]:
        return [self.option_a, self.option_b, self.option_c, self.option_d]


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, nullable=False, unique=True, index=True
    )
    username: Mapped[str | None] = mapped_column(String(128), nullable=True)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False, default="Learner")
    xp: Mapped[int] = mapped_column(Integer, nullable=False, default=0, index=True)
    streak: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    best_streak: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_quiz_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    total_quizzes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_correct: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_questions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    settings: Mapped["UserSettings"] = relationship(
        "UserSettings", back_populates="user", uselist=False, cascade="all, delete-orphan"
    )


class UserSettings(Base):
    __tablename__ = "user_settings"
    __table_args__ = (
        CheckConstraint(
            "language_code IN ('uz', 'ru', 'en')",
            name="ck_user_settings_language_code",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    language_code: Mapped[str] = mapped_column(String(5), nullable=False, default="uz")
    reminders_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    broadcast_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    daily_goal: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    user: Mapped["User"] = relationship("User", back_populates="settings")


class DailyLesson(Base):
    __tablename__ = "daily_lessons"
    __table_args__ = (
        UniqueConstraint("lesson_date", name="uq_daily_lessons_lesson_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lesson_date: Mapped[date] = mapped_column(
        Date, nullable=False, unique=True, index=True
    )
    vocabulary_ids: Mapped[list[int]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    items: Mapped[list["DailyLessonItem"]] = relationship(
        "DailyLessonItem",
        back_populates="lesson",
        cascade="all, delete-orphan",
        order_by="DailyLessonItem.position",
    )


class DailyLessonItem(Base):
    """
    Join table enforcing at the relational level that each daily vocabulary item
    can NEVER be assigned to more than one daily lesson (UNIQUE vocabulary_id).
    """

    __tablename__ = "daily_lesson_items"
    __table_args__ = (
        UniqueConstraint("vocabulary_id", name="uq_daily_lesson_items_vocabulary_id"),
        UniqueConstraint("lesson_id", "position", name="uq_daily_lesson_items_lesson_pos"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lesson_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("daily_lessons.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    vocabulary_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("vocabulary.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)

    lesson: Mapped["DailyLesson"] = relationship("DailyLesson", back_populates="items")
    vocabulary: Mapped["Vocabulary"] = relationship("Vocabulary")


class UserDailyProgress(Base):
    __tablename__ = "user_daily_progress"
    __table_args__ = (
        UniqueConstraint("user_id", "lesson_date", name="uq_user_daily_progress_user_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    lesson_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    is_memorized: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    earned_xp: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    memorized_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class UserLearnedWord(Base):
    __tablename__ = "user_learned_words"
    __table_args__ = (
        UniqueConstraint("user_id", "vocabulary_id", name="uq_user_learned_words_user_vocab"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    vocabulary_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("vocabulary.id", ondelete="CASCADE"),
        nullable=False,
    )
    learned_date: Mapped[date] = mapped_column(Date, nullable=False)
    is_correct_in_quiz: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class GenerationLog(Base):
    __tablename__ = "generation_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lesson_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    generation_status: Mapped[str] = mapped_column(String(32), nullable=False)
    generated_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rejected_duplicates: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


# ==============================================================================
# REFERRAL & REWARDS SYSTEM MODELS (Section 8)
# ==============================================================================


class Referral(Base):
    __tablename__ = "referrals"
    __table_args__ = (
        UniqueConstraint("referred_user_id", name="uq_referrals_referred_user_id"),
        CheckConstraint(
            "status IN ('pending', 'confirmed', 'rejected')",
            name="ck_referrals_status",
        ),
        CheckConstraint(
            "referrer_user_id <> referred_user_id",
            name="ck_referrals_no_self_referral",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    referrer_user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    referred_user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending", index=True
    )
    is_suspicious: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    suspicion_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class ReferralReward(Base):
    __tablename__ = "referral_rewards"
    __table_args__ = (
        UniqueConstraint("user_id", "milestone", name="uq_referral_rewards_user_milestone"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    reward_type: Mapped[str] = mapped_column(String(64), nullable=False)
    milestone: Mapped[int] = mapped_column(Integer, nullable=False)
    unlocked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    claimed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class BonusPack(Base):
    __tablename__ = "bonus_packs"
    __table_args__ = (
        UniqueConstraint("pack_type", name="uq_bonus_packs_pack_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    pack_type: Mapped[str] = mapped_column(
        String(64), nullable=False, unique=True, index=True
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    required_referrals: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, index=True
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ready")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    words: Mapped[list["BonusPackWord"]] = relationship(
        "BonusPackWord",
        back_populates="pack",
        cascade="all, delete-orphan",
        order_by="BonusPackWord.position",
    )


class BonusPackWord(Base):
    __tablename__ = "bonus_pack_words"
    __table_args__ = (
        UniqueConstraint("pack_id", "vocabulary_id", name="uq_bonus_pack_words_pack_vocab"),
        UniqueConstraint("pack_id", "position", name="uq_bonus_pack_words_pack_pos"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    pack_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("bonus_packs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    vocabulary_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("vocabulary.id", ondelete="CASCADE"),
        nullable=False,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)

    pack: Mapped["BonusPack"] = relationship("BonusPack", back_populates="words")
    vocabulary: Mapped["Vocabulary"] = relationship("Vocabulary")


class UserBonusProgress(Base):
    __tablename__ = "user_bonus_progress"
    __table_args__ = (
        UniqueConstraint("user_id", "pack_id", name="uq_user_bonus_progress_user_pack"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    pack_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("bonus_packs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    completed_words: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completed_quizzes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


# ==============================================================================
# MULTI-ADMIN & ADMIN BROADCAST SYSTEM MODELS (Section 16)
# ==============================================================================


class AdminRecord(Base):
    __tablename__ = "admins"
    __table_args__ = (
        UniqueConstraint("telegram_id", name="uq_admins_telegram_id"),
        CheckConstraint(
            "role IN ('super_admin', 'moderator')",
            name="ck_admins_role",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(
        BigInteger, nullable=False, unique=True, index=True
    )
    role: Mapped[str] = mapped_column(
        String(32), nullable=False, default="moderator"
    )
    added_by: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class Broadcast(Base):
    __tablename__ = "broadcasts"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'cancelled', 'failed')",
            name="ck_broadcasts_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_by: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    source_chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="text"
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending", index=True
    )
    total_recipients: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    success_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class BroadcastRecipient(Base):
    __tablename__ = "broadcast_recipients"
    __table_args__ = (
        UniqueConstraint(
            "broadcast_id", "user_id", name="uq_broadcast_recipients_broadcast_user"
        ),
        CheckConstraint(
            "status IN ('pending', 'sent', 'failed', 'skipped')",
            name="ck_broadcast_recipients_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    broadcast_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("broadcasts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending", index=True
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class UserJourneyProgress(Base):
    __tablename__ = "user_journey_progress"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "node_id", name="uq_user_journey_progress_user_node"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    node_id: Mapped[str] = mapped_column(String(64), nullable=False)
    stars: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    best_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class UserGameRun(Base):
    __tablename__ = "user_game_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    game_mode: Mapped[str] = mapped_column(String(64), nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    earned_xp: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    played_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


# ==============================================================================
# PERMANENT VOCABULARY ARCHIVE & ADMIN MEMORIZATION SYSTEM MODELS
# ==============================================================================


class VocabularyArchive(Base):
    __tablename__ = "vocabulary_archive"
    __table_args__ = (
        UniqueConstraint(
            "normalized_expression", name="uq_vocabulary_archive_normalized"
        ),
        CheckConstraint(
            "correct_option >= 0 AND correct_option <= 3",
            name="ck_vocabulary_archive_correct_opt",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    vocabulary_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("vocabulary.id", ondelete="SET NULL"), nullable=True
    )
    normalized_expression: Mapped[str] = mapped_column(
        String(255), nullable=False, unique=True, index=True
    )
    basic_expression: Mapped[str] = mapped_column(String(255), nullable=False)
    advanced_expression: Mapped[str] = mapped_column(String(255), nullable=False)
    translation_uz: Mapped[str] = mapped_column(Text, nullable=False)
    translation_ru: Mapped[str | None] = mapped_column(Text, nullable=True)
    definition_en: Mapped[str] = mapped_column(Text, nullable=False)
    basic_example_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    example_en: Mapped[str] = mapped_column(Text, nullable=False)
    example_uz: Mapped[str | None] = mapped_column(Text, nullable=True)
    example_ru: Mapped[str | None] = mapped_column(Text, nullable=True)
    usage_context: Mapped[str] = mapped_column(
        String(128), nullable=False, default="Writing Task 2 & Speaking Part 3"
    )
    cefr_level: Mapped[str] = mapped_column(
        String(32), nullable=False, default="B2–C1"
    )
    category: Mapped[str] = mapped_column(
        String(64), nullable=False, default="everyday_upgrade", index=True
    )
    part_of_speech: Mapped[str | None] = mapped_column(String(32), nullable=True)
    speaking_example_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    writing_example_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    usage_explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    contextual_restrictions: Mapped[str | None] = mapped_column(Text, nullable=True)
    publication_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="published"
    )
    original_generation_date: Mapped[date] = mapped_column(
        Date, nullable=False, index=True
    )
    origin_type: Mapped[str] = mapped_column(
        String(48), nullable=False, default="daily_lesson"
    )
    option_a: Mapped[str] = mapped_column(String(255), nullable=False)
    option_b: Mapped[str] = mapped_column(String(255), nullable=False)
    option_c: Mapped[str] = mapped_column(String(255), nullable=False)
    option_d: Mapped[str] = mapped_column(String(255), nullable=False)
    correct_option: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    def get_options(self) -> list[str]:
        return [self.option_a, self.option_b, self.option_c, self.option_d]


class AdminVocabProgress(Base):
    __tablename__ = "admin_vocab_progress"
    __table_args__ = (
        UniqueConstraint(
            "admin_id", "archive_id", name="uq_admin_vocab_progress_admin_archive"
        ),
        CheckConstraint(
            "status IN ('unmemorized', 'memorized', 'difficult', 'later')",
            name="ck_admin_vocab_progress_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    admin_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    archive_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("vocabulary_archive.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="unmemorized"
    )
    srs_stage: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    interval_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_review_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    last_reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    memorized_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    review_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    correct_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    wrong_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_quiz_wrong: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class AdminLearningSession(Base):
    __tablename__ = "admin_learning_sessions"
    __table_args__ = (
        UniqueConstraint("admin_id", name="uq_admin_learning_sessions_admin"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    admin_id: Mapped[int] = mapped_column(
        BigInteger, nullable=False, unique=True, index=True
    )
    mode: Mapped[str] = mapped_column(String(64), nullable=False, default="all")
    filter_meta: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    archive_ids: Mapped[list[int]] = mapped_column(JSON, nullable=False)
    current_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class AdminQuizHistory(Base):
    __tablename__ = "admin_quiz_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    admin_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    question_count: Mapped[int] = mapped_column(Integer, nullable=False)
    correct_count: Mapped[int] = mapped_column(Integer, nullable=False)
    accuracy: Mapped[int] = mapped_column(Integer, nullable=False)
    wrong_archive_ids: Mapped[list[int]] = mapped_column(
        JSON, nullable=False, default=list
    )
    filter_mode: Mapped[str] = mapped_column(
        String(64), nullable=False, default="all"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class VocabularyReserve(Base):
    """
    PostgreSQL Vocabulary Reserve Pool (100–300 unique, unused 4+2+2+2 IELTS items).
    Gradually replenished within Google Gemini Free Tier quotas and used immediately
    if a 429 quota limit or model unavailability occurs.
    """

    __tablename__ = "vocabulary_reserve"
    __table_args__ = (
        UniqueConstraint(
            "normalized_expression", name="uq_vocabulary_reserve_normalized"
        ),
        CheckConstraint(
            "correct_option >= 0 AND correct_option <= 3",
            name="ck_vocabulary_reserve_correct_opt",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    simple_word: Mapped[str] = mapped_column(String(255), nullable=False)
    advanced_word: Mapped[str] = mapped_column(String(255), nullable=False)
    normalized_expression: Mapped[str] = mapped_column(
        String(255), nullable=False, unique=True, index=True
    )
    translation_uz: Mapped[str] = mapped_column(Text, nullable=False)
    translation_ru: Mapped[str] = mapped_column(Text, nullable=False)
    definition_en: Mapped[str] = mapped_column(Text, nullable=False)
    basic_example_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    example_en: Mapped[str] = mapped_column(Text, nullable=False)
    example_uz: Mapped[str] = mapped_column(Text, nullable=False)
    example_ru: Mapped[str] = mapped_column(Text, nullable=False)
    cefr_level: Mapped[str] = mapped_column(
        String(32), nullable=False, default="B2–C1"
    )
    category: Mapped[str] = mapped_column(
        String(64), nullable=False, default="adjective", index=True
    )
    part_of_speech: Mapped[str | None] = mapped_column(String(32), nullable=True)
    speaking_example_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    writing_example_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    usage_explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    contextual_restrictions: Mapped[str | None] = mapped_column(Text, nullable=True)
    ielts_usage: Mapped[str | None] = mapped_column(
        String(128), nullable=True, default="Writing Task 2 & Speaking Part 3"
    )
    source_name: Mapped[str] = mapped_column(
        String(128), nullable=False, default="Cambridge Dictionary"
    )
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    quiz_question_uz: Mapped[str | None] = mapped_column(Text, nullable=True)
    quiz_question_ru: Mapped[str | None] = mapped_column(Text, nullable=True)
    quiz_question_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    option_a: Mapped[str] = mapped_column(String(255), nullable=False)
    option_b: Mapped[str] = mapped_column(String(255), nullable=False)
    option_c: Mapped[str] = mapped_column(String(255), nullable=False)
    option_d: Mapped[str] = mapped_column(String(255), nullable=False)
    correct_option: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_used: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, index=True
    )
    is_quarantined: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, index=True
    )
    quarantine_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="offline"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    def get_options(self) -> list[str]:
        return [self.option_a, self.option_b, self.option_c, self.option_d]


class DailyLessonDraft(Base):
    """
    Persists partially assembled daily lessons (e.g., 9/10 valid items) so that
    valid vocabulary items are NEVER discarded and only the missing slot(s) are filled.
    """

    __tablename__ = "daily_lesson_drafts"
    __table_args__ = (
        UniqueConstraint("lesson_date", name="uq_daily_lesson_drafts_lesson_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lesson_date: Mapped[date] = mapped_column(Date, nullable=False, unique=True, index=True)
    items_json: Mapped[list[dict]] = mapped_column(JSON, nullable=False, default=list)
    missing_categories: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="partial")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


# ==============================================================================
# IELTS MOCK TEST SYSTEM MODELS (NO PAYMENTS / ADMIN-CONFIGURED UZS CATALOG)
# ==============================================================================


class MockTest(Base):
    __tablename__ = "mock_tests"
    __table_args__ = (
        CheckConstraint("price_uzs >= 0", name="ck_mock_tests_price_non_negative"),
        CheckConstraint(
            "duration_minutes > 0", name="ck_mock_tests_duration_positive"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(
        String(64), nullable=False, default="Full Mock Test", index=True
    )
    description: Mapped[str] = mapped_column(Text, nullable=False)
    price_uzs: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duration_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=60
    )
    questions_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=40
    )
    instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    preview_image_file_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    telegram_file_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    file_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="document"
    )
    file_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_published: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, index=True
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, index=True
    )
    created_by: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    files: Mapped[list["MockTestFile"]] = relationship(
        "MockTestFile",
        back_populates="mock_test",
        cascade="all, delete-orphan",
        order_by="MockTestFile.position",
    )


class MockTestFile(Base):
    __tablename__ = "mock_test_files"
    __table_args__ = (
        CheckConstraint(
            "file_type IN ('pdf', 'audio', 'voice', 'image', 'text', 'document')",
            name="ck_mock_test_files_type",
        ),
        CheckConstraint(
            "material_role IN ('question_paper', 'audio_track', 'reading_passage', 'answer_sheet', 'answer_key', 'instructions')",
            name="ck_mock_test_files_role",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    mock_test_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("mock_tests.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    file_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pdf"
    )
    material_role: Mapped[str] = mapped_column(
        String(32), nullable=False, default="question_paper"
    )
    title: Mapped[str] = mapped_column(
        String(255), nullable=False, default="Mock Test Material"
    )
    telegram_file_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    file_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    mime_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    text_content: Mapped[str | None] = mapped_column(Text, nullable=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    mock_test: Mapped["MockTest"] = relationship(
        "MockTest", back_populates="files"
    )


class MockTestAccess(Base):
    __tablename__ = "mock_test_access"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "mock_test_id", name="uq_mock_test_access_user_test"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    mock_test_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("mock_tests.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    granted_by: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    access_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="admin_grant"
    )
    access_reason: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="Complimentary educational access",
    )
    duration_label: Mapped[str] = mapped_column(
        String(64), nullable=False, default="Permanent"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, index=True
    )
    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class MockTestAdminLog(Base):
    __tablename__ = "mock_test_admin_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    admin_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    target_user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    mock_test_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    details: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class MockTestDelivery(Base):
    __tablename__ = "mock_test_deliveries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    mock_test_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("mock_tests.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    delivered_by: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    delivery_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="delivered"
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    delivered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
