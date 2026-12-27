# -*- coding: utf-8 -*-

import logging
import re
import time
from datetime import date

from .id_card_qr import _fit_long_side, _load_rgb, _unwrap_image_bytes

_logger = logging.getLogger(__name__)

_LABEL_NAME = re.compile(
    r"(họ\s*và\s*tên|ho\s*va\s*ten|full\s*name|"
    r"họ\s*,\s*chữ\s*đệm|chữ\s*đệm\s*và\s*tên|"
    r"tên\s*khai\s*sinh|họ\s*chữ\s*đệm)",
    re.IGNORECASE,
)
_LABEL_BIRTH = re.compile(
    r"(ngày\s*,?\s*tháng\s*,?\s*năm\s*sinh|ngày\s*sinh|ngay\s*sinh|"
    r"date\s*of\s*birth|năm\s*sinh)",
    re.IGNORECASE,
)
_LABEL_ID = re.compile(
    r"(số\s*định\s*danh|định\s*danh\s*cá\s*nhân|personal\s*identification|"
    r"identification\s*number|số\s*cccd|\bso\s*:\s*)",
    re.IGNORECASE,
)
_NAME_JUNK = frozenset(
    {
        "ho",
        "họ",
        "va",
        "và",
        "ten",
        "tên",
        "chữ",
        "chu",
        "đệm",
        "dem",
        "khai",
        "sinh",
        "full",
        "name",
        "nt",
        "seo",
        "bet",
        "lên",
        "lí",
        "li",
        "mm",
        "là",
        "la",
        "ay",
        "yt",
        "vụ",
        "vu",
        "ad",
        "nt",
    }
)
_OCR_LONG_SIDE = 2400
_OCR_PSMS = (6, 4, 11)
_OCR_CALL_TIMEOUT = 12
_OCR_TOTAL_TIMEOUT = 35
_LABEL_SEX = re.compile(
    r"(?:giới\s*tính|gioi\s*tinh|sex)\s*:?\s*(nam|nữ|nu)\b",
    re.IGNORECASE,
)
_LABEL_ORIGIN = re.compile(
    r"(quê\s*quán|que\s*quan|place\s*of\s*origin)",
    re.IGNORECASE,
)
_LABEL_RESIDENCE = re.compile(
    r"(nơi\s*thường\s*trú|noi\s*thuong\s*tru|place\s*of\s*residence|residenc\w*)",
    re.IGNORECASE,
)
_ADDRESS_HINT = re.compile(
    r"(phường|phuong|quận|quan|thành|thanh|tỉnh|tinh|tp\.|huyện|huyen|xã|xa|đường|duong|,)",
    re.IGNORECASE,
)
_ID_NUMBER = re.compile(r"(?<!\d)(\d{12})(?!\d)")
_DATE = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")
_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)
_ISSUING_AUTHORITY = "Cục Cảnh Sát"


def parse_cccd_text(text):
    """Map printed CCCD front text to hr.employee values.

    The result is empty unless both a 12-digit ID and a birth date are present.
    Issue date is not read from the printed card. Place of origin is included
    when its label is found.
    """
    lines = _text_lines(text)
    blob = "\n".join(lines)
    identification_id = _identification_id(blob)
    birthday = _birthday(lines, blob)
    if not identification_id or not birthday:
        return {}
    values = {
        "identification_id": identification_id,
        "birthday": birthday,
    }
    name = _name(lines)
    if name:
        values["name"] = name
    gender = _gender(lines)
    if gender:
        values["gender"] = gender
    address = _residence(lines)
    if address:
        values["emp_permanent_address"] = address
    origin = _place_of_origin(lines)
    if origin:
        values["emp_place_of_origin"] = origin
    return _apply_card_defaults(values)


def merge_card_reads(qr_values, ocr_text):
    """Prefer QR fields. Place of origin always comes from the printed text.

    When the QR payload is empty, every field comes from OCR.
    """
    if qr_values:
        values = dict(qr_values)
        origin = _place_of_origin(_text_lines(ocr_text))
        if origin:
            values["emp_place_of_origin"] = origin
        return _apply_card_defaults(values)
    return parse_cccd_text(ocr_text)


def _apply_card_defaults(values):
    """Temporary address matches the permanent address. Issue place is fixed."""
    if not values:
        return values
    address = values.get("emp_permanent_address")
    if address:
        values["emp_temporary_address"] = address
    values["identification_by"] = _ISSUING_AUTHORITY
    return values


def decode_id_card_front(raw):
    """Read one CCCD photo and return employee field values, or {}."""
    values, _status = inspect_id_card(raw)
    return values


def decode_id_card(front=None, back=None, prefer="front"):
    values, _status = inspect_id_card(front, back, prefer=prefer)
    return values


def inspect_id_card_front(raw):
    """Read a single CCCD photo (kept for callers that only have one image)."""
    return inspect_id_card(raw)


def inspect_id_card(front=None, back=None, prefer="front"):
    """Read QR from either side, then OCR.

    QR is tried on the preferred side first, then the other side. A decoded
    QR fills the card fields. OCR on the front adds place of origin, or when
    no QR is found OCR runs on each uploaded side before manual entry.
    """
    if not front and not back:
        return {}, "empty"
    from .id_card_qr import decode_id_card_front as decode_qr

    sides = (("front", front), ("back", back))
    if prefer == "back":
        sides = (("back", back), ("front", front))
    qr_values = {}
    qr_side = None
    for side, raw in sides:
        if not raw:
            continue
        values = decode_qr(raw) or {}
        if values:
            qr_values = values
            qr_side = side
            break
    if qr_values:
        text, status = _read_text_for_origin(front, back)
        _logger.info(
            "CCCD QR decoded from %s; OCR is used for place of origin only.",
            qr_side,
        )
        return merge_card_reads(qr_values, text if status == "ok" else ""), "qr"
    text, status = _read_text_combined(front, back)
    if status != "ok":
        _logger.warning("CCCD QR failed; OCR was not readable: %s", status)
        return {}, status.split()[0]
    values = parse_cccd_text(text)
    if not values:
        _logger.warning(
            "CCCD QR failed; OCR read text but not a 12-digit ID and birth date.",
        )
        return {}, "not_found"
    _logger.info("CCCD filled from OCR after QR could not be decoded.")
    return values, "ocr"


def _read_text_for_origin(front, back):
    """Printed place of origin is on the card front; prefer that side for OCR."""
    if front:
        return _read_text(front)
    if back:
        return _read_text(back)
    return "", "empty"


def _read_text_combined(front, back):
    """Run OCR on each uploaded side and merge text (QR-fallback path)."""
    if not front and not back:
        return "", "empty"
    chunks = []
    last_status = "not_found"
    for raw in (front, back):
        if not raw:
            continue
        text, status = _read_text(raw)
        last_status = status
        if status == "ok" and (text or "").strip():
            chunks.append(text.strip())
    if chunks:
        return "\n\n".join(chunks), "ok"
    return "", last_status.split()[0] if last_status else "not_found"


def _read_text(raw):
    data = _unwrap_image_bytes(raw)
    if not data:
        return "", "unreadable"
    image = _load_rgb(data)
    if image is None:
        return "", "unreadable"
    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        _logger.warning("pytesseract is not installed; CCCD text cannot be read.")
        return "", "unreadable"
    best_text = ""
    best_score = -1
    height, width = image.shape[:2]
    deadline = time.monotonic() + _OCR_TOTAL_TIMEOUT
    try:
        for view in _ocr_views(image):
            for psm in _OCR_PSMS:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    text = pytesseract.image_to_string(
                        Image.fromarray(view),
                        lang="vie+eng",
                        config="--psm %s" % psm,
                        timeout=min(_OCR_CALL_TIMEOUT, max(remaining, 1)),
                    )
                except RuntimeError:
                    # One Tesseract pass timed out; keep the remaining time
                    # budget for the next view instead of hanging the worker.
                    continue
                except Exception:
                    _logger.warning(
                        "Tesseract could not read the CCCD front.", exc_info=True
                    )
                    break
                text = (text or "").strip()
                if not text:
                    continue
                score = _ocr_text_score(text)
                if score > best_score:
                    best_score = score
                    best_text = text
                if parse_cccd_text(text):
                    return text, "ok"
            if time.monotonic() >= deadline:
                break
    except Exception:
        _logger.warning("Tesseract could not read the CCCD front.", exc_info=True)
        return "", "unreadable"
    if not best_text:
        return "", "not_found %sx%s" % (width, height)
    return best_text, "ok"


def _ocr_views(image):
    """RGB frames for Tesseract: color and high-contrast binarized."""
    import cv2

    yield _fit_long_side(image, _OCR_LONG_SIDE)
    scaled = _fit_long_side(image, _OCR_LONG_SIDE)
    gray = cv2.cvtColor(scaled, cv2.COLOR_RGB2GRAY)
    gray = cv2.GaussianBlur(gray, (3, 3), 0)
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    yield cv2.cvtColor(binary, cv2.COLOR_GRAY2RGB)


def _ocr_text_score(text):
    values = parse_cccd_text(text)
    if values:
        return 1000 + len(values)
    blob = text or ""
    score = 0
    if _identification_id(blob):
        score += 100
    if _find_date(re.sub(r"(?<=\d)\s+(?=\d)", "", blob)):
        score += 80
    return score + min(len(blob) // 200, 20)


def _text_lines(text):
    lines = [_clean_line(line) for line in (text or "").splitlines()]
    return [line for line in lines if line]


def _clean_line(line):
    return re.sub(r"\s+", " ", (line or "").strip())


def _identification_id(blob):
    text = blob or ""
    match = _ID_NUMBER.search(text)
    if match:
        return match.group(1)
    return _identification_id_near_label(_text_lines(text)) or _identification_id_relaxed(text)


def _identification_id_relaxed(blob):
    """Find 12-digit ID when OCR breaks digits with spaces or confuses O/0."""
    if not blob:
        return ""
    compact = re.sub(r"(?<=\d)[\s.\-·]+(?=\d)", "", blob)
    compact = re.sub(r"(?<=\d)[Oo](?=\d)", "0", compact)
    compact = re.sub(r"(?<=\d)[Il](?=\d)", "1", compact)
    match = _ID_NUMBER.search(compact)
    return match.group(1) if match else ""


def _identification_id_near_label(lines):
    for index, line in enumerate(lines):
        if not _LABEL_ID.search(line):
            continue
        for candidate in (line,) + tuple(lines[index + 1 : index + 4]):
            found = _identification_id_relaxed(candidate)
            if found:
                return found
    return ""


def _birthday(lines, blob):
    for line in lines:
        if _LABEL_BIRTH.search(line):
            found = _find_date(line)
            if found:
                return found
    return _find_date(blob)


def _find_date(text):
    compact = re.sub(r"(?<=\d)\s+(?=\d)", "", text or "")
    match = _DATE.search(compact)
    if not match:
        return None
    day, month, year = (int(part) for part in match.groups())
    if year < 1900 or year > date.today().year:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _name(lines):
    for index, line in enumerate(lines):
        if not _LABEL_NAME.search(line):
            continue
        tail = _LABEL_NAME.sub(" ", line)
        tail = re.sub(r"(?i)\bfull\s*name\b", " ", tail)
        best = ""
        best_score = -1
        for candidate in (tail,) + tuple(lines[index + 1 : index + 4]):
            cleaned = _valid_person_name(_clean_name(candidate))
            if not cleaned:
                continue
            score = _name_line_score(cleaned)
            if score > best_score:
                best_score = score
                best = cleaned
        if best:
            return best
    return ""


def _name_line_score(name):
    words = name.split()
    if len(words) < 2:
        return 0
    upper_hits = sum(
        1 for word in words if word.upper() == word and _LETTER.search(word)
    )
    return upper_hits * 10 + len(words)


def _valid_person_name(text):
    words = (text or "").split()
    if len(words) < 2:
        return ""
    if all(word.casefold() in _NAME_JUNK for word in words):
        return ""
    if any(word.casefold() in _NAME_JUNK for word in words) and len(words) < 3:
        return ""
    kept = []
    for word in words:
        if word.casefold() in _NAME_JUNK:
            continue
        letters = "".join(_LETTER.findall(word))
        if len(letters) < 2:
            continue
        kept.append(word)
    if len(kept) < 2:
        return ""
    return " ".join(kept)


def _clean_name(line):
    words = []
    for word in re.sub(r"[^\w\s]", " ", line or "", flags=re.UNICODE).split():
        letters = "".join(_LETTER.findall(word))
        if len(letters) >= 2:
            words.append(letters)
    return " ".join(words)


def _gender(lines):
    for line in lines:
        match = _LABEL_SEX.search(line)
        if not match:
            continue
        value = match.group(1).casefold()
        if value in {"nữ", "nu"}:
            return "female"
        if value == "nam":
            return "male"
    return ""


def _place_of_origin(lines):
    for index, line in enumerate(lines):
        if not _LABEL_ORIGIN.search(line):
            continue
        tail = _LABEL_ORIGIN.sub(" ", line)
        tail = re.sub(r"(?i)\bplace\s*of\s*origin\b", " ", tail)
        tail = re.sub(r"^[\s:/\-]+", "", tail)
        parts = []
        if _address_piece(tail):
            parts.append(tail)
        for follower in lines[index + 1:]:
            if _stops_origin(follower):
                break
            if _address_piece(follower):
                parts.append(follower)
                continue
            if parts:
                break
        text = " ".join(part.strip(" .-") for part in parts if part.strip(" .-"))
        return re.sub(r"\s+", " ", text).strip(" .,")
    return ""


def _stops_origin(line):
    return bool(
        _LABEL_NAME.search(line)
        or _LABEL_BIRTH.search(line)
        or _LABEL_SEX.search(line)
        or _LABEL_RESIDENCE.search(line)
        or re.search(r"(quốc\s*tịch|quoc\s*tich|nationality)", line, re.IGNORECASE)
    )


def _residence(lines):
    start = None
    for index, line in enumerate(lines):
        if _LABEL_RESIDENCE.search(line):
            start = index
            break
    if start is None:
        return ""
    tail = _LABEL_RESIDENCE.split(lines[start], maxsplit=1)[-1]
    tail = re.sub(r"^[\s:.\-]+", "", tail)
    parts = []
    if _address_piece(tail):
        parts.append(tail)
    for line in lines[start + 1:]:
        if _LABEL_NAME.search(line) or _LABEL_BIRTH.search(line) or _LABEL_SEX.search(line):
            break
        if _address_piece(line):
            parts.append(line)
            continue
        if parts:
            break
    text = " ".join(part.strip(" .-") for part in parts if part.strip(" .-"))
    return re.sub(r"\s+", " ", text).strip(" .,")


def _address_piece(line):
    text = (line or "").strip(" .-")
    if len(text) < 3:
        return False
    return bool(_ADDRESS_HINT.search(text) or re.search(r"\d", text))
