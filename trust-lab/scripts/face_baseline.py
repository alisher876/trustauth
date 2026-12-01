"""Face baseline on LFW (M1, week 6): EER with 95 % CI, 10-fold accuracy, and the face threshold.

Input: the CSV from backend/app/factors/face/experiments/lfw_scores.py (M2), one row per LFW pair:
fold, label (genuine / imposter), score [, quality1, quality2, ...].

    python trust-lab/scripts/face_baseline.py data/lfw/face_scores.csv
    python trust-lab/scripts/face_baseline.py data/lfw/face_scores.csv --target-far 0.001 --resamples 1000

Writes to data/evaluation/face-lfw/ (git-ignored):
    summary.md   the results table for the report and for face/DESIGN.md (paste it)
    folds.csv    the 10 folds one by one
    det_face-lfw.png
Two rows: ALL pairs, and only pairs where both photos pass our own quality checks (if the CSV has them).
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))  # so "trustlab" can be imported

from trustlab.crossval import baseline_summary  # noqa: E402
from trustlab.evaluation import plot_det  # noqa: E402

DEFAULT_OUT = Path("data/evaluation/face-lfw")


def load_pairs(path: Path) -> pd.DataFrame:
    pairs = pd.read_csv(path)
    missing = {"fold", "label", "score"} - set(pairs.columns)
    if missing:
        sys.exit(f"{path} is missing columns: {sorted(missing)}")
    pairs["label"] = pairs["label"].str.strip().str.lower()
    if not set(pairs["label"]) <= {"genuine", "imposter"}:
        sys.exit("label must be genuine / imposter")
    return pairs


def subsets(pairs: pd.DataFrame) -> dict[str, pd.DataFrame]:
    result = {"all pairs": pairs}
    if {"quality1", "quality2"} <= set(pairs.columns):
        ok = pairs[(pairs["quality1"] == "ok") & (pairs["quality2"] == "ok")]
        if ok["fold"].nunique() >= 2 and ok["label"].nunique() == 2:
            result["both photos pass our quality checks"] = ok
        else:
            print(f"(only {len(ok)} pairs pass our quality checks: not enough for a separate row)\n")
    return result


def pct(value: float) -> str:
    return f"{value * 100:.2f} %"


def markdown(results: dict[str, dict], source: Path, target_far: float) -> str:
    lines = [
        f"### Face baseline on LFW ({date.today().isoformat()}, `{source.name}`)",
        "",
        "ArcFace (InsightFace `buffalo_l`) through our pipeline; LFW View 2, 10 folds. "
        "Thresholds in the 10-fold columns are chosen on 9 folds and tested on the 10th.",
        "",
        f"| Pairs | Genuine / imposter | EER [95 % CI] | EER threshold | 10-fold accuracy | Threshold at FAR {pct(target_far)} | FRR there | 10-fold FAR / FRR at that rule |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name, r in results.items():
        lines.append(
            f"| {name} | {r['n_genuine']} / {r['n_imposter']} | {pct(r['eer'])} [{pct(r['eer_ci'][0])}, {pct(r['eer_ci'][1])}] "
            f"| {r['eer_threshold']:.3f} | {pct(r['cv_accuracy'][0])} ± {pct(r['cv_accuracy'][1])} "
            f"| **{r['deploy_threshold']:.3f}** | {pct(r['frr_at_deploy'])} "
            f"| {pct(r['cv_test_far'][0])} / {pct(r['cv_test_frr'][0])} |")
    first = next(iter(results.values()))
    lines += [
        "",
        f"**Face threshold to deploy:** `FACE_THRESHOLD = {first['deploy_threshold']:.3f}` "
        f"(lowest threshold with FAR <= {pct(target_far)} on all {first['n_imposter']} imposter pairs).",
        f"With {first['n_imposter']} imposter pairs, FAR {pct(target_far)} means at most "
        f"{int(target_far * first['n_imposter'])} false accepts: report this with the number.",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--target-far", type=float, default=0.001, help="default 0.001 = 0.1 %% (face/DESIGN.md §3)")
    parser.add_argument("--resamples", type=int, default=1000, help="bootstrap resamples for the EER CI")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    pairs = load_pairs(args.csv)
    parts = subsets(pairs)
    results = {name: baseline_summary(rows, args.target_far, args.resamples) for name, rows in parts.items()}

    args.out.mkdir(parents=True, exist_ok=True)
    text = markdown(results, args.csv, args.target_far)
    (args.out / "summary.md").write_text(text, encoding="utf-8")
    next(iter(results.values()))["folds"].to_csv(args.out / "folds.csv", index=False)
    curves = {name: (rows.loc[rows["label"] == "genuine", "score"].to_numpy(float),
                     rows.loc[rows["label"] == "imposter", "score"].to_numpy(float))
              for name, rows in parts.items()}
    det = plot_det(curves, args.out / "det_face-lfw.png", "DET: face on LFW (ArcFace, our pipeline)")

    # errors="replace": a Windows console (cp1252) must not crash on a character it cannot show
    sys.stdout.reconfigure(errors="replace")
    print(text)
    print(f"written: {args.out / 'summary.md'}, {args.out / 'folds.csv'}, {det}")


if __name__ == "__main__":
    main()
