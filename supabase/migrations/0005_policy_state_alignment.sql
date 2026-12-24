-- SentinelFlow Phase 6: align policy_states with BACKEND_SCHEMA.md and
-- add unique version/snapshot constraints. Additive and idempotent.

UPDATE public.policy_states
SET queue_capacity = 200
WHERE queue_capacity IS NULL;

ALTER TABLE public.policy_states
    ALTER COLUMN queue_capacity SET NOT NULL;

ALTER TABLE public.policy_states
    ALTER COLUMN queue_capacity SET DEFAULT 200;

ALTER TABLE public.policy_states
    DROP CONSTRAINT IF EXISTS chk_policy_states_created_by;

ALTER TABLE public.policy_states
    ADD CONSTRAINT chk_policy_states_created_by
    CHECK (created_by IN ('controller', 'system', 'approved_operator'));

CREATE UNIQUE INDEX IF NOT EXISTS uq_policy_states_service_experiment_version
    ON public.policy_states (
        service_id,
        COALESCE(
            experiment_id,
            '00000000-0000-0000-0000-000000000000'::uuid
        ),
        version
    );

CREATE UNIQUE INDEX IF NOT EXISTS uq_policy_states_one_active_per_service
    ON public.policy_states (service_id)
    WHERE is_active = true;
