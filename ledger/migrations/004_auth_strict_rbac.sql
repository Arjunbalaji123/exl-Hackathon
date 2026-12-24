-- Migration 004: Strict Role-Based Authentication Hardening
-- Safe, idempotent migration — preserves all existing user accounts and data.

-- 1. Add account activation flag (defaults existing rows to TRUE)
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;

-- 2. Enforce valid MediVerify role values at the database level
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'chk_users_user_type'
    ) THEN
        ALTER TABLE users
            ADD CONSTRAINT chk_users_user_type
            CHECK (user_type IN ('patient', 'hospital', 'insurer', 'admin'));
    END IF;
END $$;

-- 3. Case-insensitive unique email index (prevents duplicate-case collisions)
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email_lower
    ON users (LOWER(email));
