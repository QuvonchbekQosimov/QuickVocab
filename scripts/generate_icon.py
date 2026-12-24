"""Generate crisp multi-resolution Windows icon (assets/quickvocab.ico) matching tray monogram."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

SIZES = [16, 24, 32, 48, 64, 128, 256]


def _render_icon(base_size: int = 1024) -> Image.Image:
    """Render high-res squircle blue gradient + geometric vector 'Q' monogram."""
    img = Image.new("RGBA", (base_size, base_size), (0, 0, 0, 0))
    px = img.load()

    s = float(base_size)
    margin = s * 0.04
    radius = s * 0.25
    inner_left = margin
    inner_top = margin
    inner_right = s - margin
    inner_bottom = s - margin

    # Create squircle alpha mask
    mask = Image.new("L", (base_size, base_size), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle(
        [inner_left, inner_top, inner_right, inner_bottom],
        radius=radius,
        fill=255,
    )

    # Smooth diagonal gradient (#3B82F6 -> #1D4ED8)
    c1 = (0x3B, 0x82, 0xF6)
    c2 = (0x1D, 0x4E, 0xD8)
    grad = Image.new("RGBA", (base_size, base_size), (0, 0, 0, 0))
    gpx = grad.load()
    denom = max(1.0, (base_size - 1) * 2.0)
    for y in range(base_size):
        for x in range(base_size):
            t = (x + y) / denom
            r = int(c1[0] + (c2[0] - c1[0]) * t)
            g = int(c1[1] + (c2[1] - c1[1]) * t)
            b = int(c1[2] + (c2[2] - c1[2]) * t)
            gpx[x, y] = (r, g, b, 255)

    img = Image.composite(grad, img, mask)
    draw = ImageDraw.Draw(img)

    # Subtle inner highlight border
    draw.rounded_rectangle(
        [inner_left + 8, inner_top + 8, inner_right - 8, inner_bottom - 8],
        radius=radius - 8,
        outline=(255, 255, 255, 52),
        width=max(6, int(s * 0.015)),
    )

    # Geometric vector "Q" glyph (ring + diagonal rounded tail)
    stroke_w = int(s * 0.115)
    cx, cy = s * 0.48, s * 0.47
    rx, ry = s * 0.215, s * 0.225
    draw.ellipse(
        [cx - rx, cy - ry, cx + rx, cy + ry],
        outline=(255, 255, 255, 255),
        width=stroke_w,
    )

    tail_start = (s * 0.56, s * 0.56)
    tail_end = (s * 0.725, s * 0.725)
    draw.line([tail_start, tail_end], fill=(255, 255, 255, 255), width=stroke_w)
    cap_r = stroke_w * 0.5
    for tx, ty in (tail_start, tail_end):
        draw.ellipse([tx - cap_r, ty - cap_r, tx + cap_r, ty + cap_r], fill=(255, 255, 255, 255))

    return img


def main() -> Path:
    root = Path(__file__).resolve().parent.parent
    out_path = root / "assets" / "quickvocab.ico"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    master = _render_icon(1024)
    # Save master at 256px with all embedded Windows icon sizes downsampled cleanly via LANCZOS
    frames = [master.resize((sz, sz), Image.Resampling.LANCZOS) for sz in SIZES]
    frames[-1].save(
        out_path,
        format="ICO",
        sizes=[(sz, sz) for sz in SIZES],
        append_images=frames[:-1],
    )
    print(f"Generated {out_path} ({out_path.stat().st_size} bytes, sizes={SIZES})")
    return out_path


if __name__ == "__main__":
    main()
