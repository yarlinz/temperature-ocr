import argparse
import csv
from collections import Counter
from pathlib import Path
from statistics import median
from time import perf_counter

import cv2
import numpy as np
from PIL import Image
from werkzeug.datastructures import FileStorage

from measurements import load_photo
from recognition import analyze

STRESS_PHOTOS = {1, 7, 8, 11, 14, 16, 17, 20}


def assess(photo, expected, retry):
    start = perf_counter()
    reading = analyze(photo, retry=retry).reading
    prediction = reading[0] if reading else None
    result = "declined" if prediction is None else "exact" if prediction == expected else "wrong"
    return prediction, result, perf_counter() - start


def stress_variants(photo):
    photo = photo.copy()
    photo.thumbnail((960, 960), Image.Resampling.LANCZOS)
    image = np.float32(photo)
    y, x = np.mgrid[:photo.height, :photo.width]
    shade = (0.50 + 0.45 * x / photo.width)[..., None]
    glint = np.exp(-((x - photo.width * 0.57 - y * 0.14) ** 2) / (2 * (photo.width * 0.025) ** 2))
    glare = glint[..., None] * 0.62
    variants = {
        "low contrast": image * 0.48 + 62,
        "uneven light": image * shade,
        "blur": cv2.GaussianBlur(image, (0, 0), 1.25),
        "light reflection": image * (1 - glare) + 255 * glare,
        "clipped contrast": (image - 120) * 1.62 + 120,
    }
    for kind, variant in variants.items():
        yield kind, Image.fromarray(np.uint8(np.clip(variant, 0, 255)))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stress", action="store_true", help="evaluate controlled distortions")
    parser.add_argument("--no-retry", action="store_true", help="skip the added display preprocessing")
    options = parser.parse_args()
    directory = Path(__file__).parent / "data" / "evaluation"
    with (directory / "labels.csv").open(encoding="utf-8", newline="") as labels:
        examples = list(csv.DictReader(labels))

    counts = Counter()
    timings = []
    for row in examples:
        with (directory / row["image"]).open("rb") as stream:
            photo = load_photo(FileStorage(stream, filename=row["image"]))
        expected = float(row["expected_celsius"]) if row["expected_celsius"] else None
        if options.stress:
            if int(Path(row["image"]).stem.split("-")[-1]) not in STRESS_PHOTOS:
                continue
            variants = stress_variants(photo)
        else:
            variants = [(row["group"], photo)]
        for group, variant in variants:
            prediction, result, duration = assess(variant, expected, not options.no_retry)
            counts[group, result] += 1
            if options.stress or group == "check":
                timings.append(duration)
            print(f'{row["image"]} {row["model"]:18} {group:16} '
                  f'expected={str(expected):>5} actual={str(prediction):>5} {result:8} {duration:.2f}s')
    for group in dict.fromkeys(group for group, _ in counts):
        print(group, dict((result, counts[group, result]) for result in ("exact", "declined", "wrong")))
    print(f"Median on {'distorted' if options.stress else 'check'} photos: {median(timings):.2f}s")


if __name__ == "__main__":
    main()
