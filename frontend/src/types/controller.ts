import type { ConstellationServiceId } from "./constellation";

/**
 * Loose contracts for the controller APIs that are not mounted yet.
 * Field names can change when the backend team publishes the real payloads.
 * Missing numbers stay null. Never substitute 0.
 */
export interface ControllerDecisionDto {
  id: string;
  serviceKey?: ConstellationServiceId | string | null;
  serviceId?: string | null;
  action?: string | null;
  createdAt?: string | null;
  reason?: string | null;
  riskScore?: number | null;
  previousPolicyVersion?: number | null;
  proposedPolicyVersion?: number | null;
  appliedPolicyVersion?: number | null;
  previousRateLimitRps?: number | null;
  proposedRateLimitRps?: number | null;
  validatedRateLimitRps?: number | null;
  appliedRateLimitRps?: number | null;
  status?: string | null;
  experimentId?: string | null;
}

export interface ControllerStatusDto {
  available: boolean;
  operatingState: string | null;
  lastEvaluationAt: string | null;
  evaluationIntervalSeconds: number | null;
  activeExperimentId: string | null;
  message: string | null;
  dispatchState?: string | null;
  enforcementState?: string | null;
  operatingMode?: string | null;
}

export interface ServiceControlStateDto {
  serviceKey: ConstellationServiceId;
  serviceId: string;
  displayName: string;
  currentRateLimitRps: number | null;
  proposedRateLimitRps: number | null;
  action: string | null;
  lastDecisionAt: string | null;
  controlStatus: string | null;
}

export interface CooldownRecoveryDto {
  cooldownActive: boolean | null;
  remainingCooldownSeconds: number | null;
  recoveryStage: string | null;
  currentRecoveryRateRps: number | null;
  targetBaselineRps: number | null;
  recoveryProgress: number | null;
}

export interface ControllerApiAvailability {
  enabled: boolean;
  reason: string;
}
