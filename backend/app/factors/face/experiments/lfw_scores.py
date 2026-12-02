"""Week 6: run the LFW benchmark pairs through OUR face pipeline and write one score per pair.

LFW "View 2" (pairs.txt): 10 folds x (300 same-person pairs + 300 different-person pairs) = 6000 pairs.
For every image: detect faces, take the face nearest the image centre (LFW photos are centred on the
person; other people can be in the background), ArcFace embedding. For every pair: cosine similarity,
clipped to 0..1 like FactorResult.score. M1's face_baseline.py then computes EER, the threshold at
FAR 0.1 % (10-fold cross-validation) and DET curves from the CSV (docs/decisions.md D2).

Our quality checks (pipeline.quality_problem) are RECORDED per image, not applied: LFW faces are about
100-120 px wide in 250x250 photos, so the 112 px rule would drop many of them. The CSV keeps both, so M1
can report "all pairs" and "pairs that pass our checks".

Get LFW once (public research dataset, never committed; datasets/ is git-ignored):
    pip install scikit-learn
    python -c "from sklearn.datasets import fetch_lfw_pairs; fetch_lfw_pairs(subset='10_folds', data_home='datasets/lfw', download_if_missing=True)"
    -> datasets/lfw/lfw_home/lfw_funneled/<Name>/<Name>_0001.jpg   and   datasets/lfw/lfw_home/pairs.txt

Run from the repository root, in the face environment (about 1-3 s per image on a laptop CPU: the
~7700 images take hours, so it saves its progress and continues where it stopped):
    python backend/app/factors/face/experiments/lfw_scores.py --folds 1     # first try: 600 pairs
    python backend/app/factors/face/experiments/lfw_scores.py               # all 6000 pairs
Then:  python trust-lab/scripts/face_baseline.py data/lfw/face_scores.csv
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))  # the backend folder, so "app" can be imported

from app.factors.face.pipeline import FaceEmbedder, quality_problem, similarity  # noqa: E402

DEFAULT_LFW = Path("datasets/lfw/lfw_home/lfw_funneled")
DEFAULT_PAIRS = Path("datasets/lfw/lfw_home/pairs.txt")
DEFAULT_OUT = Path("data/lfw/face_scores.csv")
DEFAULT_CACHE = Path("data/lfw/embeddings.npz")  # git-ignored (data/); embeddings of a public dataset


def read_pairs(path: Path) -> list[dict]:
    """pairs.txt -> [{fold, label, name1, num1, name2, num2}]. First line: "<folds> <pairs per half>"."""
    lines = [line.split() for line in path.read_text().splitlines() if line.strip()]
    n_folds, per_half = (int(x) for x in lines[0][:2])
    body = lines[1:]
    if len(body) != n_folds * 2 * per_half:
        raise ValueError(f"{path}: expected {n_folds * 2 * per_half} pairs, found {len(body)}")
    pairs = []
    for i, fields in enumerate(body):
        fold = i // (2 * per_half)
        if len(fields) == 3:  # same person:  name  n1  n2
            name, a, b = fields
            pairs.append({"fold": fold, "label": "genuine", "name1": name, "num1": int(a), "name2": name, "num2": int(b)})
        elif len(fields) == 4:  # two people:  name1  n1  name2  n2
            pairs.append({"fold": fold, "label": "imposter", "name1": fields[0], "num1": int(fields[1]),
                          "name2": fields[2], "num2": int(fields[3])})
        else:
            raise ValueError(f"{path}: bad line {i + 2}: {' '.join(fields)}")
    return pairs


def image_path(root: Path, name: str, num: int) -> Path:
    return root / name / f"{name}_{num:04d}.jpg"


def central_face(faces, image: np.ndarray):
    """The detected face whose box centre is nearest the image centre (None if no face)."""
    if not faces:
        return None
    cy, cx = image.shape[0] / 2, image.shape[1] / 2
    return min(faces, key=lambda f: ((f.bbox[0] + f.bbox[2]) / 2 - cx) ** 2 + ((f.bbox[1] + f.bbox[3]) / 2 - cy) ** 2)


def embed_image(embedder: FaceEmbedder, path: Path) -> tuple[np.ndarray | None, str]:
    """(embedding or None, quality): quality is "ok", a pipeline reason ("too_small", "blurry", ...),
    "no_face" or "unreadable"."""
    image = cv2.imread(str(path))
    if image is None:
        return None, "unreadable"
    face = central_face(embedder._model().get(image), image)
    if face is None:
        return None, "no_face"
    return face.normed_embedding, quality_problem(image, [face]) or "ok"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lfw", type=Path, default=DEFAULT_LFW)
    parser.add_argument("--pairs", type=Path, default=DEFAULT_PAIRS)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--folds", type=int, default=None, help="only the first N folds (quick runs)")
    args = parser.parse_args()

    pairs = read_pairs(args.pairs)
    if args.folds:
        pairs = [p for p in pairs if p["fold"] < args.folds]
    images = sorted({(p["name1"], p["num1"]) for p in pairs} | {(p["name2"], p["num2"]) for p in pairs})
    print(f"{len(pairs)} pairs, {len(images)} images")

    # Embeddings already computed in an earlier run (the run can be stopped and started again).
    cache: dict[str, tuple[np.ndarray | None, str]] = {}
    if args.cache.exists():
        data = np.load(args.cache, allow_pickle=False)
        for key, quality in zip(data["keys"], data["quality"]):
            cache[str(key)] = (data["emb_" + str(key)] if "emb_" + str(key) in data else None, str(quality))
        print(f"{len(cache)} images from the cache {args.cache}")

    def save_cache():
        args.cache.parent.mkdir(parents=True, exist_ok=True)
        keys = sorted(cache)
        arrays = {"emb_" + k: v[0] for k, v in cache.items() if v[0] is not None}
        np.savez(args.cache, keys=np.array(keys), quality=np.array([cache[k][1] for k in keys]), **arrays)

    embedder = FaceEmbedder()
    todo = [(n, i) for n, i in images if f"{n}_{i:04d}" not in cache]
    started = time.perf_counter()
    for done, (name, num) in enumerate(todo, 1):
        cache[f"{name}_{num:04d}"] = embed_image(embedder, image_path(args.lfw, name, num))
        if done % 100 == 0 or done == len(todo):
            save_cache()
            rate = (time.perf_counter() - started) / done
            print(f"  {done}/{len(todo)} images, {rate:.2f} s/image, about {rate * (len(todo) - done) / 60:.0f} min left")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    counts = {"genuine": [], "imposter": []}
    with args.out.open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["fold", "label", "score", "similarity", "quality1", "quality2", "name1", "num1", "name2", "num2"])
        for p in pairs:
            e1, q1 = cache[f"{p['name1']}_{p['num1']:04d}"]
            e2, q2 = cache[f"{p['name2']}_{p['num2']:04d}"]
            # No face found in one photo: the pair cannot match, as at a real login (score 0).
            sim = similarity(e1, e2) if e1 is not None and e2 is not None else 0.0
            writer.writerow([p["fold"], p["label"], round(max(0.0, sim), 5), round(sim, 5), q1, q2,
                             p["name1"], p["num1"], p["name2"], p["num2"]])
            counts[p["label"]].append(max(0.0, sim))
    qualities = [q for _, q in cache.values()]
    print(f"\nwrote {args.out}")
    print("image quality:", {q: qualities.count(q) for q in sorted(set(qualities))})
    for label, scores in counts.items():
        print(f"{label:9s} pairs: {len(scores)}, median score {np.median(scores):.3f}")
    print("next: python trust-lab/scripts/face_baseline.py", args.out)


if __name__ == "__main__":
    main()
