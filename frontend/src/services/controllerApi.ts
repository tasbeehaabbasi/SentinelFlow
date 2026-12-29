/**
 * Isolated integration layer for the adaptive controller.
 *
 * No controller HTTP routes are mounted. While CONTROLLER_API_ENABLED is false
 * these helpers do not call the network. Turn the flag on and adjust parsers
 * when the backend team publishes the real paths and field names.
 *
 * Anticipated areas (paths are placeholders, not live endpoints):
 *   - controller status
 *   - latest decision
 *   - decision history
 *   - per-service control state
 *   - cooldown / recovery state
 */
import type {
  ControllerApiAvailability,
  ControllerDecisionDto,
  ControllerStatusDto,
  CooldownRecoveryDto,
  ServiceControlStateDto,
} from "../types/controller";

export const CONTROLLER_API_ENABLED = false;

const PENDING_STATUS: ControllerStatusDto = {
  available: false,
  operatingState: null,
  lastEvaluationAt: null,
  evaluationIntervalSeconds: null,
  activeExperimentId: null,
  message: "Awaiting controller integration.",
};

const PENDING_RECOVERY: CooldownRecoveryDto = {
  cooldownActive: null,
  remainingCooldownSeconds: null,
  recoveryStage: null,
  currentRecoveryRateRps: null,
  targetBaselineRps: null,
  recoveryProgress: null,
};

export function getControllerApiAvailability(): ControllerApiAvailability {
  if (CONTROLLER_API_ENABLED) {
    return { enabled: true, reason: "Controller API enabled" };
  }
  return {
    enabled: false,
    reason: "Awaiting controller integration.",
  };
}

async function parseError(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { error?: { code?: string; message?: string } };
    if (body?.error?.message) {
      return body.error.code ? `${body.error.code}: ${body.error.message}` : body.error.message;
    }
  } catch {
    // Non-JSON body
  }
  return `HTTP ${res.status}`;
}

export async function fetchControllerStatus(signal?: AbortSignal): Promise<ControllerStatusDto> {
  if (!CONTROLLER_API_ENABLED) return PENDING_STATUS;
  const res = await fetch("/api/v1/controller/status", { signal });
  if (!res.ok) throw new Error(await parseError(res));
  return (await res.json()) as ControllerStatusDto;
}

export async function fetchLatestControllerDecision(
  signal?: AbortSignal,
): Promise<ControllerDecisionDto | null> {
  if (!CONTROLLER_API_ENABLED) return null;
  const res = await fetch("/api/v1/controller/decisions/latest", { signal });
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(await parseError(res));
  return (await res.json()) as ControllerDecisionDto;
}

export async function fetchControllerDecisionHistory(
  signal?: AbortSignal,
): Promise<ControllerDecisionDto[]> {
  if (!CONTROLLER_API_ENABLED) return [];
  const res = await fetch("/api/v1/controller/decisions", { signal });
  if (!res.ok) throw new Error(await parseError(res));
  const body = (await res.json()) as { decisions?: ControllerDecisionDto[] } | ControllerDecisionDto[];
  if (Array.isArray(body)) return body;
  return body.decisions ?? [];
}

export async function fetchServiceControlStates(
  signal?: AbortSignal,
): Promise<ServiceControlStateDto[]> {
  if (!CONTROLLER_API_ENABLED) return [];
  const res = await fetch("/api/v1/controller/services", { signal });
  if (!res.ok) throw new Error(await parseError(res));
  const body = (await res.json()) as { services?: ServiceControlStateDto[] };
  return body.services ?? [];
}

export async function fetchCooldownRecovery(signal?: AbortSignal): Promise<CooldownRecoveryDto> {
  if (!CONTROLLER_API_ENABLED) return PENDING_RECOVERY;
  const res = await fetch("/api/v1/controller/recovery", { signal });
  if (!res.ok) throw new Error(await parseError(res));
  return (await res.json()) as CooldownRecoveryDto;
}
