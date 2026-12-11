"""Keystroke baseline on the CMU Keystroke Benchmark (M1, week 7), through our factor's scoring.

Protocol of Killourhy & Maxion (2009), the dataset's own paper, for each of the 51 subjects:
    enrollment = the subject's first N typings (N = 10, 20, 50, 200; a real user gives 10-20)
    genuine    = the subject's typings 201-400 (always the same, so all N are comparable)
    imposter   = the first 5 typings of each of the other 50 subjects (250)
Scores come from trustlab.keystroke (= keystroke/DESIGN.md §4), so they are on ONE scale for all users.

Reported per N:
    per-subject EER (mean +- sd)    the paper's number; at N = 200 it must be ~0.096 (protocol check)
    pooled EER [95 % CI]            all users together with ONE global threshold, as the factor will run
    10-fold FAR / FRR               threshold chosen on 9 groups of subjects, tested on the 10th (unseen people)
    FAR / FRR at score >= 0.25      the factor's starting threshold (DESIGN.md §4)

    python trust-lab/scripts/keystroke_baseline.py
    python trust-lab/scripts/keystroke_baseline.py --train 10 20 --resamples 200      # quicker

Writes to data/evaluation/keystroke-cmu/ (git-ignored): summary.md, scores_N<n>.csv, det_keystroke-cmu.png
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))  # so "trustlab" can be imported

from trustlab import keystroke  # noqa: E402
from trustlab.crossval import baseline_summary, fast_eer, rates_at  # noqa: E402
from trustlab.evaluation import plot_det  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA = REPO_ROOT / "datasets" / "cmu-keystroke" / "DSL-StrongPasswordData.csv"
DEFAULT_OUT = REPO_ROOT / "data" / "evaluation" / "keystroke-cmu"

GENUINE_TEST = slice(200, 400)  # typings 201-400
IMPOSTER_REPS = 5
START_THRESHOLD = 0.25  # keystroke/DESIGN.md §4
PAPER_EER = 0.096  # scaled Manhattan, Killourhy & Maxion (2009), N = 200
N_FOLDS = 10


def load(path: Path) -> tuple[list[str], dict[str, np.ndarray]]:
    data = pd.read_csv(path)
    features = [c for c in data.columns if c.startswith(("H.", "DD.", "UD."))]
    subjects = sorted(data["subject"].unique())
    # Rows are in typing order (session, rep) inside each subject.
    typings = {s: data.loc[data["subject"] == s].sort_values(["sessionIndex", "rep"])[features].to_numpy(float)
               for s in subjects}
    return subjects, typings


def scores_for(subjects: list[str], typings: dict[str, np.ndarray], n_train: int) -> pd.DataFrame:
    """One row per (subject, test typing): label, score, and fold = subject group (subject-disjoint folds)."""
    rows = []
    for index, subject in enumerate(subjects):
        profile = keystroke.fit(typings[subject][:n_train])
        genuine = keystroke.score(profile, typings[subject][GENUINE_TEST])
        imposter = keystroke.score(profile, np.vstack([typings[o][:IMPOSTER_REPS] for o in subjects if o != subject]))
        fold = index % N_FOLDS
        rows += [{"subject": subject, "fold": fold, "label": "genuine", "score": float(s)} for s in genuine]
        rows += [{"subject": subject, "fold": fold, "label": "imposter", "score": float(s)} for s in imposter]
    return pd.DataFrame(rows)


def per_subject_eer(scores: pd.DataFrame) -> tuple[float, float]:
    """The paper's statistic: EER of each subject on its own, then mean and sd."""
    values = []
    for _, rows in scores.groupby("subject"):
        values.append(fast_eer(rows.loc[rows["label"] == "genuine", "score"],
                               rows.loc[rows["label"] == "imposter", "score"])[0])
    return float(np.mean(values)), float(np.std(values, ddof=1))


def pct(value: float) -> str:
    return f"{value * 100:.1f} %"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--train", type=int, nargs="+", default=[10, 20, 50, 200], help="enrollment typings N")
    parser.add_argument("--target-far", type=float, default=0.05, help="10-fold rule: FAR target (default 5 %%)")
    parser.add_argument("--resamples", type=int, default=1000, help="bootstrap resamples for the EER CI")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    if not args.data.exists():
        sys.exit(f"CMU dataset not found: {args.data} (download DSL-StrongPasswordData.csv, see trust-lab/README.md)")

    subjects, typings = load(args.data)
    args.out.mkdir(parents=True, exist_ok=True)
    lines = [
        f"### Keystroke baseline on CMU ({date.today().isoformat()}, {len(subjects)} subjects)",
        "",
        "Scaled Manhattan + score normalised by each user's own leave-one-out median (keystroke/DESIGN.md §4), "
        "Killourhy & Maxion protocol: genuine = typings 201-400, imposter = first 5 typings of each other subject. "
        f"10-fold = subjects split into {N_FOLDS} groups; the threshold is chosen on 9 groups and tested on unseen people.",
        "",
        f"| Enrollment typings N | Per-subject EER (paper statistic) | Pooled EER [95 % CI], one global threshold "
        f"| EER threshold | 10-fold FAR / FRR at FAR {pct(args.target_far)} rule | FAR / FRR at score ≥ {START_THRESHOLD} |",
        "|---|---|---|---|---|---|",
    ]
    curves = {}
    results = {}
    for n in args.train:
        scores = scores_for(subjects, typings, n)
        scores.to_csv(args.out / f"scores_N{n}.csv", index=False)
        mean_eer, sd_eer = per_subject_eer(scores)
        summary = baseline_summary(scores, target_far=args.target_far, n_resamples=args.resamples)
        genuine = scores.loc[scores["label"] == "genuine", "score"].to_numpy(float)
        imposter = scores.loc[scores["label"] == "imposter", "score"].to_numpy(float)
        far_start, frr_start = rates_at(genuine, imposter, START_THRESHOLD)
        results[n] = summary
        curves[f"N = {n}"] = (genuine, imposter)
        lines.append(
            f"| {n} | {pct(mean_eer)} ± {pct(sd_eer)} | **{pct(summary['eer'])}** "
            f"[{pct(summary['eer_ci'][0])}, {pct(summary['eer_ci'][1])}] | {summary['eer_threshold']:.3f} "
            f"| {pct(summary['cv_test_far'][0])} / {pct(summary['cv_test_frr'][0])} "
            f"| {pct(far_start)} / {pct(frr_start)} |")
        print(f"N = {n}: per-subject EER {mean_eer:.3f}, pooled EER {summary['eer']:.3f}", flush=True)

    realistic = min(args.train, key=lambda n: abs(n - 10))
    lines += [
        "",
        f"**Protocol check:** the paper reports {pct(PAPER_EER)} per-subject EER at N = 200.",
        f"**For the trust table:** accuracy sub-score = 1 − pooled EER at the enrollment size we use "
        f"(N = {realistic}): **{1 - results[realistic]['eer']:.2f}** (CMU, typists of one fixed password; "
        "replaced by volunteer data in weeks 16–19).",
    ]
    text = "\n".join(lines) + "\n"
    (args.out / "summary.md").write_text(text, encoding="utf-8")
    det = plot_det(curves, args.out / "det_keystroke-cmu.png", "DET: keystroke on CMU (our scoring)")
    sys.stdout.reconfigure(errors="replace")
    print()
    print(text)
    print(f"written: {args.out / 'summary.md'}, {det}")


if __name__ == "__main__":
    main()
