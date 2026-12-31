import { CONSTELLATION_SERVICES } from "../types/constellation";
import type { ControllerDecisionDto, ControllerStatusDto, ServiceControlStateDto } from "../types/controller";
import type { BackendHealthResponse } from "./observabilityApi";

interface ControlEvent {
  id: string;
  eventType: string;
  status: string;
  createdAt: string;
  serviceId: string | null;
  experimentId: string | null;
  reason: string | null;
  previousPolicy: { rateLimitRps?: number; version?: number } | null;
  proposedPolicy: { rateLimitRps?: number; version?: number } | null;
  appliedPolicy: { rateLimitRps?: number; version?: number } | null;
}

async function parseError(res: Response): Promise<string> {
  try {
    const body = await res.json() as { error?: { message?: string } };
    if (body.error?.message) return body.error.message;
  } catch { /* Non-JSON response */ }
  return `HTTP ${res.status}`;
}

export async function fetchControlEventHistory(
  experimentId?: string | null, signal?: AbortSignal,
): Promise<ControllerDecisionDto[]> {
  const params = new URLSearchParams({ limit: "500" });
  if (experimentId) params.set("experimentId", experimentId);
  const response = await fetch(`/api/v1/control-events?${params}`, { signal });
  if (!response.ok) throw new Error(await parseError(response));
  const body: { events?: ControlEvent[] } = await response.json();
  if (!Array.isArray(body.events)) throw new Error("Invalid control-event history response.");
  return body.events.filter((event) => event && typeof event.id === "string" &&
    typeof event.eventType === "string" && typeof event.createdAt === "string").map((event) => ({
    id: event.id, serviceId: event.serviceId, experimentId: event.experimentId,
    createdAt: event.createdAt, action: event.eventType, status: event.status, reason: event.reason,
    previousRateLimitRps: event.previousPolicy?.rateLimitRps ?? null,
    proposedRateLimitRps: event.proposedPolicy?.rateLimitRps ?? null,
    appliedRateLimitRps: event.appliedPolicy?.rateLimitRps ?? null,
    previousPolicyVersion: finiteVersion(event.previousPolicy?.version),
    proposedPolicyVersion: finiteVersion(event.proposedPolicy?.version),
    appliedPolicyVersion: finiteVersion(event.appliedPolicy?.version),
  }));
}

function finiteVersion(value: unknown): number | null {
  return typeof value === "number" && Number.isInteger(value) && value >= 0 ? value : null;
}

export function controllerStatusFromHealth(health: BackendHealthResponse): ControllerStatusDto {
  const stats = health.adaptiveController;
  const reported = {
    operatingMode: health.operatingMode ?? null,
    dispatchState: health.components?.controllerDispatch ?? null,
    enforcementState: health.components?.adaptiveEnforcement ??
      (health.adaptivePolicyEnforcement?.enabled === false ? "disabled" :
        health.adaptivePolicyEnforcement?.enabled === true ? "enabled" : null),
  };
  if (!stats || health.operatingMode === "READ_ONLY") {
    return { ...reported, available: false, operatingState: null, lastEvaluationAt: null,
      evaluationIntervalSeconds: null, activeExperimentId: null,
      message: "Live controller status is unavailable in this mode." };
  }
  const experiments = Array.isArray(stats.activeExperiments) ? stats.activeExperiments : [];
  const gate = health.adaptivePolicyEnforcement;
  const operatingState = gate?.enabled === true ? "Automatic enforcement authorized" :
    gate?.enabled === false ? "Proposal only" : null;
  return { ...reported, available: true, operatingState,
    lastEvaluationAt: null, evaluationIntervalSeconds: null,
    activeExperimentId: experiments.length === 1 ? experiments[0] : null,
    message: "Controller runtime reported by gateway health. Evaluation timing is unavailable." };
}

export async function fetchGatewayPolicyStates(signal?: AbortSignal): Promise<ServiceControlStateDto[]> {
  const response = await fetch("/api/v1/policies/active", { signal });
  if (!response.ok) throw new Error(await parseError(response));
  const body: { policies?: { serviceId: string; serviceKey: string; rateLimitRps: number;
    gatewayAcknowledged?: boolean; isActive?: boolean }[] } = await response.json();
  if (!Array.isArray(body.policies)) throw new Error("Invalid active-policy response.");
  return CONSTELLATION_SERVICES.map((service) => {
    const policy = body.policies!.find((row) => row.serviceId === service.backendServiceId &&
      row.serviceKey === service.id && row.gatewayAcknowledged === true && row.isActive === true &&
      typeof row.rateLimitRps === "number" && Number.isFinite(row.rateLimitRps) && row.rateLimitRps > 0);
    return { serviceKey: service.id, serviceId: service.backendServiceId, displayName: service.displayName,
      currentRateLimitRps: policy?.rateLimitRps ?? null, proposedRateLimitRps: null,
      action: null, lastDecisionAt: null, controlStatus: policy ? "Gateway acknowledged" : null };
  });
}
