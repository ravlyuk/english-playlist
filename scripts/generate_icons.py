"""Render PNG app icons (gradient tile + play triangle).

Run: uv run --with pillow scripts/generate_icons.py
"""

from pathlib import Path

from PIL import Image, ImageDraw

ICONS_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "icons"
START_COLOR = (139, 92, 246)
END_COLOR = (34, 211, 238)
SUPERSAMPLING = 4


def _gradient(size: int) -> Image.Image:
    image = Image.new("RGB", (size, size))
    pixels = image.load()
    for x in range(size):
        for y in range(size):
            ratio = (x + y) / (2 * (size - 1))
            pixels[x, y] = tuple(
                round(start + (end - start) * ratio)
                for start, end in zip(START_COLOR, END_COLOR, strict=True)
            )
    return image


def render_icon(size: int, *, is_rounded: bool) -> Image.Image:
    canvas_size = size * SUPERSAMPLING
    image = _gradient(canvas_size).convert("RGBA")
    if is_rounded:
        mask = Image.new("L", (canvas_size, canvas_size), 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, canvas_size - 1, canvas_size - 1), radius=canvas_size // 4, fill=255
        )
        image.putalpha(mask)
    unit = canvas_size / 64
    triangle = [(26 * unit, 19 * unit), (26 * unit, 45 * unit), (47 * unit, 32 * unit)]
    ImageDraw.Draw(image).polygon(triangle, fill="white")
    return image.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    ICONS_DIR.mkdir(parents=True, exist_ok=True)
    render_icon(180, is_rounded=False).save(ICONS_DIR / "apple-touch-icon.png")
    for size in (192, 512):
        render_icon(size, is_rounded=True).save(ICONS_DIR / f"icon-{size}.png")


if __name__ == "__main__":
    main()
