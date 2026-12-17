# -*- coding: utf-8 -*-

import logging
import os
import threading
import time

from . import face_detection as presence

_logger = logging.getLogger(__name__)

PAD_MODEL = "face_antispoof_minifasnetv2.onnx"
PAD_MODEL_NAME = "MiniFASNetV2 2.7_80x80"
PAD_MODEL_SHA256 = "0cbe5caec95c31de9d2ef845cb85407d76aecd1b6a2c0e343f7d35306bfbccb8"
PAD_INPUT_SIZE = 80
PAD_CROP_SCALE = 2.7
PAD_CLASS_PAPER = 0
PAD_CLASS_LIVE = 1
PAD_CLASS_SCREEN = 2
PAD_LIVE_THRESHOLD = 0.80
PAD_SCREEN_THRESHOLD = 0.50
PAD_PRINT_THRESHOLD = 0.50

_pad_lock = threading.Lock()
_pad_net = None
_pad_failed = False


def pad_model_path():
    return os.path.normpath(os.path.join(
        os.path.dirname(__file__), "..", "data", PAD_MODEL,
    ))


def model_available():
    """Load and cache the PAD model, returning False instead of raising."""
    return _get_pad_net() is not None


def _get_pad_net():
    global _pad_net, _pad_failed
    if _pad_failed:
        return None
    if _pad_net is not None:
        return _pad_net
    with _pad_lock:
        if _pad_failed:
            return None
        if _pad_net is not None:
            return _pad_net
        try:
            import cv2

            presence.configure_cv_threads()
            path = pad_model_path()
            if not os.path.isfile(path):
                _logger.warning("Face anti-spoofing model is missing at %s.", path)
                _pad_failed = True
                return None
            _pad_net = cv2.dnn.readNetFromONNX(path)
            return _pad_net
        except Exception:
            _logger.exception("Could not load the face anti-spoofing model.")
            _pad_failed = True
            return None


def _softmax(values):
    import numpy as np

    array = np.asarray(values, dtype=np.float32).reshape(-1)
    if array.size != 3:
        return None
    shifted = array - float(np.max(array))
    exp = np.exp(shifted)
    total = float(np.sum(exp))
    if total <= 0:
        return None
    return (exp / total).astype(np.float32).tolist()


def _new_box(src_w, src_h, x, y, box_w, box_h, scale):
    """Return the expanded crop box used by the upstream MiniFASNet pipeline."""
    if box_w <= 0 or box_h <= 0 or src_w < 2 or src_h < 2:
        return None
    scale = min((src_h - 1) / box_h, min((src_w - 1) / box_w, float(scale)))
    new_width = box_w * scale
    new_height = box_h * scale
    center_x = box_w / 2.0 + x
    center_y = box_h / 2.0 + y
    left = center_x - new_width / 2.0
    top = center_y - new_height / 2.0
    right = center_x + new_width / 2.0
    bottom = center_y + new_height / 2.0
    if left < 0:
        right -= left
        left = 0
    if top < 0:
        bottom -= top
        top = 0
    if right > src_w - 1:
        left -= right - src_w + 1
        right = src_w - 1
    if bottom > src_h - 1:
        top -= bottom - src_h + 1
        bottom = src_h - 1
    left, top = int(left), int(top)
    right, bottom = int(right), int(bottom)
    if right <= left or bottom <= top:
        return None
    return left, top, right, bottom


def crop_face_for_pad(image, face, scale=PAD_CROP_SCALE):
    """Crop a face with context, as expected by MiniFASNet (2.7x by default)."""
    height, width = image.shape[:2]
    box = _new_box(
        width,
        height,
        float(face["x"]),
        float(face["y"]),
        float(face["w"]),
        float(face["h"]),
        scale,
    )
    if not box:
        return None
    left, top, right, bottom = box
    crop = image[top:bottom + 1, left:right + 1]
    if crop is None or crop.size == 0:
        return None
    return crop


def preprocess_crop(crop):
    """Return a 1x3x80x80 float32 BGR blob in the model's [0, 255] range."""
    import cv2
    import numpy as np

    resized = cv2.resize(crop, (PAD_INPUT_SIZE, PAD_INPUT_SIZE))
    array = resized.astype(np.float32)
    return np.transpose(array, (2, 0, 1))[None]


def predict_crop(crop):
    """Classify a face crop as paper / live / screen."""
    result = {
        "available": False,
        "paper_score": None,
        "live_score": None,
        "screen_score": None,
        "outcome": "error",
        "error": False,
    }
    net = _get_pad_net()
    if net is None:
        result["error"] = "anti_spoof_unavailable"
        return result
    try:
        import numpy as np

        blob = preprocess_crop(crop)
        with _pad_lock:
            net.setInput(blob)
            output = net.forward()
        probabilities = _softmax(np.asarray(output, dtype=np.float32).reshape(-1))
        if probabilities is None:
            result["error"] = "anti_spoof_bad_output"
            return result
        result.update({
            "available": True,
            "paper_score": float(probabilities[PAD_CLASS_PAPER]),
            "live_score": float(probabilities[PAD_CLASS_LIVE]),
            "screen_score": float(probabilities[PAD_CLASS_SCREEN]),
            "outcome": classify_scores(
                probabilities[PAD_CLASS_PAPER],
                probabilities[PAD_CLASS_LIVE],
                probabilities[PAD_CLASS_SCREEN],
            ),
        })
        return result
    except Exception:
        _logger.exception("Face anti-spoofing inference failed.")
        result["error"] = "anti_spoof_error"
        return result


def classify_scores(paper_score, live_score, screen_score,
                    live_threshold=PAD_LIVE_THRESHOLD,
                    screen_threshold=PAD_SCREEN_THRESHOLD,
                    print_threshold=PAD_PRINT_THRESHOLD):
    """Map three softmax scores to an admin-facing liveness outcome."""
    paper_score = float(paper_score)
    live_score = float(live_score)
    screen_score = float(screen_score)
    if screen_score >= float(screen_threshold) and screen_score >= live_score:
        return "screen_replay_suspected"
    if paper_score >= float(print_threshold) and paper_score >= live_score:
        return "print_suspected"
    if live_score >= float(live_threshold):
        return "live"
    return "uncertain"


def classify_face(image, face):
    crop = crop_face_for_pad(image, face)
    if crop is None:
        return {
            "available": False,
            "paper_score": None,
            "live_score": None,
            "screen_score": None,
            "outcome": "error",
            "error": "bad_face_crop",
        }
    return predict_crop(crop)


def analyze_photo(image_bytes):
    """Run YuNet detection and, for exactly one face, MiniFASNet liveness."""
    started = time.perf_counter()
    result = {
        "decoded": False,
        "face_outcome": "unreadable",
        "liveness_outcome": False,
        "face_count": 0,
        "max_score": None,
        "boxes": [],
        "image_width": 0,
        "image_height": 0,
        "live_score": None,
        "paper_score": None,
        "screen_score": None,
        "duration_ms": 0.0,
        "error_message": False,
    }
    image = presence._decode_image(image_bytes)
    if image is None:
        result["duration_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
        return result
    result["decoded"] = True
    image = presence._image_for_detect(image)
    detected = presence.detect_faces_in_image(image)
    result.update({
        "image_width": detected.get("width") or 0,
        "image_height": detected.get("height") or 0,
        "face_count": len(detected.get("faces") or []),
        "boxes": [
            list(face["box_norm"]) + [float(face["score"])]
            for face in detected.get("faces") or []
        ],
    })
    if not detected.get("available"):
        result["face_outcome"] = "error"
        result["error_message"] = "face_detector_unavailable"
        result["duration_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
        return result
    faces = detected.get("faces") or []
    if not faces:
        result["face_outcome"] = "no_face"
        result["duration_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
        return result
    if len(faces) > 1:
        result["face_outcome"] = "multiple_faces"
        result["max_score"] = float(faces[0]["score"])
        result["duration_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
        return result
    face = faces[0]
    result["face_outcome"] = "single_face"
    result["max_score"] = float(face["score"])
    pad = classify_face(image, face)
    result.update({
        "live_score": pad.get("live_score"),
        "paper_score": pad.get("paper_score"),
        "screen_score": pad.get("screen_score"),
        "liveness_outcome": pad.get("outcome") or "error",
    })
    if not pad.get("available"):
        result["liveness_outcome"] = "error"
        result["error_message"] = pad.get("error") or "anti_spoof_unavailable"
    result["duration_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
    return result
