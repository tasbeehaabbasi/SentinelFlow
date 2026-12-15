-- SentinelFlow Module 3: Read-only schema verification for 0001_monitoring_core_tables.sql
-- Run each query (or highlight one at a time in Supabase SQL Editor) and inspect the output.

-- 1. Verify the three tables exist in public
SELECT table_schema, table_name, table_type
FROM information_schema.tables
WHERE table_schema = 'public'
  AND table_name IN ('services', 'experiments', 'metric_samples')
ORDER BY table_name;

-- 2. Verify all columns, data types, nullability, defaults, and identity generation
SELECT
    table_name,
    ordinal_position,
    column_name,
    data_type,
    udt_name,
    is_nullable,
    column_default,
    is_identity,
    identity_generation
FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name IN ('services', 'experiments', 'metric_samples')
ORDER BY table_name, ordinal_position;

-- 3. Verify all constraints (PK, UNIQUE, CHECK, FK + FK delete action)
SELECT
    rel.relname AS table_name,
    con.conname AS constraint_name,
    con.contype AS constraint_type,
    con.confdeltype AS fk_delete_action,
    pg_get_constraintdef(con.oid) AS definition
FROM pg_constraint con
JOIN pg_class rel ON rel.oid = con.conrelid
JOIN pg_namespace nsp ON nsp.oid = rel.relnamespace
WHERE nsp.nspname = 'public'
  AND rel.relname IN ('services', 'experiments', 'metric_samples')
ORDER BY rel.relname, con.contype, con.conname;

-- 4. Verify both metric_samples indexes exist
SELECT
    tablename,
    indexname,
    indexdef
FROM pg_indexes
WHERE schemaname = 'public'
  AND tablename = 'metric_samples'
ORDER BY indexname;

-- 5. Verify Row Level Security (rowsecurity = true) on all three tables
SELECT
    schemaname,
    tablename,
    rowsecurity
FROM pg_tables
WHERE schemaname = 'public'
  AND tablename IN ('services', 'experiments', 'metric_samples')
ORDER BY tablename;

-- 6. Verify the 5 seeded services
SELECT
    id,
    key,
    base_url,
    priority,
    configured_rps_limit
FROM public.services
ORDER BY key;

-- 7. Verify metric_samples row count (expected 0 after initial migration)
SELECT count(*) AS metric_samples_count
FROM public.metric_samples;
