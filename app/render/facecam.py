"""Find the streamer's facecam box: detect faces in a few frames, keep the one that stays in the same place.

Uses OpenCV's YuNet face detector (model downloaded once, ~230 KB). You can always draw the box by hand
in the clip editor instead.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import requests

from ..config import HOME

MODEL_URL = ("https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/"
             "face_detection_yunet_2023mar.onnx")


class FacecamError(RuntimeError):
    pass


def _model_path() -> Path:
    p = HOME / "models" / "face_detection_yunet_2023mar.onnx"
    if not p.exists() or p.stat().st_size < 50_000:
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            r = requests.get(MODEL_URL, timeout=60)
            r.raise_for_status()
        except requests.RequestException as e:
            raise FacecamError(f"Couldn't download the face detector model: {e}") from e
        if len(r.content) < 50_000:
            raise FacecamError("Face detector download looks wrong (file too small).")
        p.write_bytes(r.content)
    return p


def detect(frame_paths: list[Path]) -> dict | None:
    try:
        import cv2
    except ImportError as e:
        raise FacecamError("OpenCV is not installed (pip install opencv-python-headless).") from e
    model = str(_model_path())
    create = getattr(cv2, "FaceDetectorYN", None)
    boxes = []  # normalized (cx, cy, w, h, score)
    det = None
    used = 0
    for fp in frame_paths:
        img = cv2.imread(str(fp))
        if img is None:
            continue
        h, w = img.shape[:2]
        if det is None:
            det = create.create(model, "", (w, h), 0.6, 0.3, 50) if hasattr(create, "create") else cv2.FaceDetectorYN_create(model, "", (w, h), 0.6, 0.3, 50)
        det.setInputSize((w, h))
        _, faces = det.detect(img)
        used += 1
        if faces is None:
            continue
        for f in faces:
            x, y, fw, fh, score = float(f[0]), float(f[1]), float(f[2]), float(f[3]), float(f[-1])
            if fw < w * 0.02:
                continue
            boxes.append(((x + fw / 2) / w, (y + fh / 2) / h, fw / w, fh / h, score))
    if not boxes or used == 0:
        return None
    arr = np.array(boxes)
    # the facecam face sits in (almost) the same spot in every frame
    best, best_n = None, 0
    for b in arr:
        near = arr[(np.abs(arr[:, 0] - b[0]) < 0.05) & (np.abs(arr[:, 1] - b[1]) < 0.05)]
        if len(near) > best_n:
            best, best_n = near, len(near)
    if best is None or best_n < max(2, int(0.3 * used)):
        return None
    cx, cy, fw, fh = np.median(best[:, :4], axis=0)
    cam_w = min(1.0, fw * 3.2)
    cam_h = min(1.0, max(fh * 2.6, cam_w * 9 / 16 * 0.9))
    x = float(np.clip(cx - cam_w / 2, 0, 1 - cam_w))
    y = float(np.clip(cy - cam_h * 0.42, 0, 1 - cam_h))
    return {"x": round(x, 4), "y": round(y, 4), "w": round(float(cam_w), 4), "h": round(float(cam_h), 4),
            "confidence": round(best_n / used, 2)}
