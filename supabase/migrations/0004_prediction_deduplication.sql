-- Add logical de-duplication for prediction callback dispatch.
-- Unique only when experiment_id is non-null; preserves standalone/system rows.

CREATE UNIQUE INDEX IF NOT EXISTS uq_predictions_experiment_service_window
    ON public.predictions (
        experiment_id,
        service_id,
        observation_window_start,
        observation_window_end
    )
    WHERE experiment_id IS NOT NULL;
