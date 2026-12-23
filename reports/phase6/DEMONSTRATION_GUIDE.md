# SentinelFlow University Demonstration Guide

## Purpose

Demonstrate the complete SentinelFlow proposal-only system:

```text
Locust → Gateway → simulated services → monitoring → predictor
→ controller → control events → authorization gate
```

Automatic enforcement must remain disabled.

## Primitives and ports

- Gateway: `127.0.0.1:8000`
- Locust UI: `127.0.0.1:8089`
- Identity: `127.0.0.1:8001`
- Core API: `127.0.0.1:8002`
- Query: `127.0.0.1:8003`
- Worker: `127.0.0.1:8004`
- Heavy Compute: `127.0.0.1:8005`

## Terminal 1 — start microservices

From `backend`:

```powershell
$env:SENTINELFLOW_INTERNAL_CONTROL_SECRET = (..\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))")
..\.venv\Scripts\python.exe -m app.services.runner
```

Verify:

```powershell
8001..8005 | ForEach-Object {
    Invoke-RestMethod "http://127.0.0.1:$_/health"
}
```

## Terminal 2 — start Gateway

From `backend`:

```powershell
$env:SENTINELFLOW_ADAPTIVE_ENFORCEMENT_ENABLED = "false"
$env:SENTINELFLOW_INTERNAL_CONTROL_SECRET = "<the same secret as Terminal 1>"
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Verify health:

```powershell
$health = Invoke-RestMethod "http://127.0.0.1:8000/api/v1/health"
$health | ConvertTo-Json -Depth 8
```

Expected:

- Service count 5.
- Predictor healthy.
- `adaptivePolicyEnforcement.enabled=false`.
- `adaptivePolicyEnforcement.mode=proposal-only`.

## Demonstration A — normal traffic

Create and start a fixed normal experiment:

```powershell
$body = @{
    name = "University Demo - Baseline"
    scenarioKey = "normal"
    policyMode = "fixed"
    trafficConfig = @{
        users = 5
        spawnRate = 1
        durationSeconds = 30
    }
    configuration = @{ seed = 4242 }
} | ConvertTo-Json -Depth 5

$experiment = Invoke-RestMethod `
    -Method Post `
    -Uri "http://127.0.0.1:8000/api/v1/experiments" `
    -ContentType "application/json" `
    -Body $body

$experimentId = $experiment.id
Invoke-RestMethod `
    -Method Post `
    -Uri "http://127.0.0.1:8000/api/v1/experiments/$experimentId/start"
```

Observe metric and prediction evidence:

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/experiments/$experimentId/metrics?limit=500"
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/experiments/$experimentId/predictions?limit=500"
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/experiments/$experimentId/results"
```

## Demonstration B — increased and sustained traffic

Start an adaptive ramp-up or sustained-load experiment:

```powershell
$body = @{
    name = "University Demo - Sustained Load"
    scenarioKey = "sustained_load"
    policyMode = "adaptive"
    trafficConfig = @{
        users = 30
        spawnRate = 5
        durationSeconds = 30
    }
    configuration = @{ seed = 4242 }
} | ConvertTo-Json -Depth 5

$experiment = Invoke-RestMethod `
    -Method Post `
    -Uri "http://127.0.0.1:8000/api/v1/experiments" `
    -ContentType "application/json" `
    -Body $body

Invoke-RestMethod `
    -Method Post `
    -Uri "http://127.0.0.1:8000/api/v1/experiments/$($experiment.id)/start"
```

Show:

- Locust request throughput.
- Gateway latency and error metrics.
- Prediction status.
- Adaptive control events.

## Demonstration C — service degradation

```powershell
$body = @{
    name = "University Demo - Heavy Compute Degradation"
    scenarioKey = "degraded_service"
    policyMode = "adaptive"
    trafficConfig = @{
        users = 20
        spawnRate = 5
        durationSeconds = 30
        targetService = "heavy_compute"
        degradeAfterSeconds = 5
    }
    configuration = @{ seed = 4242 }
} | ConvertTo-Json -Depth 5

$experiment = Invoke-RestMethod `
    -Method Post `
    -Uri "http://127.0.0.1:8000/api/v1/experiments" `
    -ContentType "application/json" `
    -Body $body

Invoke-RestMethod `
    -Method Post `
    -Uri "http://127.0.0.1:8000/api/v1/experiments/$($experiment.id)/start"
```

Compare CPU, latency, error rate, and available predictions against baseline.

## Demonstration D — policy proposals

Retrieve control events:

```powershell
$experimentId = "<experiment id>"
Invoke-RestMethod `
    "http://127.0.0.1:8000/api/v1/experiments/$experimentId/control-events?limit=500"
```

Retrieve the active policy view:

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/policies/active"
```

Validate a proposal without applying it:

```powershell
$proposal = @{
    serviceKey = "identity"
    proposedRateLimitRps = 64
    version = 2
    policyMode = "adaptive"
    reason = "University demonstration validation"
} | ConvertTo-Json

Invoke-RestMethod `
    -Method Post `
    -Uri "http://127.0.0.1:8000/api/v1/policies/validate" `
    -ContentType "application/json" `
    -Body $proposal
```

Explain:

- `proposed` means the controller generated a proposal.
- `applied` means the Gateway policy boundary accepted it.
- `rejected` means the Gateway rejected it.
- `failed` means application failed.
- In proposal-only mode, no REDUCE or RECOVER proposal should change Gateway policy.

## Demonstration E — authorization safety

Verify default health:

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/health"
```

Verify missing/invalid values in a separate shell:

```powershell
Remove-Item Env:SENTINELFLOW_ADAPTIVE_ENFORCEMENT_ENABLED -ErrorAction SilentlyContinue
```

Only exact `true` enables enforcement. Do not set it during the demonstration.

Direct Gateway enforcer calls are also rejected by the centralized gate.

## Demonstration F — recovery and isolation

Run a recovery experiment:

```powershell
$body = @{
    name = "University Demo - Recovery"
    scenarioKey = "recovery"
    policyMode = "adaptive"
    trafficConfig = @{
        users = 20
        spawnRate = 4
        durationSeconds = 40
        targetService = "heavy_compute"
        degradeAfterSeconds = 10
        degradeDurationSeconds = 12
    }
} | ConvertTo-Json -Depth 5

$experiment = Invoke-RestMethod `
    -Method Post `
    -Uri "http://127.0.0.1:8000/api/v1/experiments" `
    -ContentType "application/json" `
    -Body $body

Invoke-RestMethod `
    -Method Post `
    -Uri "http://127.0.0.1:8000/api/v1/experiments/$($experiment.id)/start"
```

Recovery success should be shown using the Locust time-series trajectory:

- Elevated latency during overload.
- Lower latency after the service degrades/recovery schedule restores.
- No fabricated recovery claim without actual metric and Locust evidence.

Run two separate normal experiments and compare IDs and evidence:

```powershell
$activeOne = "<experiment A id>"
$activeTwo = "<experiment B id>"

Invoke-RestMethod "http://127.0.0.1:8000/api/v1/experiments/$activeOne/predictions"
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/experiments/$activeTwo/predictions"
```

## Troubleshooting

- If a port is busy, inspect the listener and stop only the stale SentinelFlow PID.
- If Locust cannot connect, confirm `--host http://127.0.0.1:8000`.
- If degradation control fails, confirm both service and Gateway share the same `SENTINELFLOW_INTERNAL_CONTROL_SECRET`.
- If database data is unavailable, the local in-memory/file harness can demonstrate the system, but live Supabase persistence remains unverified.
- If prediction is unavailable, do not describe it as low risk or healthy.
