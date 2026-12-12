import os
from functools import lru_cache
from hashlib import blake2s
from io import BytesIO
from pathlib import Path
from typing import Protocol, Sequence

from PIL import Image, ImageDraw, ImageFont, ImageOps


MAX_ROWS = 12
WIDTH = 1060
ROW_HEIGHT = 96
AVATAR_SIZE = 62
INK = "#202B31"
MUTED = "#576770"
PAPER = "#F0F2EF"
HEADER = "#182427"
LINE = "#E4E9E6"
FONT_FILES = (
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 2),
    ("/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc", 2),
    ("/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc", 2),
    ("/usr/share/fonts/truetype/noto/NotoSansSC-Regular.ttf", 0),
    ("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", 0),
    ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", 0),
    ("/System/Library/Fonts/PingFang.ttc", 0),
)
PALETTES = {"CCB": ("#A0EAD6", "#237C6F", "#E4F5EF"), "GBP": ("#F8BE9E", "#A75036", "#FCF0E8")}
AVATAR_PALETTES = (
    ("#E7F4EF", "#287B67"), ("#FBE9E0", "#A8583F"), ("#E9ECFA", "#505A9D"),
    ("#FBF0D9", "#88631B"), ("#F3E8F3", "#91598F"), ("#E4EEF4", "#427492"),
)


class RankingRow(Protocol):
    name: str
    group_id: str
    count: int
    avatar: bytes | None


@lru_cache(maxsize=32)
def _font(size: int, font_path: str) -> ImageFont.FreeTypeFont:
    windows_fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    candidates = [
        (font_path, 0),
        *FONT_FILES,
        (str(windows_fonts / "msyh.ttc"), 0),
        (str(windows_fonts / "simhei.ttf"), 0),
        ("NotoSansCJK-Regular.ttc", 2),
        ("WenQuanYi Micro Hei", 0),
    ]
    for path, index in candidates:
        if not path:
            continue
        try:
            return ImageFont.truetype(path, size, index=index)
        except OSError:
            continue
    raise OSError("找不到可用的中文字体，请安装 Noto Sans CJK 或在插件中配置 font_path")


def _truncate(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> str:
    if font.getlength(text) <= max_width:
        return text
    left, right = 0, len(text)
    while left < right:
        middle = (left + right + 1) // 2
        if font.getlength(text[:middle] + "…") <= max_width:
            left = middle
        else:
            right = middle - 1
    return text[:left] + "…"


def _avatar(row: RankingRow) -> Image.Image:
    if row.avatar:
        try:
            with Image.open(BytesIO(row.avatar)) as source:
                if source.width * source.height <= 16_000_000:
                    image = ImageOps.fit(ImageOps.exif_transpose(source).convert("RGBA"),
                                         (AVATAR_SIZE, AVATAR_SIZE), Image.Resampling.LANCZOS)
                    background = Image.new("RGBA", image.size, "#EDF1EF")
                    background.alpha_composite(image)
                    return background.convert("RGB")
        except (OSError, ValueError, Image.DecompressionBombError):
            pass

    variant = blake2s(str(row.group_id).encode("utf-8"), digest_size=1).digest()[0]
    background, ink = AVATAR_PALETTES[variant % len(AVATAR_PALETTES)]
    tile = Image.new("RGB", (AVATAR_SIZE, AVATAR_SIZE), background)
    draw = ImageDraw.Draw(tile)
    draw.ellipse((24, 15, 37, 28), fill=ink)
    draw.ellipse((12, 23, 21, 32), fill=ink)
    draw.ellipse((40, 23, 49, 32), fill=ink)
    draw.rounded_rectangle((18, 32, 43, 48), radius=7, fill=ink)
    return tile


def _avatar_mask() -> Image.Image:
    mask = Image.new("L", (AVATAR_SIZE * 3, AVATAR_SIZE * 3))
    ImageDraw.Draw(mask).ellipse((0, 0, mask.width - 1, mask.height - 1), fill=255)
    return mask.resize((AVATAR_SIZE, AVATAR_SIZE), Image.Resampling.LANCZOS)


def render_ranking(
    kind: str, window: str, rows: Sequence[RankingRow], font_path: str = "",
) -> bytes:
    kind = kind.upper()
    accent, ink_accent, pale = PALETTES[kind]
    visible = rows[:MAX_ROWS]
    card_top = 202
    card_bottom = card_top + 60 + (len(visible) * ROW_HEIGHT if visible else 154)
    image = Image.new("RGB", (WIDTH, card_bottom + 42), PAPER)
    draw = ImageDraw.Draw(image)

    draw.rounded_rectangle((40, 34, WIDTH - 40, 184), radius=28, fill=HEADER)
    draw.rounded_rectangle((71, 59, 147, 91), radius=16, fill=accent)
    draw.text((109, 75), kind, font=_font(17, font_path), fill=HEADER, anchor="mm", stroke_width=1)
    draw.text((72, 130), "群聊使用排行榜", font=_font(42, font_path), fill="#F8FCF9",
              anchor="lm", stroke_width=1)
    draw.text((WIDTH - 72, 75), window, font=_font(24, font_path), fill=accent, anchor="rm")
    for index, height in enumerate((16, 25, 36)):
        left = WIDTH - 128 + index * 21
        draw.rounded_rectangle((left, 151 - height, left + 12, 151), radius=4, fill=accent)

    draw.rounded_rectangle((40, card_top, WIDTH - 40, card_bottom), radius=24, fill="white")
    label_font = _font(18, font_path)
    draw.text((104, card_top + 31), "排名", fill=MUTED, font=label_font, anchor="mm")
    draw.text((153, card_top + 31), "群聊", fill=MUTED, font=label_font, anchor="lm")
    draw.text((WIDTH - 72, card_top + 31), "使用次数", fill=MUTED, font=label_font, anchor="rm")
    draw.line((72, card_top + 59, WIDTH - 72, card_top + 59), fill=LINE)

    if not visible:
        draw.text((WIDTH // 2, card_top + 136), "这个时间段暂无记录",
                  fill=MUTED, font=_font(28, font_path), anchor="mm")
    else:
        _draw_rows(image, draw, visible, card_top + 60, ink_accent, pale, font_path)

    output = BytesIO()
    image.save(output, format="PNG", optimize=True)
    return output.getvalue()


def _draw_rows(image, draw, rows, top, ink_accent, pale, font_path):
    peak = max(1, max(row.count for row in rows))
    mask = _avatar_mask()
    rank_font = _font(22, font_path)
    name_font = _font(29, font_path)
    count_font = _font(30, font_path)

    for rank, row in enumerate(rows, start=1):
        center = top + ROW_HEIGHT // 2
        top += ROW_HEIGHT
        if rank <= 3:
            draw.rounded_rectangle((81, center - 21, 127, center + 21), radius=13, fill=pale)
        draw.text((104, center), f"{rank:02d}", anchor="mm", font=rank_font,
                  fill=ink_accent if rank <= 3 else MUTED)
        image.paste(_avatar(row), (153, center - AVATAR_SIZE // 2), mask)

        name = " ".join(str(row.name or "").split()) or "群聊"
        draw.text((235, center - 13), _truncate(name, name_font, 474), anchor="lm", font=name_font,
                  fill=INK, stroke_width=1)
        group_id = f"群号 {row.group_id}"
        id_font = _font(18, font_path)
        while id_font.getlength(group_id) > 474 and id_font.size > 9:
            id_font = _font(id_font.size - 1, font_path)
        draw.text((235, center + 18), group_id, anchor="lm", font=id_font, fill=MUTED)

        draw.text((WIDTH - 72, center - 13), f"{row.count:,}", anchor="rm", font=count_font,
                  fill=INK, stroke_width=1)
        bar_left, bar_right = 733, WIDTH - 72
        draw.rounded_rectangle((bar_left, center + 15, bar_right, center + 23), radius=4, fill=pale)
        fill_width = round((bar_right - bar_left) * row.count / peak)
        if fill_width:
            draw.rounded_rectangle((bar_left, center + 15, bar_left + fill_width, center + 23),
                                   radius=4, fill=ink_accent)
        if rank < len(rows):
            draw.line((72, top, WIDTH - 72, top), fill=LINE)
