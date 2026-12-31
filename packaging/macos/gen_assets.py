"""用 Pillow 代码生成 OPA 应用图标与 DMG 安装背景，不使用 AI 图片。"""

from __future__ import annotations

import math
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

LATIN_FONT = "/System/Library/Fonts/SFNSRounded.ttf"
LATIN_FONT_FALLBACK = "/System/Library/Fonts/Supplemental/Arial Bold.ttf"
CJK_FONT = "/System/Library/Fonts/Hiragino Sans GB.ttc"
CJK_FONT_FALLBACK = "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"
INK = (35, 38, 45, 255)
ACCENT = (100, 103, 242, 255)


def font(path: str, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(path, size=size)
    except OSError:
        return ImageFont.truetype(CJK_FONT_FALLBACK, size=size)


def gradient(size: tuple[int, int], top: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    width, height = size
    image = Image.new("RGBA", size)
    draw = ImageDraw.Draw(image)
    for y in range(height):
        t = y / max(1, height - 1)
        color = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)) + (255,)
        draw.line((0, y, width, y), fill=color)
    return image


def rounded_mask(size: int, inset: int, radius: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (inset, inset, size - inset, size - inset), radius=radius, fill=255
    )
    return mask


def draw_opa_mark(canvas: Image.Image, scale: float = 1.0, offset: tuple[int, int] = (0, 0)) -> None:
    """与 static/opa-mark.svg 同构：右侧断开圆环，节点嵌入切口。"""
    cx, cy = 500 + offset[0], 510 + offset[1]
    radius = 290 * scale
    stroke = max(1, round(93 * scale))
    bounds = (cx - radius, cy - radius, cx + radius, cy + radius)
    draw = ImageDraw.Draw(canvas)
    draw.arc(bounds, start=28, end=332, fill=INK, width=stroke)
    cap = stroke / 2
    for angle_deg in (28, 332):
        angle = math.radians(angle_deg)
        x, y = cx + math.cos(angle) * radius, cy + math.sin(angle) * radius
        draw.ellipse((x - cap, y - cap, x + cap, y + cap), fill=INK)
    eye_radius = 27 * scale
    for x in (414 + offset[0], 594 + offset[0]):
        y = 510 + offset[1]
        draw.ellipse((x - eye_radius, y - eye_radius, x + eye_radius, y + eye_radius), fill=ACCENT)
    draw.arc((463 + offset[0], 548 + offset[1], 541 + offset[0], 594 + offset[1]), start=18, end=162, fill=INK, width=15)
    nx, ny, nr = 864 + offset[0], 510 + offset[1], 54 * scale
    draw.ellipse((nx - nr, ny - nr, nx + nr, ny + nr), fill=ACCENT)


def build_icon_png(output: Path) -> Path:
    size = 1024
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    background = gradient((size, size), (249, 249, 246), (226, 228, 250))
    mask = rounded_mask(size, 48, 230)
    canvas.paste(background, (0, 0), mask)
    draw_opa_mark(canvas)
    border = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(border).rounded_rectangle(
        (49, 49, 975, 975), radius=229, outline=(35, 38, 45, 22), width=2
    )
    canvas.alpha_composite(border)
    output.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output)
    return output


def build_icns(icon_png: Path, icns_path: Path) -> None:
    iconset = icns_path.parent / "AppIcon.iconset"
    if iconset.exists():
        shutil.rmtree(iconset)
    iconset.mkdir(parents=True)
    sizes = [
        (16, "icon_16x16.png"), (32, "icon_16x16@2x.png"),
        (32, "icon_32x32.png"), (64, "icon_32x32@2x.png"),
        (128, "icon_128x128.png"), (256, "icon_128x128@2x.png"),
        (256, "icon_256x256.png"), (512, "icon_256x256@2x.png"),
        (512, "icon_512x512.png"), (1024, "icon_512x512@2x.png"),
    ]
    source = Image.open(icon_png).convert("RGBA")
    for pixels, name in sizes:
        source.resize((pixels, pixels), Image.LANCZOS).save(iconset / name)
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(icns_path)], check=True)
    shutil.rmtree(iconset)


def centered_text(draw: ImageDraw.ImageDraw, text: str, y: int, text_font: ImageFont.FreeTypeFont, fill: tuple[int, ...], width: int = 720) -> None:
    box = draw.textbbox((0, 0), text, font=text_font)
    draw.text(((width - (box[2] - box[0])) / 2 - box[0], y), text, font=text_font, fill=fill)


def build_background_png(output: Path) -> Path:
    width, height = 720, 540
    background = gradient((width, height), (250, 250, 248), (240, 241, 247))
    draw = ImageDraw.Draw(background)
    draw.line((52, 128, 668, 128), fill=(35, 38, 45, 18), width=1)
    for cx in (170, 550):
        draw.rounded_rectangle((cx - 86, 144, cx + 86, 316), radius=42, outline=(35, 38, 45, 24), width=2)
    draw.line((290, 230, 408, 230), fill=ACCENT, width=5)
    draw.polygon(((438, 230), (408, 213), (408, 247)), fill=ACCENT)

    centered_text(draw, "OPA", 35, font(LATIN_FONT, 44), INK)
    centered_text(draw, "开源个人智能体", 91, font(CJK_FONT, 16), (105, 108, 112, 255))
    centered_text(draw, "将 OPA 拖入右侧 Applications 文件夹", 388, font(CJK_FONT, 21), INK)
    centered_text(draw, "拖动即安装 · 模型与数据由你自己掌握", 437, font(CJK_FONT, 14), (112, 114, 117, 255))
    centered_text(draw, "首次打开如提示无法验证开发者，请在 OPA 上点右键 → 打开", 479, font(CJK_FONT, 12), (138, 140, 143, 255))
    background.convert("RGB").save(output)
    return output


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "build/assets")
    out.mkdir(parents=True, exist_ok=True)
    icon_png = build_icon_png(out / "icon_1024.png")
    build_icns(icon_png, out / "AppIcon.icns")
    build_background_png(out / "background.png")
    print(f"assets ready: {out}")


if __name__ == "__main__":
    main()
