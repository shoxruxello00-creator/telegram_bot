-- ==============================================================================
-- Migration 008: Critical Production Fix — Advanced Vocabulary Strategy (3/3/2/2),
-- Reserve Quarantine, Partial Daily Lesson Drafts & Simplified File Mock Tests
-- 100% Additive & Backward-Compatible (ZERO historical data deletion)
-- ==============================================================================

-- 1. Extend vocabulary table with richer pedagogical & IELTS fields
ALTER TABLE vocabulary ADD COLUMN IF NOT EXISTS part_of_speech VARCHAR(32);
ALTER TABLE vocabulary ADD COLUMN IF NOT EXISTS speaking_example_en TEXT;
ALTER TABLE vocabulary ADD COLUMN IF NOT EXISTS writing_example_en TEXT;
ALTER TABLE vocabulary ADD COLUMN IF NOT EXISTS usage_explanation TEXT;
ALTER TABLE vocabulary ADD COLUMN IF NOT EXISTS contextual_restrictions TEXT;
ALTER TABLE vocabulary ADD COLUMN IF NOT EXISTS publication_status VARCHAR(32) NOT NULL DEFAULT 'published';

-- 2. Extend permanent vocabulary_archive table
ALTER TABLE vocabulary_archive ADD COLUMN IF NOT EXISTS part_of_speech VARCHAR(32);
ALTER TABLE vocabulary_archive ADD COLUMN IF NOT EXISTS speaking_example_en TEXT;
ALTER TABLE vocabulary_archive ADD COLUMN IF NOT EXISTS writing_example_en TEXT;
ALTER TABLE vocabulary_archive ADD COLUMN IF NOT EXISTS usage_explanation TEXT;
ALTER TABLE vocabulary_archive ADD COLUMN IF NOT EXISTS contextual_restrictions TEXT;
ALTER TABLE vocabulary_archive ADD COLUMN IF NOT EXISTS publication_status VARCHAR(32) NOT NULL DEFAULT 'published';

-- 3. Extend vocabulary_reserve with quarantine flags & IELTS pedagogical fields
ALTER TABLE vocabulary_reserve ADD COLUMN IF NOT EXISTS part_of_speech VARCHAR(32);
ALTER TABLE vocabulary_reserve ADD COLUMN IF NOT EXISTS speaking_example_en TEXT;
ALTER TABLE vocabulary_reserve ADD COLUMN IF NOT EXISTS writing_example_en TEXT;
ALTER TABLE vocabulary_reserve ADD COLUMN IF NOT EXISTS usage_explanation TEXT;
ALTER TABLE vocabulary_reserve ADD COLUMN IF NOT EXISTS contextual_restrictions TEXT;
ALTER TABLE vocabulary_reserve ADD COLUMN IF NOT EXISTS is_quarantined BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE vocabulary_reserve ADD COLUMN IF NOT EXISTS quarantine_reason TEXT;
ALTER TABLE vocabulary_reserve ADD COLUMN IF NOT EXISTS source_type VARCHAR(32) NOT NULL DEFAULT 'offline';

CREATE INDEX IF NOT EXISTS idx_vocabulary_reserve_eligible
    ON vocabulary_reserve (is_used, is_quarantined, category);

-- 4. Partial daily lesson drafts (prevents discarding 9/10 valid items on failure)
CREATE TABLE IF NOT EXISTS daily_lesson_drafts (
    id SERIAL PRIMARY KEY,
    lesson_date DATE NOT NULL UNIQUE,
    items_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    missing_categories JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(32) NOT NULL DEFAULT 'partial',
    last_error TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_daily_lesson_drafts_date
    ON daily_lesson_drafts (lesson_date);

-- 5. Simplify mock_tests with direct Telegram file_id storage (backward-compatible)
ALTER TABLE mock_tests ADD COLUMN IF NOT EXISTS telegram_file_id TEXT;
ALTER TABLE mock_tests ADD COLUMN IF NOT EXISTS file_type VARCHAR(32) NOT NULL DEFAULT 'document';
ALTER TABLE mock_tests ADD COLUMN IF NOT EXISTS file_name VARCHAR(255);

-- 6. Mock test direct delivery audit log
CREATE TABLE IF NOT EXISTS mock_test_deliveries (
    id SERIAL PRIMARY KEY,
    mock_test_id INTEGER NOT NULL REFERENCES mock_tests(id) ON DELETE CASCADE,
    user_id BIGINT NOT NULL,
    delivered_by BIGINT NOT NULL DEFAULT 0,
    delivery_status VARCHAR(32) NOT NULL DEFAULT 'delivered',
    error_message TEXT,
    delivered_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_mock_test_deliveries_user_test
    ON mock_test_deliveries (user_id, mock_test_id);
CREATE INDEX IF NOT EXISTS idx_mock_test_deliveries_delivered_at
    ON mock_test_deliveries (delivered_at);
