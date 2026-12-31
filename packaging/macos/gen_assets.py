"""生成 macOS 打包所需素材：App 图标（.icns）与 DMG 安装窗口背景图。"""

from __future__ import annotations

import math
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ICON_FONT = "/System/Library/Fonts/Supplemental/Arial Rounded Bold.ttf"
LATIN_FONT = "/System/Library/Fonts/SFNSRounded.ttf"
LATIN_FONT_FALLBACK = "/System/Library/Fonts/Supplemental/Arial Bold.ttf"
CJK_FONT = "/System/Library/Fonts/Hiragino Sans GB.ttc"
CJK_FONT_FALLBACK = "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"


def font(path: str, size: int, index: int = 0) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(path, size=size, index=index)
    except OSError:
        return ImageFont.truetype(CJK_FONT_FALLBACK, size=size)


def diagonal_gradient(size: int, top: tuple[int, int, int], mid: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    image = Image.new("RGB", (size, size))
    pixels = image.load()
    for y in range(size):
        for x in range(size):
            t = (x * 0.35 + y * 0.65) / size
            if t < 0.5:
                u = t / 0.5
                color = tuple(int(top[i] + (mid[i] - top[i]) * u) for i in range(3))
            else:
                u = (t - 0.5) / 0.5
                color = tuple(int(mid[i] + (bottom[i] - mid[i]) * u) for i in range(3))
            pixels[x, y] = color
    return image


def squircle_mask(size: int, inset: int, radius: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle([inset, inset, size - inset, size - inset], radius=radius, fill=255)
    return mask


def draw_arc_ring(canvas: Image.Image, center: tuple[int, int], rx: int, ry: int, start: float, end: float, color: tuple[int, int, int, int], width: int, rotation: float = 0) -> None:
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    steps = 120
    points = []
    for i in range(steps + 1):
        angle = math.radians(start + (end - start) * i / steps)
        x = math.cos(angle) * rx
        y = math.sin(angle) * ry
        xr = x * math.cos(rotation) - y * math.sin(rotation)
        yr = x * math.sin(rotation) + y * math.cos(rotation)
        points.append((center[0] + xr, center[1] + yr))
    draw.line(points, fill=color, width=width, joint="curve")
    canvas.alpha_composite(layer)


def build_icon_png(output: Path) -> Path:
    size = 1024
    inset = 62
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gradient = diagonal_gradient(size, (8, 14, 30), (21, 57, 128), (59, 130, 246)).convert("RGBA")
    mask = squircle_mask(size, inset, 232)
    canvas.paste(gradient, (0, 0), mask)

    # 顶部柔光
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([150, -160, 880, 420], fill=(147, 197, 253, 70))
    glow = glow.filter(ImageFilter.GaussianBlur(90))
    canvas.alpha_composite(Image.composite(glow, Image.new("RGBA", (size, size), (0, 0, 0, 0)), mask))

    # 轨道环与节点，寓意 “Personal Agent”
    draw_arc_ring(canvas, (512, 452), 330, 250, 190, 350, (191, 219, 254, 200), 14, rotation=math.radians(-16))
    draw_arc_ring(canvas, (512, 452), 330, 250, 10, 150, (96, 165, 250, 120), 8, rotation=math.radians(-16))
    for angle_deg, radius in ((198, 16), (330, 12)):
        angle = math.radians(angle_deg)
        x = 512 + math.cos(angle) * 330 * math.cos(math.radians(-16)) - math.sin(angle) * 250 * math.sin(math.radians(-16))
        y = 452 + math.cos(angle) * 330 * math.sin(math.radians(-16)) + math.sin(angle) * 250 * math.cos(math.radians(-16))
        dot = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        dd = ImageDraw.Draw(dot)
        dd.ellipse([x - radius, y - radius, x + radius, y + radius], fill=(255, 255, 255, 245))
        glow_dot = dot.filter(ImageFilter.GaussianBlur(10))
        canvas.alpha_composite(glow_dot)
        canvas.alpha_composite(dot)

    # 主标题
    text_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    td = ImageDraw.Draw(text_layer)
    title_font = font(ICON_FONT, 248)
    title = "OPAA"
    bbox = td.textbbox((0, 0), title, font=title_font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    tx, ty = (size - tw) / 2 - bbox[0], 366 - th / 2 - bbox[1]
    shadow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.text((tx, ty + 10), title, font=title_font, fill=(2, 10, 30, 160))
    canvas.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(12)))
    td.text((tx, ty), title, font=title_font, fill=(255, 255, 255, 255))
    sub_font = font(LATIN_FONT, 46)
    sub = "PERSONAL  AGENT"
    sb = td.textbbox((0, 0), sub, font=sub_font)
    sw = sb[2] - sb[0]
    td.text(((size - sw) / 2 - sb[0], 660), sub, font=sub_font, fill=(191, 219, 254, 235))
    # 底部小圆点装饰
    for i, alpha in enumerate((255, 170, 110)):
        cx = 512 + (i - 1) * 42
        td.ellipse([cx - 7, 780, cx + 7, 794], fill=(147, 197, 253, alpha))
    canvas.alpha_composite(text_layer)

    # 外描边
    border = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    bd = ImageDraw.Draw(border)
    bd.rounded_rectangle([inset, inset, size - inset, size - inset], radius=232, outline=(147, 197, 253, 110), width=6)
    canvas.alpha_composite(border)

    output.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output)
    return output


def build_icns(icon_png: Path, icns_path: Path) -> None:
    iconset = icns_path.parent / "AppIcon.iconset"
    if iconset.exists():
        shutil.rmtree(iconset)
    iconset.mkdir(parents=True)
    sizes = [(16, "icon_16x16.png"), (32, "icon_16x16@2x.png"), (32, "icon_32x32.png"), (64, "icon_32x32@2x.png"), (128, "icon_128x128.png"), (256, "icon_128x128@2x.png"), (256, "icon_256x256.png"), (512, "icon_256x256@2x.png"), (512, "icon_512x512.png"), (1024, "icon_512x512@2x.png")]
    source = Image.open(icon_png).convert("RGBA")
    for px, name in sizes:
        source.resize((px, px), Image.LANCZOS).save(iconset / name)
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(icns_path)], check=True)
    shutil.rmtree(iconset)


def build_background_png(output: Path) -> Path:
    width, height = 720, 540
    bg = Image.new("RGBA", (width, height), (10, 14, 24, 255))
    # 背景渐变
    px = bg.load()
    for y in range(height):
        for x in range(width):
            t = y / height
            r = int(9 + 8 * t)
            g = int(13 + 13 * t)
            b = int(24 + 22 * t)
            px[x, y] = (r, g, b, 255)
    # 顶部蓝色光晕
    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([60, -260, 660, 220], fill=(37, 99, 235, 95))
    glow = glow.filter(ImageFilter.GaussianBlur(70))
    bg.alpha_composite(glow)
    # 点阵
    dots = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    dd = ImageDraw.Draw(dots)
    for yy in range(24, height, 28):
        for xx in range(24, width, 28):
            if 150 < yy < 330:
                continue
            dd.point((xx, yy), fill=(120, 140, 175, 70))
    bg.alpha_composite(dots)

    draw = ImageDraw.Draw(bg)
    # 图标落位处的光晕与虚线框
    for cx in (170, 550):
        halo = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        hd = ImageDraw.Draw(halo)
        hd.ellipse([cx - 120, 230 - 120, cx + 120, 230 + 120], fill=(59, 130, 246, 56))
        halo = halo.filter(ImageFilter.GaussianBlur(38))
        bg.alpha_composite(halo)
    for cx in (170, 550):
        box = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        bd = ImageDraw.Draw(box)
        bd.rounded_rectangle([cx - 92, 230 - 92, cx + 92, 230 + 92], radius=44, outline=(120, 155, 215, 90), width=3)
        bg.alpha_composite(box)

    # 箭头
    arrow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ad = ImageDraw.Draw(arrow)
    y = 230
    ad.line([(284, y), (430, y)], fill=(96, 165, 250, 240), width=8)
    ad.polygon([(450, y), (408, y - 24), (408, y + 24)], fill=(96, 165, 250, 240))
    bg.alpha_composite(arrow.filter(ImageFilter.GaussianBlur(6)))
    bg.alpha_composite(arrow)

    # 标题
    f_title = font(LATIN_FONT, 46)
    f_sub = font(CJK_FONT, 17)
    f_main = font(CJK_FONT, 22)
    f_small = font(CJK_FONT, 14)
    title = "OPAA"
    tb = draw.textbbox((0, 0), title, font=f_title)
    draw.text(((width - (tb[2] - tb[0])) / 2 - tb[0], 30), title, font=f_title, fill=(240, 245, 255, 255))
    caption = "OpenPersonalArmAgent · 个人智能体工作台"
    cb = draw.textbbox((0, 0), caption, font=f_sub)
    draw.text(((width - (cb[2] - cb[0])) / 2 - cb[0], 96), caption, font=f_sub, fill=(148, 168, 198, 255))

    hint = "将 OPAA 拖入右侧 Applications 文件夹即可完成安装"
    hb = draw.textbbox((0, 0), hint, font=f_main)
    draw.text(((width - (hb[2] - hb[0])) / 2 - hb[0], 420), hint, font=f_main, fill=(231, 237, 248, 255))
    foot = "首次打开如提示“无法验证开发者”，请在 OPAA 上点右键 → 打开"
    fb = draw.textbbox((0, 0), foot, font=f_small)
    draw.text(((width - (fb[2] - fb[0])) / 2 - fb[0], 462), foot, font=f_small, fill=(132, 150, 178, 255))
    foot2 = "数据保存在 ~/Library/Application Support/OPAA"
    f2b = draw.textbbox((0, 0), foot2, font=f_small)
    draw.text(((width - (f2b[2] - f2b[0])) / 2 - f2b[0], 488), foot2, font=f_small, fill=(110, 128, 155, 255))

    output.parent.mkdir(parents=True, exist_ok=True)
    bg.convert("RGB").save(output)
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
