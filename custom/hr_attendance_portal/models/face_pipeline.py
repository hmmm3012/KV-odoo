# -*- coding: utf-8 -*-

import logging
import math
import os
import threading

from . import face_detection as presence

_logger = logging.getLogger(__name__)

SFACE_MODEL = "face_recognition_sface_2021dec.onnx"
ALIGN_SIZE = 112
MIN_FACE_PX = 80
MIN_FACE_RATIO = 0.20
MAX_FACE_WIDTH_RATIO = 0.55
MAX_FACE_HEIGHT_RATIO = 0.70
MIN_FACE_EDGE_MARGIN = 0.03
MAX_ROLL_DEG = 15.0
MAX_YAW_RATIO = 0.35
COSINE_ACCEPT = 0.45
COSINE_REVIEW = 0.30
COSINE_ACCEPT_DEFAULT = COSINE_ACCEPT
COSINE_REVIEW_DEFAULT = COSINE_REVIEW

MASK_MODEL = "face_mask_mobilenetv2.onnx"
MASK_INPUT_SIZE = 224
MASK_CLASS_MASK = 0
MASK_BOX_MARGIN = 0.22
MIN_FACE_LUMA_DEFAULT = 45.0
MASK_THRESHOLD_DEFAULT = 0.80

QUALITY_RECAPTURE = frozenset({
    "no_face",
    "multiple_faces",
    "face_too_small",
    "face_tilted",
    "face_turned",
    "face_low_match",
    "face_too_dark",
    "face_masked",
    "face_too_close",
})

_sface_lock = threading.Lock()
_sface = None
_sface_failed = False
_mask_net_lock = threading.Lock()
_mask_net = None
_mask_failed = False


def sface_model_path():
    return os.path.normpath(os.path.join(
        os.path.dirname(__file__), "..", "data", SFACE_MODEL,
    ))


def mask_model_path():
    return os.path.normpath(os.path.join(
        os.path.dirname(__file__), "..", "data", MASK_MODEL,
    ))


def _base_result(**overrides):
    result = {
        "unavailable": False,
        "face_count": 0,
        "quality_reason": "no_face",
        "embedding": None,
        "luma": None,
        "mask_score": None,
        "mask_checked": False,
    }
    result.update(overrides)
    return result


def detect_face_count(image_bytes):
    """Backward-compatible presence check used by older call sites."""
    return presence.detect_face_count(image_bytes)


def process_face(
    image_bytes,
    min_luma=None,
    mask_threshold=None,
    max_face_width_ratio=None,
    max_face_height_ratio=None,
    min_face_edge_margin=None,
    **_gate_options,
):
    """Detect, score quality, check light/mask, align, and embed.

    min_luma and mask_threshold come from the company settings. Passing None
    disables that check. A missing mask model fails open: the punch is still
    processed, but mask_checked is False.

    ``_gate_options`` absorbs the remaining keys of the shared
    ``_attendance_face_gate_config()`` dict (the cosine accept/review
    thresholds), so callers can keep splatting it here; cosine similarity is
    consumed by ``compare_embeddings``, not by this function.

    Returns a dict with the legacy keys plus luma, mask_score and mask_checked.
    """
    try:
        import cv2  # noqa: F401
        import numpy as np  # noqa: F401
    except ImportError:
        return _base_result(
            unavailable=True,
            quality_reason="face_check_unavailable",
        )

    image = presence._decode_image(image_bytes)
    if image is None:
        return _base_result()
    image = presence._image_for_detect(image)

    faces = _detect_yunet_faces(image)
    if faces is None:
        return _base_result(
            unavailable=True,
            quality_reason="face_check_unavailable",
        )
    if not faces:
        return _base_result()

    scored = [face for face in faces if float(face[-1]) >= presence.SCORE_THRESHOLD]
    if not scored:
        return _base_result()
    if len(scored) > 1:
        return _base_result(
            face_count=len(scored),
            quality_reason="multiple_faces",
        )

    face = scored[0]
    quality = evaluate_quality(
        image,
        face,
        max_face_width_ratio=max_face_width_ratio,
        max_face_height_ratio=max_face_height_ratio,
        min_face_edge_margin=min_face_edge_margin,
    )
    if quality:
        return _base_result(face_count=1, quality_reason=quality)

    luma = None
    if min_luma is not None and float(min_luma) > 0:
        luma, too_dark = evaluate_lighting(image, face, min_luma)
        if too_dark:
            return _base_result(
                face_count=1,
                quality_reason="face_too_dark",
                luma=luma,
            )

    mask_score = None
    mask_checked = False
    if mask_threshold is not None:
        mask_score = classify_mask(image, face)
        mask_checked = mask_score is not None
        if mask_score is not None and mask_score >= float(mask_threshold):
            return _base_result(
                face_count=1,
                quality_reason="face_masked",
                luma=luma,
                mask_score=mask_score,
                mask_checked=True,
            )

    embedding = embed_aligned(image, face)
    if embedding is None:
        return _base_result(
            unavailable=True,
            face_count=1,
            quality_reason="face_check_unavailable",
            luma=luma,
            mask_score=mask_score,
            mask_checked=mask_checked,
        )
    return _base_result(
        face_count=1,
        quality_reason=False,
        embedding=embedding,
        luma=luma,
        mask_score=mask_score,
        mask_checked=mask_checked,
    )


def evaluate_framing(
    image,
    face,
    max_face_width_ratio=MAX_FACE_WIDTH_RATIO,
    max_face_height_ratio=MAX_FACE_HEIGHT_RATIO,
    min_face_edge_margin=MIN_FACE_EDGE_MARGIN,
):
    """Return 'face_too_close' when the face fills or touches the frame edges."""
    height, width = image.shape[:2]
    if width <= 0 or height <= 0:
        return False
    x = float(face[0])
    y = float(face[1])
    box_w = float(face[2])
    box_h = float(face[3])
    if max_face_width_ratio is not None and width and (box_w / width) > float(max_face_width_ratio):
        return "face_too_close"
    if max_face_height_ratio is not None and height and (box_h / height) > float(max_face_height_ratio):
        return "face_too_close"
    if min_face_edge_margin is not None:
        small_side = min(width, height)
        margin = min(
            x,
            y,
            width - (x + box_w),
            height - (y + box_h),
        ) / float(small_side)
        if margin < float(min_face_edge_margin):
            return "face_too_close"
    return False


def evaluate_quality(
    image,
    face,
    max_face_width_ratio=None,
    max_face_height_ratio=None,
    min_face_edge_margin=None,
):
    """Return a recapture reason or False if the face is usable."""
    import numpy as np

    height, width = image.shape[:2]
    box_w = float(face[2])
    box_h = float(face[3])
    min_side = min(height, width)
    if box_w < MIN_FACE_PX or box_w < (min_side * MIN_FACE_RATIO) or box_h < MIN_FACE_PX:
        return "face_too_small"

    if (
        max_face_width_ratio is not None
        or max_face_height_ratio is not None
        or min_face_edge_margin is not None
    ):
        framing = evaluate_framing(
            image,
            face,
            max_face_width_ratio=(
                MAX_FACE_WIDTH_RATIO
                if max_face_width_ratio is None
                else max_face_width_ratio
            ),
            max_face_height_ratio=(
                MAX_FACE_HEIGHT_RATIO
                if max_face_height_ratio is None
                else max_face_height_ratio
            ),
            min_face_edge_margin=(
                MIN_FACE_EDGE_MARGIN
                if min_face_edge_margin is None
                else min_face_edge_margin
            ),
        )
        if framing:
            return framing

    right_eye = np.array([float(face[4]), float(face[5])])
    left_eye = np.array([float(face[6]), float(face[7])])
    nose = np.array([float(face[8]), float(face[9])])
    eye_vec = left_eye - right_eye
    eye_dist = float(np.linalg.norm(eye_vec))
    if eye_dist < 1:
        return "face_too_small"

    roll_deg = abs(math.degrees(math.atan2(eye_vec[1], eye_vec[0])))
    if roll_deg > 90:
        roll_deg = abs(roll_deg - 180)
    if roll_deg > MAX_ROLL_DEG:
        return "face_tilted"

    mid = (left_eye + right_eye) / 2.0
    yaw_ratio = abs(float(nose[0] - mid[0])) / eye_dist
    if yaw_ratio > MAX_YAW_RATIO:
        return "face_turned"
    return False


def crop_face_box(image, face, margin=0.0):
    """Crop the detected face with an optional margin, clamped to the image."""
    height, width = image.shape[:2]
    x, y, box_w, box_h = (float(value) for value in face[:4])
    pad = int(round(max(box_w, box_h) * margin))
    left = max(0, int(round(x)) - pad)
    top = max(0, int(round(y)) - pad)
    right = min(width, int(round(x + box_w)) + pad)
    bottom = min(height, int(round(y + box_h)) + pad)
    if right <= left or bottom <= top:
        return None
    return image[top:bottom, left:right]


def evaluate_lighting(image, face, min_luma):
    """Return (median_luma, too_dark).

    Luminance is measured on the face box itself, before alignment, so black
    padding added by alignCrop cannot make a usable photo look dark. The
    elliptical mask keeps hair and background out of the median.
    """
    import cv2
    import numpy as np

    crop = crop_face_box(image, face, 0.0)
    if crop is None or crop.size == 0:
        return None, False
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    height, width = gray.shape[:2]
    region = np.zeros((height, width), dtype=np.uint8)
    cv2.ellipse(
        region,
        (width // 2, height // 2),
        (max(1, int(width * 0.38)), max(1, int(height * 0.48))),
        0,
        0,
        360,
        255,
        -1,
    )
    values = gray[region == 255]
    if values.size == 0:
        return None, False
    median = round(float(np.median(values)), 1)
    return median, median < float(min_luma)


def classify_mask(image, face):
    """Return the mask probability, or None when the classifier is unavailable.

    The model expects NHWC [N, 224, 224, 3] RGB with MobileNetV2
    preprocessing. Do not use cv2.dnn.blobFromImage: it returns NCHW and this
    ONNX model rejects that layout.
    """
    net = _get_mask_net()
    if net is None:
        return None
    try:
        import cv2
        import numpy as np

        crop = crop_face_box(image, face, MASK_BOX_MARGIN)
        if crop is None or crop.size == 0:
            return None
        rgb = cv2.cvtColor(
            cv2.resize(crop, (MASK_INPUT_SIZE, MASK_INPUT_SIZE)),
            cv2.COLOR_BGR2RGB,
        ).astype(np.float32)
        blob = (rgb / 127.5 - 1.0)[None]
        with _mask_net_lock:
            net.setInput(blob)
            output = net.forward()
        probabilities = np.asarray(output, dtype=np.float32).reshape(-1)
        if probabilities.size != 2:
            _logger.warning(
                "Mask classifier returned %s values; expected 2.",
                probabilities.size,
            )
            return None
        total = float(probabilities.sum())
        if total > 0:
            probabilities = probabilities / total
        return float(probabilities[MASK_CLASS_MASK])
    except Exception:
        _logger.exception("Mask classification failed.")
        return None


def _get_mask_net():
    global _mask_net, _mask_failed
    if _mask_failed:
        return None
    if _mask_net is not None:
        return _mask_net
    with _mask_net_lock:
        if _mask_failed:
            return None
        if _mask_net is not None:
            return _mask_net
        try:
            import cv2

            presence.configure_cv_threads()
            path = mask_model_path()
            if not os.path.isfile(path):
                _logger.warning(
                    "Mask classifier model is missing at %s; the mask check is skipped.",
                    path,
                )
                _mask_failed = True
                return None
            _mask_net = cv2.dnn.readNetFromONNX(path)
            return _mask_net
        except Exception:
            _logger.exception("Could not load the mask classifier.")
            _mask_failed = True
            return None


def embed_aligned(image, face):
    recognizer = _get_sface()
    if recognizer is None:
        return None
    try:
        import numpy as np

        with _sface_lock:
            aligned = recognizer.alignCrop(image, face)
            feature = recognizer.feature(aligned)
        vector = np.asarray(feature, dtype=np.float32).reshape(-1)
        norm = float(np.linalg.norm(vector))
        if norm <= 0:
            return None
        return (vector / norm).tolist()
    except Exception:
        _logger.exception("SFace embedding failed.")
        return None


def cosine_similarity(left, right):
    if not left or not right or len(left) != len(right):
        return None
    import numpy as np

    a = np.asarray(left, dtype=np.float32)
    b = np.asarray(right, dtype=np.float32)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom <= 0:
        return None
    return float(np.dot(a, b) / denom)


def compare_embeddings(probe, enrolled, accept=None, review=None):
    """Return (cosine, reason, force_reject).

    Cosine >= accept accept (no HR review). Defaults: accept 0.45.
    review-accept face_mismatch needs HR verification (punch is still recorded).
    < review face_low_match recapture (no punch). Default review 0.30;
    companies may raise it (e.g. 0.40) via portal settings.
    """
    accept = COSINE_ACCEPT if accept is None else float(accept)
    review = COSINE_REVIEW if review is None else float(review)
    score = cosine_similarity(probe, enrolled)
    if score is None:
        return None, "face_check_unavailable", False
    if score >= accept:
        return score, False, False
    if score >= review:
        return score, "face_mismatch", False
    return score, "face_low_match", True


def packing_embedding(values):
    import numpy as np
    return np.asarray(values, dtype=np.float32).tobytes()


def unpack_embedding(blob):
    if not blob:
        return None
    import numpy as np
    if isinstance(blob, memoryview):
        blob = blob.tobytes()
    elif isinstance(blob, str):
        import base64
        try:
            blob = base64.b64decode(blob)
        except (TypeError, ValueError):
            return None
    vector = np.frombuffer(blob, dtype=np.float32)
    if vector.size == 0:
        return None
    return vector.tolist()


def _detect_yunet_faces(image):
    detector = presence._get_yunet_detector()
    if detector is None:
        return None
    try:
        import numpy as np

        height, width = image.shape[:2]
        with presence._lock:
            detector.setInputSize((width, height))
            _retval, faces = detector.detect(image)
    except Exception:
        _logger.exception("YuNet landmark detection failed.")
        return None
    if faces is None or len(faces) == 0:
        return []
    return [row for row in np.atleast_2d(faces)]


def _get_sface():
    global _sface, _sface_failed
    if _sface_failed:
        return None
    if _sface is not None:
        return _sface
    with _sface_lock:
        if _sface_failed:
            return None
        if _sface is not None:
            return _sface
        try:
            import cv2

            presence.configure_cv_threads()
            path = sface_model_path()
            if not os.path.isfile(path):
                _logger.warning("SFace model is missing at %s.", path)
                _sface_failed = True
                return None
            if not hasattr(cv2, "FaceRecognizerSF"):
                _logger.warning("This OpenCV build has no FaceRecognizerSF.")
                _sface_failed = True
                return None
            _sface = cv2.FaceRecognizerSF.create(path, "")
            return _sface
        except Exception:
            _logger.exception("Could not load SFace recognizer.")
            _sface_failed = True
            return None
