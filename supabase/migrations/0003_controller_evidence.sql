-- SentinelFlow Adaptive Controller — Phase 3
-- Migration 0003: control_events and policy_states tables
-- Authoritative schema: BACKEND_SCHEMA.md sections 3.5-3.6.
-- Idempotent: safe to re-run. Uses CREATE TABLE IF NOT EXISTS.
-- Depends on: 0001_monitoring_core_tables.sql (services, experiments tables must exist).
-- Depends on: 0002_prediction_evidence.sql (predictions table must exist).

-- -------------------------------------------------------------------------
-- control_events: persistent audit log of every controller evaluation cycle.
-- applied_policy is NULL in Phase 3 (proposals only; not auto-enforced).
-- -------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.control_events (
    id              uuid        PRIMARY KEY,
    experiment_id   uuid        NULL
        CONSTRAINT fk_control_events_experiment
        REFERENCES public.experiments (id) ON DELETE RESTRICT,
    service_id      uuid        NULL
        CONSTRAINT fk_control_events_service
        REFERENCES public.services (id) ON DELETE RESTRICT,
    prediction_id   uuid        NULL
        CONSTRAINT fk_control_events_prediction
        REFERENCES public.predictions (id) ON DELETE RESTRICT,
    created_at      timestamptz NOT NULL,
    event_type      text        NOT NULL
        CONSTRAINT chk_control_events_event_type CHECK (
            event_type IN (
                'risk_evaluated',
                'policy_proposed',
                'policy_applied',
                'policy_rejected',
                'recovery_step',
                'input_unavailable'
            )
        ),
    severity        text        NOT NULL
        CONSTRAINT chk_control_events_severity CHECK (
            severity IN ('info', 'warning', 'error', 'critical')
        ),
    status          text        NOT NULL
        CONSTRAINT chk_control_events_status CHECK (
            status IN ('proposed', 'applied', 'rejected', 'failed')
        ),
    reason          text        NOT NULL,
    previous_policy jsonb       NULL,
    proposed_policy jsonb       NULL,
    applied_policy  jsonb       NULL,
    correlation_id  uuid        NULL,
    details         jsonb       NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_control_events_experiment_created
    ON public.control_events (experiment_id, created_at ASC, id ASC);

CREATE INDEX IF NOT EXISTS idx_control_events_service_created
    ON public.control_events (service_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_control_events_severity
    ON public.control_events (severity, created_at DESC);

ALTER TABLE public.control_events ENABLE ROW LEVEL SECURITY;

-- -------------------------------------------------------------------------
-- policy_states: versioned history of gateway policy snapshots.
-- policy_type 'baseline' = initial seed from configuration.
-- policy_type 'runtime'  = controller-proposed change (Phase 3: not enforced).
-- is_active marks the currently active policy version per service (at most one).
-- -------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.policy_states (
    id              uuid        PRIMARY KEY,
    service_id      uuid        NOT NULL
        CONSTRAINT fk_policy_states_service
        REFERENCES public.services (id) ON DELETE RESTRICT,
    experiment_id   uuid        NULL
        CONSTRAINT fk_policy_states_experiment
        REFERENCES public.experiments (id) ON DELETE RESTRICT,
    policy_type     text        NOT NULL
        CONSTRAINT chk_policy_states_policy_type CHECK (
            policy_type IN ('baseline', 'runtime')
        ),
    version         integer     NOT NULL
        CONSTRAINT chk_policy_states_version CHECK (version > 0),
    rate_limit_rps  numeric     NOT NULL
        CONSTRAINT chk_policy_states_rate_limit CHECK (rate_limit_rps > 0),
    queue_capacity  integer     NULL
        CONSTRAINT chk_policy_states_queue_capacity CHECK (
            queue_capacity IS NULL OR queue_capacity > 0
        ),
    priority        text        NOT NULL
        CONSTRAINT chk_policy_states_priority CHECK (
            priority IN ('critical', 'normal', 'background')
        ),
    configuration   jsonb       NOT NULL DEFAULT '{}'::jsonb,
    created_at      timestamptz NOT NULL DEFAULT now(),
    created_by      text        NOT NULL
        CONSTRAINT chk_policy_states_created_by CHECK (
            created_by IN ('controller', 'system')
        ),
    is_active       boolean     NOT NULL DEFAULT false
);

CREATE INDEX IF NOT EXISTS idx_policy_states_service_version
    ON public.policy_states (service_id, version DESC);

CREATE INDEX IF NOT EXISTS idx_policy_states_experiment
    ON public.policy_states (experiment_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_policy_states_active
    ON public.policy_states (service_id, is_active)
    WHERE is_active = true;

ALTER TABLE public.policy_states ENABLE ROW LEVEL SECURITY;
