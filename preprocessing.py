import cv2
import numpy as np


def screen_variants(gray):
    """Build bounded, non-generative variants of a localized display."""
    scale = max(gray.shape) / 360
    uneven_light = cv2.GaussianBlur(gray, (0, 0), sigmaX=max(5.0, 20 * scale))
    balanced = cv2.addWeighted(gray, 1.2, uneven_light, -1.0, 112)

    # The second illumination correction scales contrast locally instead of
    # subtracting the estimated background.
    normalized = cv2.divide(gray.astype(np.float32), uneven_light.astype(np.float32) + 8, scale=133)
    normalized = np.clip(normalized, 0, 255).astype(np.uint8)

    local_contrast = cv2.createCLAHE(clipLimit=1.6, tileGridSize=(6, 6)).apply(gray)
    softened = cv2.GaussianBlur(balanced, (0, 0), 1.25)
    sharpened = cv2.addWeighted(balanced, 1.3, softened, -0.3, 0)
    return balanced, normalized, local_contrast, sharpened


def screen_issue(frame):
    if frame is None:
        return None
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    height, width = gray.shape
    # Exclude the plastic rim, which can be both sharp and much brighter.
    core = gray[height // 10:height - height // 10, width // 10:width - width // 10]
    if min(core.shape) < 20:
        return None
    bright = np.uint8(core >= 247)
    _, _, stats, _ = cv2.connectedComponentsWithStats(bright, connectivity=8)
    if len(stats) > 1 and np.max(stats[1:, cv2.CC_STAT_AREA]) >= core.size * 0.045:
        return "glare"
    low, high = np.percentile(core, [8, 92])
    if high - low < 26:
        return "contrast"
    resized = cv2.resize(core, (256, 192), interpolation=cv2.INTER_AREA)
    if cv2.Laplacian(resized, cv2.CV_32F).var() < 12:
        return "blur"
    return None
