"""用 Pillow 代码生成 Open Personal Agent（Open-Pagent）应用图标与 DMG 安装背景，不使用 AI 图片。

图形与 static/opa-mark.svg 同构：
  断环（缺口在右上 -63°~-30°）+ 嵌在切口里的紫色圆点 + 胶囊眼 + 弧线微笑。
"""

from __future__ import annotations

import math
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

LATIN_FONT = "/System/Library/Fonts/SFNSRounded.ttf"
CJK_FONT = "/System/Library/Fonts/Hiragino Sans GB.ttc"
CJK_FONT_FALLBACK = "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"

INK = (35, 33, 46, 255)
PURPLE = (143, 89, 236, 255)

# 与 128 视图一致的几何比例（圆环外半径 = 58 单位）
U = 1 / 58.0
GAP_START_DEG = -30.0   # 缺口下端（右侧，偏上）
GAP_END_DEG = 297.0     # 缺口上端（-63°）
DOT_ANGLE_DEG = -46.5
DOT_DIST_U = 57.9
DOT_R_U = 11.1
EYE_W_U, EYE_H_U, EYE_X_U, EYE_Y_U = 10.5, 18.6, 20.0, -1.0
SMILE_HALF_U, SMILE_Y_U, SMILE_DEPTH_U, SMILE_W_U = 8.9, 14.3, 6.9, 5.6


def font(path: str, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(path, size=size)
    except OSError:
        return ImageFont.truetype(CJK_FONT_FALLBACK, size=size)


def lerp(c1, c2, t):
    return tuple(int(round(c1[i] + (c2[i] - c1[i]) * t)) for i in range(len(c1)))


def diag_gradient(size: tuple[int, int], c1, c2) -> Image.Image:
    """左上到右下的线性渐变：先画 48×48 再放大，避免逐像素扫大图。"""
    n = 48
    small = Image.new("RGBA", (n, n))
    px = small.load()
    for y in range(n):
        for x in range(n):
            t = (x + y) / (2 * (n - 1))
            px[x, y] = lerp(c1, c2, t)
    return small.resize(size, Image.BICUBIC)


def radial_glow(size: tuple[int, int], color, strength: float, center: tuple[float, float], radius: float) -> Image.Image:
    n = 64
    small = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    px = small.load()
    cx, cy = center[0] * (n - 1), center[1] * (n - 1)
    maxd = radius * (n - 1)
    for y in range(n):
        for x in range(n):
            d = math.hypot(x - cx, y - cy) / maxd
            if d < 1:
                a = (1 - d) ** 2 * strength
                px[x, y] = (color[0], color[1], color[2], int(round(255 * a)))
    return small.resize(size, Image.BICUBIC)


def rounded_mask(size: int, inset: int, radius: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((inset, inset, size - inset, size - inset), radius=radius, fill=255)
    return mask


def mark_layers(
    size: int,
    cx: float,
    cy: float,
    outer_r: float,
    ring_grad: tuple[tuple[int, ...], tuple[int, ...]],
    dot_grad: tuple[tuple[int, ...], tuple[int, ...]],
    ink: tuple[int, ...],
) -> Image.Image:
    """在透明图层上画出 OPA 断环表情标志（坐标为像素，可超采样）。"""
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    s = outer_r * U  # 1 单位对应的像素
    stroke = 15.0 * s
    mid_r = 50.5 * s

    # 1) 断环：PIL arc 的宽度从外边界向内生长，起点 -30° 顺时针到 297°（=-63°）
    ring_mask = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(ring_mask)
    d.arc((cx - outer_r, cy - outer_r, cx + outer_r, cy + outer_r), start=GAP_START_DEG, end=GAP_END_DEG, fill=255, width=max(1, round(stroke)))
    g = diag_gradient((size, size), ring_grad[0], ring_grad[1])
    layer.paste(g, (0, 0), ring_mask)

    # 2) 紫色节点：嵌在缺口里，圆心略超出外环
    ang = math.radians(DOT_ANGLE_DEG)
    nx, ny = cx + math.cos(ang) * DOT_DIST_U * s, cy + math.sin(ang) * DOT_DIST_U * s
    nr = DOT_R_U * s
    dot_mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(dot_mask).ellipse((nx - nr, ny - nr, nx + nr, ny + nr), fill=255)
    # 局部渐变：左上亮、右下深
    small = Image.new("RGBA", (32, 32))
    sp = small.load()
    for yy in range(32):
        for xx in range(32):
            sp[xx, yy] = lerp(dot_grad[0], dot_grad[1], (xx + yy) / 62)
    dg = small.resize((size, size), Image.BICUBIC)
    layer.paste(dg, (0, 0), dot_mask)

    # 3) 表情
    dr = ImageDraw.Draw(layer)
    ew, eh = EYE_W_U * s, EYE_H_U * s
    ey = cy + EYE_Y_U * s
    for sign in (-1, 1):
        ex = cx + sign * EYE_X_U * s
        dr.rounded_rectangle((ex - ew / 2, ey - eh / 2, ex + ew / 2, ey + eh / 2), radius=ew / 2, fill=ink)
    a = SMILE_HALF_U * s
    sag = SMILE_DEPTH_U * s / 2.0
    R = (a * a + sag * sag) / (2 * sag)
    sy = cy + SMILE_Y_U * s  # 端点中心线的 y
    ccx, ccy = cx, sy - (R - sag)
    theta = math.degrees(math.asin(min(1.0, a / R)))
    sw = max(1, round(SMILE_W_U * s))
    rr = R + sw / 2  # PIL 的 arc 线宽向内生长，这里把外边界抬高半个线宽让描边居中
    dr.arc((ccx - rr, ccy - rr, ccx + rr, ccy + rr), start=90 - theta, end=90 + theta, fill=ink, width=sw)
    cap = sw / 2
    for sign in (-1, 1):
        px_ = cx + sign * a
        dr.ellipse((px_ - cap, sy - cap, px_ + cap, sy + cap), fill=ink)
    return layer


def build_icon_png(output: Path) -> Path:
    S = 2048  # 2× 超采样，最后缩到 1024
    canvas = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    bg = diag_gradient((S, S), (44, 41, 61, 255), (25, 24, 37, 255))
    bg.alpha_composite(radial_glow((S, S), (124, 81, 238), 0.5, center=(0.74, 0.82), radius=0.8))
    bg.alpha_composite(radial_glow((S, S), (255, 255, 255), 0.07, center=(0.24, 0.16), radius=0.7))
    mask = rounded_mask(S, 96, 460)
    canvas.paste(bg, (0, 0), mask)
    ImageDraw.Draw(canvas).rounded_rectangle((98, 98, S - 98, S - 98), radius=458, outline=(255, 255, 255, 26), width=3)

    mark = mark_layers(
        S,
        cx=S / 2,
        cy=S / 2,
        outer_r=S * 0.298,
        ring_grad=((255, 255, 255, 255), (214, 201, 255, 255)),
        dot_grad=((172, 118, 248, 255), (138, 84, 234, 255)),
        ink=(255, 255, 255, 255),
    )
    canvas.alpha_composite(mark)
    icon = canvas.resize((1024, 1024), Image.LANCZOS)
    output.parent.mkdir(parents=True, exist_ok=True)
    icon.save(output)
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


def centered_text(draw: ImageDraw.ImageDraw, text: str, y: float, text_font: ImageFont.FreeTypeFont, fill, width: int) -> None:
    box = draw.textbbox((0, 0), text, font=text_font)
    draw.text(((width - (box[2] - box[0])) / 2 - box[0], y), text, font=text_font, fill=fill)


def build_background_png(output: Path) -> Path:
    """720×540 的 2× 版本（1440×1080），Retina 屏也清晰。"""
    K = 2
    width, height = 720 * K, 540 * K
    background = diag_gradient((width, height), (252, 252, 250, 255), (241, 240, 249, 255))
    background.alpha_composite(radial_glow((width, height), (143, 89, 236), 0.16, center=(0.12, 0.08), radius=0.55))

    mark = mark_layers(
        width,
        cx=width / 2,
        cy=40 * K,
        outer_r=23 * K,
        ring_grad=((35, 33, 46, 255), (96, 62, 178, 255)),
        dot_grad=((156, 102, 242, 255), (135, 82, 230, 255)),
        ink=INK,
    )
    background.alpha_composite(mark)
    draw = ImageDraw.Draw(background)

    centered_text(draw, "Open Personal Agent", 64 * K, font(LATIN_FONT, 30 * K), INK, width)
    centered_text(draw, "常用名 Open-Pagent · 开源个人智能体", 108 * K, font(CJK_FONT, 13 * K), (122, 120, 134, 255), width)
    draw.line((52 * K, 142 * K, 668 * K, 142 * K), fill=(35, 33, 46, 20), width=K)

    for cx in (170, 550):
        draw.rounded_rectangle(
            ((cx - 88) * K, 152 * K, (cx + 88) * K, 308 * K),
            radius=40 * K, outline=(35, 33, 46, 26), width=K,
        )
    draw.line((292 * K, 230 * K, 404 * K, 230 * K), fill=PURPLE, width=4 * K)
    draw.polygon(((432 * K, 230 * K), (402 * K, 213 * K), (402 * K, 247 * K)), fill=PURPLE)

    centered_text(draw, "将 Open Personal Agent 拖入右侧 Applications 文件夹", 350 * K, font(CJK_FONT, 19 * K), INK, width)
    centered_text(draw, "拖动即安装 · 模型与数据由你自己掌握", 396 * K, font(CJK_FONT, 13 * K), (112, 110, 124, 255), width)
    centered_text(draw, "首次打开如提示无法验证开发者，请在 Open Personal Agent 上点右键 → 打开", 438 * K, font(CJK_FONT, 10 * K), (140, 138, 152, 255), width)
    out = background.convert("RGB")
    out.save(output)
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
