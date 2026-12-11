"""Turn black (or near-black) pixels in an image transparent.

Reads an image, keys out pixels whose brightest channel falls below a
feathered threshold, and writes a PNG with a real alpha channel. Existing
alpha is respected: already-transparent pixels stay transparent, and opaque
(non-black) pixels keep their alpha. The threshold feather avoids crunchy
edges on anti-aliased art.

Usage:
    uv run python scripts/black_to_transparent.py INPUT OUTPUT
    uv run python scripts/black_to_transparent.py INPUT OUTPUT --low 8 --high 48

Defaults: --low 16 --high 64 (channel values, 0-255).
"""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageChops


def _feather_lut(low: int, high: int) -> list[int]:
    lut = []
    for value in range(256):
        if value <= low:
            lut.append(0)
        elif value >= high:
            lut.append(255)
        else:
            lut.append(round(255 * (value - low) / (high - low)))
    return lut


def key_out_black(image: Image.Image, low: int, high: int) -> Image.Image:
    """Return an RGBA copy with near-black pixels keyed transparent."""
    rgba = image.convert("RGBA")
    red, green, blue, alpha = rgba.split()
    brightest = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    key = brightest.point(_feather_lut(low, high))
    combined = ImageChops.multiply(alpha, key)
    out = rgba.copy()
    out.putalpha(combined)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Turn black pixels transparent (black-key to alpha)."
    )
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--low", type=int, default=16, help="at or below: fully transparent"
    )
    parser.add_argument(
        "--high", type=int, default=64, help="at or above: fully opaque"
    )
    args = parser.parse_args(argv)
    image = Image.open(args.input)
    result = key_out_black(image, args.low, args.high)
    result.save(args.output)
    print(
        f"{args.input} -> {args.output} ({result.width}x{result.height}, feather {args.low}-{args.high})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
