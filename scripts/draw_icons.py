# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "cairosvg",
#     "pillow",
# ]
# ///
"""Draw the site's icons in static/ from the wrench in WRENCH below.

Run it after changing the drawing or colours, and commit what it writes:

    uv run scripts/draw_icons.py

The build copies static/ to the site's root as it is, so it never runs this.
"""

from __future__ import annotations

import io
from pathlib import Path

import cairosvg
from PIL import Image

STATIC = Path(__file__).resolve().parent.parent / "static"
BLUE = "#0a5bc4"  # the site's link colour

# An open-ended wrench on a 100-unit square, pointing up and to the right:
# a handle with a hole, and a round head with a slot cut into it.
WRENCH = f"""<g transform="rotate(45 50 50)">
  <rect x="43" y="38" width="14" height="50" rx="7" fill="#fff"/>
  <circle cx="50" cy="28" r="18" fill="#fff"/>
  <rect x="43" y="6" width="14" height="22" fill="{BLUE}"/>
  <circle cx="50" cy="28" r="7" fill="{BLUE}"/>
  <circle cx="50" cy="80" r="3.5" fill="{BLUE}"/>
</g>"""


def svg(corner: float = 22, scale: float = 1) -> str:
    """The icon: the wrench on a blue square, with rounded corners unless corner is 0.

    scale shrinks the wrench toward the middle, for icons that get cropped.
    """
    wrench = WRENCH if scale == 1 else f'<g transform="translate(50 50) scale({scale}) translate(-50 -50)">{WRENCH}</g>'
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        f'<rect width="100" height="100" rx="{corner}" fill="{BLUE}"/>{wrench}</svg>\n'
    )


def png(source: str, size: int) -> bytes:
    return cairosvg.svg2png(bytestring=source.encode(), output_width=size, output_height=size)


def main() -> None:
    rounded = svg()
    (STATIC / "icon.svg").write_text(rounded, "utf-8")
    (STATIC / "icon-192.png").write_bytes(png(rounded, 192))
    (STATIC / "icon-512.png").write_bytes(png(rounded, 512))
    # Android crops maskable icons to its own shape, keeping only the middle
    # 80%, so this one fills the square and keeps the wrench inside that.
    (STATIC / "icon-maskable-512.png").write_bytes(png(svg(corner=0, scale=0.72), 512))
    # iOS rounds the corners itself and fills transparent ones with black.
    (STATIC / "apple-touch-icon.png").write_bytes(png(svg(corner=0, scale=0.85), 180))
    # Browsers ask for /favicon.ico on pages that name no icon, as tools don't.
    large = Image.open(io.BytesIO(png(rounded, 48)))
    large.save(STATIC / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)])
    print(f"Drew the icons in {STATIC}")


if __name__ == "__main__":
    main()
