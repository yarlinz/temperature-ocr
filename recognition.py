from dataclasses import dataclass
from functools import lru_cache
import re
from threading import Lock

import cv2
import numpy as np
from rapidocr_onnxruntime import RapidOCR

from preprocessing import screen_issue, screen_variants
from seven_segment import DISPLAY_AREA, alignments, display_readings, read_aligned_testo, read_testo, sample

# Accept a complete temperature token, including a sign the OCR may separate by a space.
CELSIUS = re.compile(r"\s*([+\-−–]?)\s*([0-9]{1,3}(?:[.,][0-9]{1,2})?)\s*[°º]\s*[CcСс]\s*")
DECIMAL = re.compile(r"([+\-−–]?)\s*[0-9]{1,2}[.,][0-9]")
GAMMA = np.uint8(np.round((np.arange(256) / 255) ** 0.75 * 255))
ENGINE_LOCK = Lock()


@dataclass(frozen=True)
class Recognition:
    reading: tuple[float, float] | None = None
    issue: str | None = None
    display: np.ndarray | None = None


@lru_cache(maxsize=1)
def engine():
    return RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1, use_angle_cls=False)


def screen_proposals(image):
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 30, 95)
    edges = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    height, width = gray.shape
    candidates = []
    for contour in contours:
        area = cv2.contourArea(contour)
        if not height * width * 0.006 < area < height * width * 0.42:
            continue
        perimeter = cv2.arcLength(contour, True)
        rect = cv2.minAreaRect(contour)
        short, long = sorted(rect[1])
        if short < 42 or long / short > 2.45:
            continue
        rectangularity = area / (short * long)
        if rectangularity < 0.65:
            continue
        polygon = cv2.approxPolyDP(contour, 0.035 * perimeter, True)
        if len(polygon) != 4 or not cv2.isContourConvex(polygon):
            continue
        candidates.append((rectangularity * area ** 0.12, polygon[:, 0].astype(np.float32)))
    seen = []
    for _, points in sorted(candidates, key=lambda item: item[0], reverse=True):
        x, y, w, h = cv2.boundingRect(points)
        bounds = (x, y, x + w, y + h)
        if any(intersection(bounds, other) > 0.74 for other in seen):
            continue
        seen.append(bounds)
        yield rectify(image, points), bounds
        if len(seen) == 6:
            break


def intersection(first, second):
    x, y = max(first[0], second[0]), max(first[1], second[1])
    overlap = max(0, min(first[2], second[2]) - x) * max(0, min(first[3], second[3]) - y)
    area = lambda box: (box[2] - box[0]) * (box[3] - box[1])
    return overlap / (area(first) + area(second) - overlap)


def rectify(image, points):
    center = points.mean(axis=0)
    angles = np.arctan2(points[:, 1] - center[1], points[:, 0] - center[0])
    points = points[np.argsort(angles)]
    points = np.roll(points, -int(np.argmin(points.sum(axis=1))), axis=0)
    w = max(np.linalg.norm(points[1] - points[0]), np.linalg.norm(points[2] - points[3]))
    h = max(np.linalg.norm(points[3] - points[0]), np.linalg.norm(points[2] - points[1]))
    scale = 420 / max(w, h)
    w, h = max(1, round(w * scale)), max(1, round(h * scale))
    target = np.float32(((0, 0), (w - 1, 0), (w - 1, h - 1), (0, h - 1)))
    return cv2.warpPerspective(image, cv2.getPerspectiveTransform(points, target), (w, h))


def celsius_value(text):
    match = CELSIUS.fullmatch(text)
    if match is None:
        return None
    sign, number = match.groups()
    value = float(number.replace(",", "."))
    if sign in ("-", "−", "–"):
        value = -value
    return value if -100 <= value <= 300 else None


def ocr_lines(image):
    lines, _ = engine()(image)
    return [(np.asarray(box), text.strip(), float(score)) for box, text, score in (lines or [])]


def readings(lines):
    for _, text, score in lines:
        if score >= 0.85 and (value := celsius_value(text)) is not None:
            yield value, score


def read_segmented(image, gray, panels):
    primary = read_aligned_testo(panels)
    if primary is not None:
        return primary
    enhanced = cv2.LUT(gray, GAMMA)
    alternatives = [read_testo(enhanced), read_testo(image[:, :, 1])]
    if not any(alternatives):
        return None
    alternatives.append(read_testo(cv2.rotate(gray, cv2.ROTATE_90_CLOCKWISE)))
    accepted = [item for item in alternatives if item is not None]
    if len(accepted) >= 2 and len({item[0] for item in accepted}) == 1:
        return accepted[0][0], min(item[1] for item in accepted)
    return None


def testo_206_label(lines):
    models = [box.mean(axis=0) for box, text, _ in lines if text == "206"]
    vendors = [box.mean(axis=0) for box, text, _ in lines if text.casefold() == "testo"]
    if len(models) != 1 or len(vendors) != 1:
        return None
    dx, dy = vendors[0] - models[0]
    if dx > 0 and abs(dy) < dx * 0.55:
        return models[0], dx
    return None


def above_testo_206_label(bounds, label):
    left, top, right, bottom = bounds
    (model_x, model_y), label_span = label
    return (0.9 * label_span < right - left < 2.8 * label_span
            and left < model_x < right
            and top < model_y - label_span
            and abs(bottom - model_y) < label_span * 0.42)


def celsius_mark_on_dual_display(gray):
    # These probes are measured on the perspective-corrected 420-pixel display.
    # The lower bar is required because the Testo 206 can also display °F.
    width = gray.shape[1]
    x = np.arange(round(width * 0.86), width - 14)
    y = np.arange(219, 240)
    if not len(x):
        return False
    origins = np.stack(np.meshgrid(x, y), axis=-1).reshape(-1, 1, 2)
    offsets = np.float32(((7, 0), (0, 12), (7, 24), (12, 12), (7, 12),
                          (-8, 14), (7, -5), (7, 29)))
    values = sample(gray, origins + offsets)
    background = np.median(values[:, 3:], axis=1)
    strokes = background - np.max(values[:, :3], axis=1)
    return bool(np.any((strokes >= 13) & (values[:, 4] > values[:, 2] + 8)))


def read_dual_display(screen, raw_lines):
    height, width = screen.shape[:2]
    if height != 420 or not 0.68 <= width / height <= 0.88:
        return None
    gray = cv2.cvtColor(screen, cv2.COLOR_BGR2GRAY)
    if not celsius_mark_on_dual_display(cv2.GaussianBlur(gray, (3, 3), 0.7)):
        return None
    enhanced = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(6, 6)).apply(gray)
    second_lines = ocr_lines(cv2.cvtColor(enhanced, cv2.COLOR_GRAY2BGR))
    values = []
    for lines in (raw_lines, second_lines):
        ph = False
        lower = []
        for box, token, score in lines:
            x, y = box.mean(axis=0) / (width, height)
            if token.upper().startswith("CAL") and y < 0.23:
                return None
            if token.casefold() == "ph" and x > 0.7 and y < 0.23:
                ph = True
            if 0.52 < x < 0.86 and 0.5 < y < 0.78 and score >= 0.6 and DECIMAL.fullmatch(token):
                lower.append((celsius_value(token + "°C"), score))
        if not ph or len(lower) != 1:
            return None
        values.append(lower[0])
    if values[0][0] == values[1][0]:
        return min(values, key=lambda item: item[1])
    return None


def recover_segmented(panels):
    candidates = set()
    supported = set()
    for panel in panels:
        original = display_readings(panel)
        candidates.update(original)
        display = panel[DISPLAY_AREA]
        if screen_issue(display) == "glare":
            continue
        trial = panel.copy()
        votes = {}
        for variant in screen_variants(display):
            trial[DISPLAY_AREA] = variant
            readings_for_variant = display_readings(trial)
            candidates.update(readings_for_variant)
            if len(readings_for_variant) == 1:
                value = next(iter(readings_for_variant))
                votes[value] = votes.get(value, 0) + 1
        supported.update(value for value, count in votes.items() if count >= 2)
    if len(candidates) == 1 and candidates == supported:
        return next(iter(candidates)), 0.9
    return None


def recover_text(screens):
    candidates = set()
    supported = {}
    for screen in screens:
        gray = cv2.cvtColor(screen, cv2.COLOR_BGR2GRAY)
        if screen_issue(gray) == "glare":
            continue
        balanced, _, contrast, _ = screen_variants(gray)
        first = dict(readings(ocr_lines(cv2.cvtColor(balanced, cv2.COLOR_GRAY2BGR))))
        second = dict(readings(ocr_lines(cv2.cvtColor(contrast, cv2.COLOR_GRAY2BGR))))
        candidates.update(first.keys() | second.keys())
        if first.keys() == second.keys() and len(first) == 1:
            value = next(iter(first))
            supported[value] = min(first[value], second[value])
    if len(candidates) == 1 and candidates == supported.keys():
        return next(iter(supported.items()))
    return None


def analyze(photo, region=None, *, retry=True):
    image = cv2.cvtColor(np.asarray(photo), cv2.COLOR_RGB2BGR)
    scale = min(1.0, 1500 / max(image.shape[:2]))
    if scale < 1:
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    panels = list(alignments(gray))
    specialized = read_segmented(image, gray, panels)
    if specialized is not None:
        return Recognition(specialized)
    target = None
    matches = {}
    retry_screens = []
    with ENGINE_LOCK:
        if region is not None:
            height, width = image.shape[:2]
            left, top, right, bottom = region
            target = image[round(top * height):round(bottom * height),
                           round(left * width):round(right * width)]
            if min(target.shape[:2]) >= 48:
                retry_screens.append(target)
                for value, score in readings(ocr_lines(target)):
                    matches[value] = score
            else:
                target = None
        full_lines = ocr_lines(image)
        label = testo_206_label(full_lines)
        for value, score in readings(full_lines):
            matches[value] = score
        for screen, bounds in screen_proposals(image):
            dual_display = label is not None and above_testo_206_label(bounds, label)
            rotations = (screen, cv2.rotate(screen, cv2.ROTATE_90_CLOCKWISE),
                         cv2.rotate(screen, cv2.ROTATE_90_COUNTERCLOCKWISE))
            for rotated in rotations:
                lines = ocr_lines(rotated)
                if dual_display and (reading := read_dual_display(rotated, lines)):
                    value, score = reading
                    matches[value] = max(score, matches.get(value, 0))
                for value, score in readings(lines):
                    matches[value] = max(score, matches.get(value, 0))
                if len(retry_screens) < 3 and any(
                    any(character.isdigit() for character in text) for _, text, _ in lines
                ):
                    retry_screens.append(rotated)
        if len(matches) == 1:
            return Recognition(next(iter(matches.items())))
        if retry and not matches and not panels:
            recovered = recover_text(retry_screens)
            if recovered is not None:
                return Recognition(recovered)
    if retry and not matches and panels:
        recovered = recover_segmented(panels)
        if recovered is not None:
            return Recognition(recovered)

    display = panels[0][DISPLAY_AREA] if panels else target
    issue = "ambiguous" if matches else screen_issue(display)
    return Recognition(issue=issue, display=display)


def recognize(photo, region=None):
    return analyze(photo, region).reading
