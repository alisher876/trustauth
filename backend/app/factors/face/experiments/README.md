# Face experiments (M2)

Prototype scripts for the face factor. They use heavy libraries (InsightFace, ONNX Runtime, MediaPipe)
that are not in the backend Docker image, so run them in a local virtual environment.

| File | What it does |
|---|---|
| `compare.py` | Prints the cosine similarity between the face in one photo and the faces in other photos |
| `webcam_demo.py` | Live camera: similarity to an enrolled face, eye aspect ratio (EAR), blink count, face brightness |
| `liveness.py` | Pure functions: EAR and blink counting (used by the webcam demo; reused in week 7) |

## 1. Setup

From the repository root:

```sh
python -m venv .venv-face
.venv-face\Scripts\activate          # Windows PowerShell;  source .venv-face/bin/activate on macOS/Linux
pip install -r backend/app/factors/face/experiments/requirements.txt
```

**Downloads on first run (not in git):**
- InsightFace model pack `buffalo_l` (~280 MB) → `C:\Users\<you>\.insightface\models\buffalo_l\`
- MediaPipe face landmarker model (~4 MB) → `datasets/models/face_landmarker.task` (webcam demo only)

### Windows notes

- With the versions in `requirements.txt`, pip installs **prebuilt wheels**, so no compiler is needed.
- Older InsightFace versions (0.7.x) have no Windows wheel and need **Microsoft C++ Build Tools**
  ("Desktop development with C++" workload). If pip prints `error: Microsoft Visual C++ 14.0 or greater
  is required`, either install the build tools or make sure you are using the pinned versions.
- **MediaPipe 1.x removed `mediapipe.solutions` (the old `face_mesh` API).** Tutorials that use
  `mp.solutions.face_mesh.FaceMesh` will fail with `AttributeError`. We use the Tasks API
  (`mediapipe.tasks.python.vision.FaceLandmarker`), which gives the same 468 landmark indices (+10 iris
  points).
- Webcam privacy: Windows may ask to allow camera access for Python (Settings → Privacy → Camera →
  "Let desktop apps access your camera").

## 2. compare.py

```sh
python backend/app/factors/face/experiments/compare.py person1_a.jpg person1_b.jpg person2.jpg
```

Expected output (the first image is compared with each of the others):

```
person1_a.jpg vs person1_b.jpg: similarity = 0.6xx  -> same person?
person1_a.jpg vs person2.jpg:   similarity = 0.0xx  -> different person?
```

Same person usually scores **0.4–0.8**, different people **0–0.3**. The threshold `0.35` in the script
is only a starting value; the real one is chosen on LFW in week 6 (see [`../DESIGN.md`](../DESIGN.md) §3).

Use photos of yourselves (team members, with consent) or LFW images. Put them in `datasets/` (git-ignored),
**never commit face images**.

### Results so far

LFW's website could not be reached when this was first tested (2026-11-20), so the first check used
the group photo bundled with InsightFace (`insightface.data.get_image("t1")`): six faces of different
people, plus altered copies of one face (mirror, darker, rotated, low-quality JPEG) as "same person".

| Comparison (reference = face 0) | Similarity | Demo verdict (0.35) |
|---|---|---|
| mirrored copy | 0.945 | same |
| darkened to 35% brightness | 0.958 | same |
| rotated 12° | 0.975 | same |
| JPEG quality 15 | 0.915 | same |
| 5 different people (faces 1–5) | −0.019 … 0.081 | different |

The code works and separates people clearly. **Caution:** altered copies of *one* photo score much higher
(> 0.9) than two *different* photos of the same person will (typically 0.4–0.8), so this does not test
the threshold yet. CPU run time: ~9 s for 10 images including model loading.

MediaPipe check on the same face: 1 face, 478 landmarks, EAR = 0.113. The person in that photo is looking
down with the eyelids almost closed, so a low value is correct. It also shows a design risk: **looking
down lowers the EAR**, so the blink detector needs the open → closed → open sequence, not just one low value.

**To do (task 2 "done when"):** run it on at least 3 real same-person pairs (two *different* photos of
the same person) and 3 different-person pairs, e.g. team members' photos or LFW, and add the numbers here.

## 3. webcam_demo.py

```sh
python backend/app/factors/face/experiments/webcam_demo.py my_photo.jpg   # compare with a photo
python backend/app/factors/face/experiments/webcam_demo.py                # press E to enroll from the camera
```

Keys: **E** enroll the current face, **Q** / **Esc** quit. The window shows:
- **similarity** to the enrolled face (updated every 5th frame, because ArcFace is slow on CPU);
- **EAR**: about 0.25–0.35 with open eyes, below 0.2 when closed. Blink and watch it drop;
- **blinks** in the last ~10 s (open → closed → open, see `liveness.py`);
- **brightness** of the face box and whether it counts as `dim` (< 70, first guess).

Things to try and note for the DESIGN.md: similarity in normal vs dim light, with glasses, at different
distances; whether every blink is counted; what a printed photo does (EAR should not change).

## 4. liveness.py

```sh
python backend/app/factors/face/experiments/liveness.py    # prints "liveness.py self-check passed"
```

## 5. frame_to_embedding.py (week 4: camera frame → embedding, end to end)

Uses the backend's own face code, [`../pipeline.py`](../pipeline.py), so it shows the exact path a frame
from the browser will take:

```
webcam frame → 640x480 JPEG data URL (as the browser sends it) → decode → detect face
             → quality checks (one face, ≥ 112 px, det_score ≥ 0.6, not blurry) → ArcFace embedding
```

```sh
python backend/app/factors/face/experiments/frame_to_embedding.py                        # webcam
python backend/app/factors/face/experiments/frame_to_embedding.py --images me1.jpg me2.jpg other.jpg
```

It enrolls a template from the first batch (or the first image), verifies the second batch (or the other
images) against it, and prints per frame: usable or why not, detector score, brightness (normal/dim),
similarity, and the **time per frame** compared with the 3-second target.

### Results so far (week 4)

First run on 2026-11-26, using crops of the InsightFace sample photo (no real webcam yet), CPU only:

| Frame (verify) | Result |
|---|---|
| Same face, mirrored | usable, brightness 199 (normal), similarity **0.944** → match |
| Same face, darkened to 30% | usable, brightness 60 (**dim**), similarity **0.932** → match |
| Same face, blurred | refused: `blurry` |
| Two other people | usable, similarity **0.007** and **0.071** → no match |

**Findings to use in the week 5–6 design:**

1. **Speed.** On the laptop used here one frame took **0.9–3.3 s** (detection + ArcFace, CPU; it varies with
   the laptop's load). So within the 3-second target only **1–3 frames can be fully analysed**, not 15 or 5.
   Options: detection size 320 instead of 640 (faster), analyse 2–3 frames with ArcFace and run the fast
   MediaPipe blink check on all frames. **Measure on your own laptop and the phone setup.**
2. **The first runs are slow** (model warm-up, up to ~4 s): the backend must load and warm up the model
   once at start, not at the first login.
3. **Dim light and the blur check.** A first version of the sharpness check rejected dim faces as
   "blurry" (darker = less contrast = fewer visible edges). Fixed: sharpness is now measured relative to
   the contrast, so dimming does not change it (`pipeline.py`, `sharpness()`). Threshold 0.01 and minimum
   contrast 3 come from a few images; **tune them on real webcam frames in week 5**.
4. **Enlarged images look blurry.** Enlarging a small face 2× or more can push it under the sharpness
   threshold. Real webcam frames are not enlarged, so this matters only for test images.
5. A browser frame (640×480 JPEG, quality 0.8) is about 20–60 KB, so 15 frames fit easily in the 2 MB limit.

**Still to do (you):** run it with your **webcam** (no `--images`), in normal and dim light, and with a
second person, and add your numbers here.

