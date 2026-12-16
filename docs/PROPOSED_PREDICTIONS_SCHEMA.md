# Proposed Schema Design Note — `public.predictions`

**Status:** **PROPOSED DESIGN NOTE ONLY — NOT AN EXECUTABLE MIGRATION**  
**Authoritative Contract:** `BACKEND_SCHEMA.md` §3.4 and §5.3  
**Scope Notice:** This document describes the proposed PostgreSQL table for persisting ML predictions during future backend integration. Per `ML-Module` Phase 6 boundaries, **no SQL migration file has been created under `supabase/migrations/` and no Supabase schema changes have been applied.**

---

## 1. Alignment with Existing Core Migration (`0001_monitoring_core_tables.sql`)

- Foreign keys reference `public.experiments(id)` and `public.services(id)` with `ON DELETE RESTRICT` to preserve historical evidence (never cascade-delete evidence when a service is edited or disabled).
- All timestamps use `timestamptz` (UTC).
- All primary/foreign keys are `uuid`, matching `BACKEND_SCHEMA.md` §1 and §3.4.
- Row-Level Security (`ENABLE ROW LEVEL SECURITY`) matches `0001_monitoring_core_tables.sql` (blocking PostgREST `anon`/`authenticated` access while backend connects via `postgres`).

---

## 2. Proposed DDL (For Future `0002_...` Migration Review)

```sql
-- PROPOSED ONLY: Do not execute automatically without team review.
CREATE TABLE IF NOT EXISTS public.predictions (
    id uuid PRIMARY KEY,
    experiment_id uuid NULL
        CONSTRAINT fk_predictions_experiment
        REFERENCES public.experiments (id) ON DELETE RESTRICT,
    service_id uuid NOT NULL
        CONSTRAINT fk_predictions_service
        REFERENCES public.services (id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT now(),
    observation_window_start timestamptz NOT NULL,
    observation_window_end timestamptz NOT NULL,
    model_version text NULL,
    status text NOT NULL CONSTRAINT chk_predictions_status
        CHECK (status IN ('available', 'unavailable', 'failed')),
    risk_score numeric NULL CONSTRAINT chk_predictions_risk_score_range
        CHECK (risk_score IS NULL OR (risk_score >= 0 AND risk_score <= 1)),
    risk_label text NULL,
    input_features jsonb NOT NULL DEFAULT '{}'::jsonb,
    reason text NULL,
    CONSTRAINT chk_predictions_window_order
        CHECK (observation_window_start <= observation_window_end),
    CONSTRAINT chk_predictions_score_matches_status
        CHECK (
            (status = 'available' AND risk_score IS NOT NULL)
            OR (status IN ('unavailable', 'failed') AND risk_score IS NULL AND reason IS NOT NULL)
        )
);

CREATE INDEX IF NOT EXISTS idx_predictions_experiment_created_at
    ON public.predictions (experiment_id, created_at);

CREATE INDEX IF NOT EXISTS idx_predictions_service_created_at
    ON public.predictions (service_id, created_at);

ALTER TABLE public.predictions ENABLE ROW LEVEL SECURITY;
```

---

## 3. Contract Mapping to `backend/app/predictor/`

| `public.predictions` Column | `PredictionResult` Field | API JSON (`BACKEND_SCHEMA.md` §5.3) | Notes |
|---|---|---|---|
| `id` | `id` | `id` | Generated UUID v4 |
| `experiment_id` | `experiment_id` | `experimentId` | Nullable FK |
| `service_id` | `service_id` | `serviceId` | Required FK |
| `created_at` | `created_at` | `createdAt` | UTC `timestamptz` |
| `observation_window_start` | `observation_window_start` | `observationWindowStart` | UTC `timestamptz` |
| `observation_window_end` | `observation_window_end` | `observationWindowEnd` | UTC `timestamptz` |
| `model_version` | `model_version` | `modelVersion` | Artifact identifier or `NULL` |
| `status` | `status` | `status` | `available` \| `unavailable` \| `failed` |
| `risk_score` | `risk_score` | `riskScore` | `0..1` only when `available`, else `NULL` |
| `risk_label` | `risk_label` | `riskLabel` | Optional UI category (`low`, `watch`, `elevated`, `critical`) |
| `input_features` | `input_features` | *(persisted snapshot)* | Non-sensitive 5-feature JSON; no secrets |
| `reason` | `reason` | `reason` | Non-null when `unavailable` or `failed` |
