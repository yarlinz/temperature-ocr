from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

# Positions are in the neutral reference plane of the Testo 830-T1.
ORIGIN = np.array((580, 1460))
DISPLAY_AREA = np.s_[160:505, 145:505]
CELSIUS = np.float32(((1030, 1755), (1024, 1778), (1033, 1802), (1044, 1778)))
DOT = np.float32(((996, 1895), (996, 1880), (1010, 1897), (996, 1910)))
WHOLE = np.float32(((955, 1756), (979, 1786), (977, 1861), (944, 1897),
                    (926, 1860), (933, 1787), (952, 1826), (954, 1787), (950, 1860)))
FRACTION = np.float32(((1037, 1821), (1052, 1838), (1048, 1879), (1029, 1897),
                       (1016, 1881), (1019, 1838), (1033, 1858), (1036, 1838), (1033, 1880)))
DIGITS = {
    "abcdef": "0", "bc": "1", "abdeg": "2", "abcdg": "3", "bcfg": "4",
    "acdfg": "5", "acdefg": "6", "abc": "7", "abcf": "7", "abcdefg": "8",
    "abcdfg": "9", "g": "-", "": "",
}


@lru_cache(maxsize=1)
def references():
    sift = cv2.SIFT_create(nfeatures=3500, contrastThreshold=0.013)
    directory = Path(__file__).parent / "data" / "ocr"
    result = []
    for file in sorted(directory.glob("testo-830-t1*.png")):
        image = cv2.imdecode(np.frombuffer(file.read_bytes(), np.uint8), cv2.IMREAD_GRAYSCALE)
        mask = np.full_like(image, 255)
        cv2.rectangle(mask, (120, 155), (507, 525), 0, -1)
        points, descriptors = sift.detectAndCompute(image, mask)
        result.append((points, descriptors))
    return result


def estimate_alignment(shape, ref_points, points, nearest):
    good = [best for best, next_best in nearest if best.distance < 0.79 * next_best.distance]
    if len(good) < 18:
        return None
    source_xy = np.float32([ref_points[match.queryIdx].pt for match in good])
    image_xy = np.float32([points[match.trainIdx].pt for match in good])
    transform, inliers = cv2.findHomography(source_xy, image_xy, cv2.RANSAC, 4)
    if transform is None or int(inliers.sum()) < 18:
        return None
    source_support = source_xy[inliers.ravel() > 0]
    if np.ptp(source_support[:, 0]) < 120 or np.ptp(source_support[:, 1]) < 155:
        return None
    corners = cv2.perspectiveTransform(
        np.float32([[[185, 204], [458, 201], [479, 476], [141, 487]]]), transform
    )[0]
    if not np.isfinite(corners).all() or not cv2.isContourConvex(corners):
        return None
    height, width = shape
    if np.any(corners < 0) or np.any(corners > (width, height)) or cv2.contourArea(corners) < 4000:
        return None
    return int(inliers.sum()), transform


def alignments(image):
    sift = cv2.SIFT_create(nfeatures=3500, contrastThreshold=0.013)
    points, target = sift.detectAndCompute(image, None)
    if target is None or len(target) < 2:
        return
    matcher = cv2.BFMatcher()
    options = []
    for ref_points, descriptors in references():
        nearest = matcher.knnMatch(descriptors, target, k=2)
        result = estimate_alignment(image.shape, ref_points, points, nearest)
        if result is not None:
            options.append(result)
    for _, transform in sorted(options, key=lambda option: option[0], reverse=True):
        yield cv2.warpPerspective(image, transform, (670, 590),
                                  flags=cv2.WARP_INVERSE_MAP | cv2.INTER_CUBIC)


def sample(image, coordinates):
    x = np.ascontiguousarray(coordinates[..., 0], dtype=np.float32)
    y = np.ascontiguousarray(coordinates[..., 1], dtype=np.float32)
    return cv2.remap(image, x, y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE).astype(float)


def unit_markers(blurred, samples):
    center = samples[0] - ORIGIN
    horizontal = np.arange(-54, 55, 2)
    vertical = np.arange(-62, 63, 2)
    offset = np.stack(np.meshgrid(horizontal, vertical), axis=-1).reshape(-1, 1, 2)
    scales = np.array((0.82, 0.91, 1.0, 1.09, 1.18), dtype=np.float32)
    offsets = center + offset
    positions = np.concatenate([offsets + (samples - samples[0]) * scale for scale in scales])
    values = sample(blurred, positions)
    score = values[:, 3] - np.max(values[:, :3], axis=1)
    score -= np.tile(np.linalg.norm(offset[:, 0], axis=1), len(scales)) * 0.12
    best_scale = score.reshape(len(scales), -1).max(axis=0)
    ranked = np.argsort(best_scale)[::-1]
    candidates = []
    for index in ranked:
        if best_scale[index] <= 14:
            break
        point = offsets[index, 0] + ORIGIN
        if all(np.linalg.norm(point - existing) >= 4 for existing, _ in candidates):
            candidates.append((point, best_scale[index]))
        if len(candidates) == 90:
            break
    return candidates


def decimal_markers(image, blurred):
    offset = np.int32(DOT[0] - ORIGIN) - (64, 70)
    x, y = offset
    roi = image[y:y + 140, x:x + 128]
    found = []
    for level in (5, 10, 17):
        binary = cv2.adaptiveThreshold(roi, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                       cv2.THRESH_BINARY_INV, 39, level)
        _, _, boxes, centers = cv2.connectedComponentsWithStats(binary)
        for box, center in zip(boxes[1:], centers[1:]):
            _, _, width, height, area = box
            if not 6 <= width <= 26 or not 6 <= height <= 27:
                continue
            if not 0.56 <= width / height <= 1.65 or area / (width * height) < 0.56:
                continue
            point = center + offset
            values = sample(blurred, np.float32([point + DOT - DOT[0]]))[0]
            depth = np.median(values[1:]) - values[0]
            if depth >= 13 and all(np.linalg.norm(point + ORIGIN - other) > 4 for other, _ in found):
                found.append((point + ORIGIN, depth - np.linalg.norm(point + ORIGIN - DOT[0]) * 0.24))
    return found


def decode_glyph(image, points, contrast):
    values = sample(image, np.float32([points]))[0]
    background = float(np.mean(values[7:]))
    depths = background - values[:7]
    signal = max(11.0, contrast * 0.33)
    if depths.max() < signal:
        # A uniformly dark or bright patch has no usable segment evidence.
        return "", 0.9 if np.ptp(values) < 22 else 0
    active = "".join(name for name, depth in zip("abcdefg", depths) if depth >= signal)
    if active not in DIGITS:
        return None, 0
    if np.any((depths > signal * 0.78) & (depths < signal * 1.16)):
        return None, 0
    return DIGITS[active], min(1.0, float(depths.max()) / max(contrast, 22.0))


def has_minus_stroke(image, center, contrast):
    # The sign occupies one horizontal stroke. Allow for a small residual
    # perspective error in the far-left cell, away from the Celsius marker.
    x, y = np.meshgrid(np.arange(-8, 9, 2), np.arange(-16, 17, 2))
    origins = np.stack((x, y), axis=-1).reshape(-1, 1, 2) + center
    offsets = np.float32(((-10, 0), (0, 0), (10, 0), (-10, -13), (0, -13), (10, -13),
                          (-10, 13), (0, 13), (10, 13)))
    values = sample(image, origins + offsets)
    background = np.minimum(np.median(values[:, 3:6], axis=1), np.median(values[:, 6:], axis=1))
    strength = background - np.max(values[:, :3], axis=1)
    return bool(np.any(strength >= max(12, contrast * 0.35)))


def leading_glyph(image, points, contrast):
    symbol, confidence = decode_glyph(image, points, contrast)
    if symbol and confidence >= 0.65:
        return symbol
    if has_minus_stroke(image, points[6], contrast):
        return "-"
    # A leading 1 has only two narrow strokes. Check the right edge of the
    # digit cell even if the primary samples land just outside those strokes.
    right = points[[1, 2]]
    shifts = np.arange(-13, 14, 2, dtype=np.float32)
    centers = right[None, :, :] + np.stack((shifts, np.zeros_like(shifts)), axis=1)[:, None, :]
    inside = sample(image, centers)
    sides = sample(image, centers + (-13, 0))
    outside = sample(image, centers + (13, 0))
    depths = np.minimum(sides, outside) - inside
    threshold = max(17, contrast * 0.34)
    if np.any(np.min(depths, axis=1) > threshold):
        return "1"
    if np.any(np.max(depths, axis=1) > threshold * 1.65):
        return None
    return symbol if confidence >= 0.65 else None


def display_readings(aligned):
    blurred = cv2.GaussianBlur(aligned, (7, 7), 1.8)
    units = unit_markers(blurred, CELSIUS)
    dots = decimal_markers(aligned, blurred)
    if not units or not dots:
        return set()

    expected = CELSIUS[0] - DOT[0]
    layout = []
    for unit, c_score in units:
        for dot, dot_score in dots:
            actual = unit - dot
            factor = actual[1] / expected[1]
            if not 0.65 <= factor <= 1.28 or abs(actual[0] - expected[0] * factor) > 15:
                continue
            penalty = abs(actual[0] - expected[0] * factor) * 1.8 + abs(1 - factor) * 36
            layout.append((c_score + dot_score - penalty, dot, factor, actual, c_score))
    if not layout:
        return set()
    layout.sort(key=lambda item: item[0], reverse=True)
    best_score = layout[0][0]
    results = set()
    for score, dot, factor, actual, contrast in layout[:18]:
        if score < best_score - 7:
            break
        shear = (actual[0] - expected[0] * factor) / expected[1]

        def transform(points):
            shifted = (points - DOT[0]) * factor
            shifted[:, 0] += (points[:, 1] - DOT[0, 1]) * shear
            return shifted + dot - ORIGIN

        symbols = [
            leading_glyph(blurred, transform(WHOLE + (offset, -offset / 19)), contrast)
            for offset in (-180, -90)
        ]
        symbol, confidence = decode_glyph(blurred, transform(WHOLE), contrast)
        symbols.append(symbol if confidence >= 0.65 else None)
        decimal, confidence = decode_glyph(blurred, transform(FRACTION), contrast)
        if None in symbols or decimal is None or not decimal.isdigit() or confidence < 0.65:
            continue
        whole = "".join(symbols)
        stripped = whole.removeprefix("-")
        if not stripped.isdigit() or not symbols[-1].isdigit():
            continue
        if "" in symbols[len(symbols) - len(whole):] or len(stripped) > 2:
            continue
        value = float(f"{whole}.{decimal}")
        if -100 <= value <= 300:
            results.add(value)
    return results


def read_display(aligned):
    results = display_readings(aligned)
    return next(iter(results)) if len(results) == 1 else None


def read_aligned_testo(panels):
    results = {value for panel in panels if (value := read_display(panel)) is not None}
    if len(results) == 1:
        return results.pop(), 0.9
    return None


def read_testo(image):
    return read_aligned_testo(alignments(image))
