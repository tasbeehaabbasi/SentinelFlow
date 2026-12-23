-- Additive prediction-evidence persistence; preserves migration 0001 history.
-- Canonical columns and field semantics are defined in BACKEND_SCHEMA.md §3.4.

CREATE TABLE IF NOT EXISTS public.predictions (
    id uuid PRIMARY KEY,
    experiment_id uuid NULL
        CONSTRAINT fk_predictions_experiment
        REFERENCES public.experiments (id) ON DELETE RESTRICT,
    service_id uuid NOT NULL
        CONSTRAINT fk_predictions_service
        REFERENCES public.services (id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL,
    observation_window_start timestamptz NOT NULL,
    observation_window_end timestamptz NOT NULL,
    model_version text NULL,
    status text NOT NULL CONSTRAINT chk_predictions_status
        CHECK (status IN ('available', 'unavailable', 'failed')),
    risk_score numeric NULL
        CONSTRAINT chk_predictions_risk_score
        CHECK (risk_score IS NULL OR (risk_score >= 0 AND risk_score <= 1)),
    risk_label text NULL,
    input_features jsonb NOT NULL DEFAULT '{}'::jsonb,
    reason text NULL,
    CONSTRAINT chk_predictions_window_order
        CHECK (observation_window_start <= observation_window_end),
    CONSTRAINT chk_predictions_score_status
        CHECK (
            (status = 'available' AND risk_score IS NOT NULL)
            OR (status IN ('unavailable', 'failed') AND risk_score IS NULL)
        ),
    CONSTRAINT chk_predictions_unavailable_reason
        CHECK (status = 'available' OR (reason IS NOT NULL AND length(trim(reason)) > 0))
);

CREATE INDEX IF NOT EXISTS idx_predictions_experiment_window
    ON public.predictions (experiment_id, observation_window_end, service_id);

CREATE INDEX IF NOT EXISTS idx_predictions_service_latest
    ON public.predictions (service_id, observation_window_end DESC);

ALTER TABLE public.predictions ENABLE ROW LEVEL SECURITY;
