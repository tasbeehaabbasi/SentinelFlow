# SentinelFlow ML Evaluation Report — `sf-degradation-gradient_boosting-f888a052b6`

- **Data origin:** `committed_core_experiment_runs`
- **Dataset version:** `core-features-v1+degradation-5s-v2-f888a052b6`
- **Feature / Label spec:** `features-v1` / `degradation-5s-v2`
- **CV Strategy:** `StratifiedGroupKFold` (5 folds)
- **Selected Candidate:** `gradient_boosting` (threshold `0.1`)
- **Controller Risk Bands (separate):** `[0.3, 0.45, 0.7]`

## Candidate Comparison (Train-only CV diagnostics)

| Candidate | Accuracy | Precision | Recall | F1 | FN | Brier | Latency (ms/sample) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `logistic_regression` | 0.8992 | 0.5537 | 0.9266 | 0.6932 | 397 | 0.0693 | 0.0003 |
| `decision_tree` | 0.9626 | 0.8301 | 0.8749 | 0.8519 | 677 | 0.0309 | 0.0002 |
| `random_forest` | 0.9484 | 0.7309 | 0.9181 | 0.8139 | 443 | 0.0546 | 0.0023 |
| `svc` | 0.9602 | 0.8130 | 0.8784 | 0.8444 | 658 | 0.0354 | 0.4266 |
| `gradient_boosting` | 0.9638 | 0.8441 | 0.8654 | 0.8546 | 728 | 0.0285 | 0.0071 |

## Final Untouched Committed Test Evaluation

- **Accuracy:** 0.9479
- **Precision:** 0.7294
- **Recall:** 0.9173
- **F1:** 0.8126
- **Confusion Matrix (TP/FP/TN/FN):** {'tp': 1674, 'fp': 621, 'tn': 12372, 'fn': 151}
- **Brier Score:** 0.0286

## Limitations

