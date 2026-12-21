"""Experiment-aware dataset partitioning and run-preserving CV splits."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import numpy as np
import pandas as pd
from sklearn.model_selection import GroupKFold, StratifiedGroupKFold


CORE_CAMPAIGN = "core"
COMMITTED_CORE_SPLITS: frozenset[str] = frozenset({"train", "validation", "test"})


@dataclass(frozen=True)
class HeldOutPartition:
    """Disjoint development vs. untouched held-out split grouped by `experiment_id`."""

    dev_indices: np.ndarray
    held_out_indices: np.ndarray
    dev_experiment_ids: tuple[str, ...]
    held_out_experiment_ids: tuple[str, ...]
    strategy: str
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class CommittedCorePartition:
    """Exact, experiment-isolated committed Core partitions."""

    train_indices: np.ndarray
    validation_indices: np.ndarray
    test_indices: np.ndarray
    train_experiment_ids: tuple[str, ...]
    validation_experiment_ids: tuple[str, ...]
    test_experiment_ids: tuple[str, ...]
    strategy: str = "committed_core_experiment_split"


@dataclass(frozen=True)
class GroupCVFold:
    """One run-isolated cross-validation fold."""

    fold_index: int
    train_indices: np.ndarray
    val_indices: np.ndarray
    train_experiment_ids: tuple[str, ...]
    val_experiment_ids: tuple[str, ...]


@dataclass(frozen=True)
class GroupCVPlan:
    """Complete run-aware cross-validation plan over development runs."""

    strategy: str
    n_splits: int
    folds: tuple[GroupCVFold, ...]
    fallback_reason: str | None


def _validate_inputs(
    X: pd.DataFrame | np.ndarray,
    y: pd.Series | np.ndarray,
    groups: pd.Series | np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    n = len(X)
    y_arr = np.asarray(y, dtype=np.int64)
    g_arr = np.asarray(groups, dtype=object)
    if len(y_arr) != n or len(g_arr) != n:
        raise ValueError("X, y, and groups must have identical lengths")
    if n == 0:
        raise ValueError("Cannot split an empty dataset")
    if pd.isna(g_arr).any():
        raise ValueError("groups must not contain missing experiment_id values")
    return y_arr, np.asarray([str(g) for g in g_arr], dtype=object)


def partition_committed_core_splits(training_df: pd.DataFrame) -> CommittedCorePartition:
    """Use only pre-committed Core train/validation/test experiment assignments.

    This intentionally has no randomization or held-out fraction parameter. A
    malformed provenance/split mapping is rejected before any model fitting or
    cross-validation can begin.
    """
    required = {"campaign", "split", "experiment_id", "label"}
    missing = sorted(required.difference(training_df.columns))
    if missing:
        raise ValueError(f"training_df is missing committed Core split columns: {missing}")
    if training_df.empty:
        raise ValueError("Cannot partition an empty Core training DataFrame")
    if training_df["experiment_id"].isna().any() or training_df["split"].isna().any():
        raise ValueError("Committed Core partition requires non-null experiment_id and split values")

    campaigns = set(training_df["campaign"].dropna().astype(str))
    if training_df["campaign"].isna().any() or campaigns != {CORE_CAMPAIGN}:
        raise ValueError(
            "Only campaign='core' is authorized for Core model development; "
            f"got {sorted(campaigns)!r}"
        )
    split_values = set(training_df["split"].astype(str))
    if split_values != COMMITTED_CORE_SPLITS:
        raise ValueError(
            f"Core training data must retain all committed splits {sorted(COMMITTED_CORE_SPLITS)!r}; "
            f"got {sorted(split_values)!r}"
        )

    exp_split = training_df[["experiment_id", "split"]].astype(str).drop_duplicates()
    ambiguous = exp_split["experiment_id"].duplicated(keep=False)
    if ambiguous.any():
        examples = sorted(exp_split.loc[ambiguous, "experiment_id"].unique().tolist())[:5]
        raise ValueError(f"Experiment(s) cross committed split boundaries: {examples}")

    indices = {
        split: np.flatnonzero(training_df["split"].astype(str).to_numpy() == split).astype(np.int64)
        for split in ("train", "validation", "test")
    }
    experiments = {
        split: tuple(
            sorted(training_df.iloc[indices[split]]["experiment_id"].astype(str).unique().tolist())
        )
        for split in ("train", "validation", "test")
    }
    if any(len(experiments[split]) == 0 for split in experiments):
        raise ValueError("Each committed Core partition must retain at least one experiment")
    if not (
        set(experiments["train"]).isdisjoint(experiments["validation"])
        and set(experiments["train"]).isdisjoint(experiments["test"])
        and set(experiments["validation"]).isdisjoint(experiments["test"])
    ):
        raise AssertionError("Experiment leakage detected across committed Core split boundaries")

    return CommittedCorePartition(
        train_indices=indices["train"],
        validation_indices=indices["validation"],
        test_indices=indices["test"],
        train_experiment_ids=experiments["train"],
        validation_experiment_ids=experiments["validation"],
        test_experiment_ids=experiments["test"],
    )


def partition_held_out_runs(
    X: pd.DataFrame | np.ndarray,
    y: pd.Series | np.ndarray,
    groups: pd.Series | np.ndarray,
    *,
    held_out_fraction: float = 0.2,
    held_out_experiment_ids: Iterable[str] | None = None,
    random_state: int = 42,
) -> HeldOutPartition:
    """Reserve untouched held-out `experiment_id` runs before any CV or fitting."""
    y_arr, g_arr = _validate_inputs(X, y, groups)
    unique_runs = sorted(set(g_arr.tolist()))
    n_runs = len(unique_runs)
    if n_runs < 2:
        raise ValueError(
            f"At least 2 independent experiment runs are required to create a held-out split; got {n_runs}"
        )

    warnings: list[str] = []
    if held_out_experiment_ids is not None:
        selected = tuple(sorted({str(eid) for eid in held_out_experiment_ids}))
        if not selected:
            raise ValueError("held_out_experiment_ids cannot be empty when explicitly provided")
        unknown = [eid for eid in selected if eid not in unique_runs]
        if unknown:
            raise ValueError(f"Unknown held_out_experiment_ids not present in groups: {unknown}")
        if len(selected) >= n_runs:
            raise ValueError("At least one experiment run must remain in the development set")
        held_out_set = set(selected)
        strategy = "explicit_experiment_ids"
    else:
        if not (0.0 < held_out_fraction < 1.0):
            raise ValueError(f"held_out_fraction must be in (0, 1), got {held_out_fraction}")
        n_held_out = max(1, int(round(n_runs * held_out_fraction)))
        n_held_out = min(n_held_out, n_runs - 1)

        rng = np.random.default_rng(random_state)
        shuffled_runs = list(unique_runs)
        rng.shuffle(shuffled_runs)

        # Prefer a partition where both dev and held-out sets contain both classes.
        run_classes = {
            eid: set(np.unique(y_arr[g_arr == eid]).tolist()) for eid in unique_runs
        }
        chosen_held_out: list[str] | None = None

        # Try stratified run selection (runs with positives vs negative-only runs).
        pos_runs = [eid for eid in shuffled_runs if 1 in run_classes[eid]]
        neg_only_runs = [eid for eid in shuffled_runs if 1 not in run_classes[eid]]

        if len(pos_runs) >= 2 and len(neg_only_runs) >= 2 and n_held_out >= 2:
            target_pos = max(1, min(len(pos_runs) - 1, round(n_held_out * len(pos_runs) / n_runs)))
            target_neg = n_held_out - target_pos
            if 1 <= target_neg <= len(neg_only_runs) - 1:
                candidate = pos_runs[:target_pos] + neg_only_runs[:target_neg]
                if len(candidate) == n_held_out:
                    chosen_held_out = candidate

        if chosen_held_out is None:
            # Search deterministic candidate combinations for two-class coverage on both sides.
            for shift in range(n_runs):
                rotated = shuffled_runs[shift:] + shuffled_runs[:shift]
                candidate = rotated[:n_held_out]
                cand_set = set(candidate)
                ho_mask = np.isin(g_arr, list(cand_set))
                dev_mask = ~ho_mask
                if (
                    len(np.unique(y_arr[ho_mask])) == 2
                    and len(np.unique(y_arr[dev_mask])) == 2
                ):
                    chosen_held_out = candidate
                    break

        if chosen_held_out is None:
            chosen_held_out = shuffled_runs[:n_held_out]
            warnings.append(
                "Could not achieve both positive and negative classes in both dev and held-out splits."
            )

        held_out_set = set(chosen_held_out)
        strategy = "group_stratified_run_partition"

    held_out_mask = np.isin(g_arr, list(held_out_set))
    dev_mask = ~held_out_mask

    dev_indices = np.flatnonzero(dev_mask)
    held_out_indices = np.flatnonzero(held_out_mask)
    dev_runs = tuple(sorted(set(g_arr[dev_indices].tolist())))
    held_out_runs = tuple(sorted(set(g_arr[held_out_indices].tolist())))

    assert set(dev_runs).isdisjoint(set(held_out_runs))

    if len(np.unique(y_arr[dev_indices])) < 2:
        warnings.append("Development partition contains only one target class.")
    if len(np.unique(y_arr[held_out_indices])) < 2:
        warnings.append("Held-out partition contains only one target class.")

    return HeldOutPartition(
        dev_indices=dev_indices,
        held_out_indices=held_out_indices,
        dev_experiment_ids=dev_runs,
        held_out_experiment_ids=held_out_runs,
        strategy=strategy,
        warnings=tuple(warnings),
    )


def _build_folds_from_splitter(
    splitter: StratifiedGroupKFold | GroupKFold,
    X: pd.DataFrame | np.ndarray,
    y_arr: np.ndarray,
    g_arr: np.ndarray,
) -> list[GroupCVFold]:
    folds: list[GroupCVFold] = []
    for fold_idx, (train_idx, val_idx) in enumerate(splitter.split(X, y_arr, g_arr)):
        train_runs = tuple(sorted(set(g_arr[train_idx].tolist())))
        val_runs = tuple(sorted(set(g_arr[val_idx].tolist())))
        if not set(train_runs).isdisjoint(set(val_runs)):
            raise AssertionError("Group leakage detected across CV fold boundary")
        folds.append(
            GroupCVFold(
                fold_index=fold_idx,
                train_indices=np.asarray(train_idx, dtype=np.int64),
                val_indices=np.asarray(val_idx, dtype=np.int64),
                train_experiment_ids=train_runs,
                val_experiment_ids=val_runs,
            )
        )
    return folds


def create_group_cv_splits(
    X: pd.DataFrame | np.ndarray,
    y: pd.Series | np.ndarray,
    groups: pd.Series | np.ndarray,
    *,
    n_splits: int = 5,
    random_state: int = 42,
) -> GroupCVPlan:
    """Create run-aware CV splits, preferring `StratifiedGroupKFold` with `GroupKFold` fallback."""
    if n_splits < 2:
        raise ValueError(f"n_splits must be >= 2, got {n_splits}")
    y_arr, g_arr = _validate_inputs(X, y, groups)

    unique_runs = sorted(set(g_arr.tolist()))
    n_runs = len(unique_runs)
    if n_runs < 2:
        raise ValueError(
            f"Run-aware CV requires at least 2 experiment runs; got {n_runs}"
        )

    effective_splits = min(n_splits, n_runs)
    fallback_reasons: list[str] = []

    if effective_splits < n_splits:
        fallback_reasons.append(
            f"Requested {n_splits} folds reduced to {effective_splits} to match {n_runs} available runs."
        )

    # Prefer StratifiedGroupKFold when enough runs and class diversity exist.
    unique_classes = np.unique(y_arr)
    if len(unique_classes) >= 2:
        try:
            sgkf = StratifiedGroupKFold(
                n_splits=effective_splits,
                shuffle=True,
                random_state=random_state,
            )
            sgkf_folds = _build_folds_from_splitter(sgkf, X, y_arr, g_arr)
            all_train_two_class = all(
                len(np.unique(y_arr[f.train_indices])) >= 2 for f in sgkf_folds
            )
            if all_train_two_class:
                single_val_folds = [
                    f.fold_index
                    for f in sgkf_folds
                    if len(np.unique(y_arr[f.val_indices])) < 2
                ]
                if single_val_folds:
                    fallback_reasons.append(
                        f"StratifiedGroupKFold validation fold(s) {single_val_folds} contain a single class due to run distribution."
                    )
                return GroupCVPlan(
                    strategy="StratifiedGroupKFold",
                    n_splits=effective_splits,
                    folds=tuple(sgkf_folds),
                    fallback_reason="; ".join(fallback_reasons) if fallback_reasons else None,
                )
            fallback_reasons.append(
                "StratifiedGroupKFold produced a single-class training fold; falling back to GroupKFold."
            )
        except ValueError as exc:
            fallback_reasons.append(
                f"StratifiedGroupKFold unavailable ({type(exc).__name__}); falling back to GroupKFold."
            )
    else:
        fallback_reasons.append(
            "Only one target class present; StratifiedGroupKFold not viable, using GroupKFold."
        )

    gkf = GroupKFold(n_splits=effective_splits)
    gkf_folds = _build_folds_from_splitter(gkf, X, y_arr, g_arr)
    return GroupCVPlan(
        strategy="GroupKFold",
        n_splits=effective_splits,
        folds=tuple(gkf_folds),
        fallback_reason="; ".join(fallback_reasons) if fallback_reasons else None,
    )
