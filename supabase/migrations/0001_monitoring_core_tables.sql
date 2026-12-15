-- SentinelFlow Module 3 (Monitoring & Persistence)
-- Migration 0001: Core monitoring tables (services, experiments, metric_samples)
-- Authoritative schema: BACKEND_SCHEMA.md sections 3.1-3.3.
-- Idempotent: safe to re-run in Supabase SQL Editor.

CREATE TABLE IF NOT EXISTS public.services (
    id uuid PRIMARY KEY,
    key text NOT NULL UNIQUE,
    name text NOT NULL,
    base_url text NOT NULL,
    health_endpoint text NOT NULL DEFAULT '/health',
    metrics_endpoint text NOT NULL DEFAULT '/metrics',
    priority text NOT NULL CONSTRAINT chk_services_priority
        CHECK (priority IN ('critical', 'normal', 'background')),
    configured_rps_limit numeric NOT NULL CONSTRAINT chk_services_configured_rps_limit
        CHECK (configured_rps_limit > 0),
    enabled boolean NOT NULL DEFAULT true,
    profile_description text NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.experiments (
    id uuid PRIMARY KEY,
    name text NOT NULL,
    scenario_key text NOT NULL CONSTRAINT chk_experiments_scenario_key
        CHECK (scenario_key IN (
            'normal',
            'ramp_up',
            'burst',
            'sustained_load',
            'degraded_service',
            'recovery'
        )),
    policy_mode text NOT NULL CONSTRAINT chk_experiments_policy_mode
        CHECK (policy_mode IN ('fixed', 'adaptive')),
    status text NOT NULL CONSTRAINT chk_experiments_status
        CHECK (status IN (
            'queued',
            'starting',
            'running',
            'stopping',
            'completed',
            'failed',
            'cancelled',
            'incomplete'
        )),
    configuration jsonb NOT NULL DEFAULT '{}'::jsonb,
    traffic_config jsonb NOT NULL,
    runner_id text NULL,
    started_at timestamptz NULL,
    ended_at timestamptz NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    summary jsonb NULL,
    failure_reason text NULL
);

CREATE TABLE IF NOT EXISTS public.metric_samples (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    experiment_id uuid NULL
        CONSTRAINT fk_metric_samples_experiment
        REFERENCES public.experiments (id) ON DELETE RESTRICT,
    service_id uuid NULL
        CONSTRAINT fk_metric_samples_service
        REFERENCES public.services (id) ON DELETE RESTRICT,
    source text NOT NULL CONSTRAINT chk_metric_samples_source
        CHECK (source IN ('gateway', 'service')),
    observed_at timestamptz NOT NULL,
    window_start timestamptz NULL,
    window_end timestamptz NULL,
    cpu numeric NULL CONSTRAINT chk_metric_samples_cpu
        CHECK (cpu IS NULL OR (cpu >= 0 AND cpu <= 100)),
    latency_ms numeric NULL CONSTRAINT chk_metric_samples_latency_ms
        CHECK (latency_ms IS NULL OR latency_ms >= 0),
    rps numeric NULL CONSTRAINT chk_metric_samples_rps
        CHECK (rps IS NULL OR rps >= 0),
    error_rate numeric NULL CONSTRAINT chk_metric_samples_error_rate
        CHECK (error_rate IS NULL OR (error_rate >= 0 AND error_rate <= 1)),
    queue_depth integer NULL CONSTRAINT chk_metric_samples_queue_depth
        CHECK (queue_depth IS NULL OR queue_depth >= 0),
    sample_count integer NULL CONSTRAINT chk_metric_samples_sample_count
        CHECK (sample_count IS NULL OR sample_count >= 0),
    is_stale boolean NOT NULL DEFAULT false,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT chk_metric_samples_subject
        CHECK (service_id IS NOT NULL OR source = 'gateway'),
    CONSTRAINT chk_metric_samples_window_order
        CHECK (window_start IS NULL OR window_end IS NULL OR window_start <= window_end)
);

CREATE INDEX IF NOT EXISTS idx_metric_samples_experiment_observed_at
    ON public.metric_samples (experiment_id, observed_at);

CREATE INDEX IF NOT EXISTS idx_metric_samples_service_observed_at
    ON public.metric_samples (service_id, observed_at);

-- Block PostgREST anon/authenticated roles; backend connects as postgres (bypasses RLS).
ALTER TABLE public.services ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.experiments ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.metric_samples ENABLE ROW LEVEL SECURITY;

-- Reference seed rows for the five canonical services.
-- IDs match uuid5(NAMESPACE_DNS, 'sentinelflow.service.<key>') from monitoring/models.py.
-- Gateway's in-memory registry remains authoritative on the request path.
INSERT INTO public.services (
    id,
    key,
    name,
    base_url,
    health_endpoint,
    metrics_endpoint,
    priority,
    configured_rps_limit,
    enabled,
    profile_description
) VALUES
    (
        'dcdfae02-af1e-5d75-ae61-2f00d6f07096',
        'identity',
        'Identity Service',
        'http://127.0.0.1:8001',
        '/health',
        '/metrics',
        'critical',
        80,
        true,
        'Steady, low-latency simulated identity/verification service'
    ),
    (
        'e71dc018-0592-50ab-bfe6-3ef74b771f21',
        'core_api',
        'Core API Service',
        'http://127.0.0.1:8002',
        '/health',
        '/metrics',
        'critical',
        60,
        true,
        'Main simulated operations, bursty writes, occasional errors'
    ),
    (
        'a91fbc44-0ddb-5c7f-b98e-c1958a286bac',
        'query',
        'Query Service',
        'http://127.0.0.1:8003',
        '/health',
        '/metrics',
        'normal',
        100,
        true,
        'Read-heavy, high-throughput simulated query workload'
    ),
    (
        '6e43d4f8-3aad-5b94-b8f6-449688e2f751',
        'worker',
        'Worker Service',
        'http://127.0.0.1:8004',
        '/health',
        '/metrics',
        'background',
        30,
        true,
        'Slower simulated background job processing and queue buildup'
    ),
    (
        '0f60def1-d699-5aa8-a208-e6304c0848e3',
        'heavy_compute',
        'Heavy Compute Service',
        'http://127.0.0.1:8005',
        '/health',
        '/metrics',
        'background',
        20,
        true,
        'Resource-intensive simulated compute service that degrades under load'
    )
ON CONFLICT (key) DO NOTHING;
