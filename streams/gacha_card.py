import unicodedata
from functools import lru_cache
from io import BytesIO
from pathlib import Path
import requests
from PIL import Image, ImageDraw, ImageFont

FONT_PATH = Path(__file__).resolve().parent / "fonts" / "MochiyPopOne-Regular.ttf"
WIDTH, HEIGHT = 1200, 630
BACKGROUND = "#fbfbf7"
TEXT = "#22262b"
DIM = "#767b82"
RANK_COLORS = {
    "X": ["#ff5f6d", "#ffc371", "#47e891", "#3fa7ff", "#c56cf0"],
    "S+": ["#f7b733", "#ffe38a", "#f7b733"],
    "S": ["#a855f7", "#a855f7"],
    "A": ["#1fae7a", "#1fae7a"],
    "B": ["#3b82f6", "#3b82f6"],
    "C": ["#9aa0a6", "#9aa0a6"],
}
PLATFORM_COLORS = {"youtube": "#ef3d3d", "twitch": "#9146ff"}


def font(size):
    return ImageFont.truetype(str(FONT_PATH), size)


def to_rgb(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def gradient(width, height, colors):
    image = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(image)
    stops = [to_rgb(c) for c in colors]
    for x in range(width):
        position = x / max(width - 1, 1) * (len(stops) - 1)
        i = min(int(position), len(stops) - 2)
        t = position - i
        color = tuple(round(a + (b - a) * t) for a, b in zip(stops[i], stops[i + 1]))
        draw.line([(x, 0), (x, height)], fill=color)
    return image


def rounded_mask(width, height, radius):
    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, width - 1, height - 1), radius=radius, fill=255)
    return mask


def paste_pill(image, x, y, text, size, colors, text_color="#ffffff"):
    text_font = font(size)
    width = int(ImageDraw.Draw(image).textlength(text, font=text_font)) + size
    height = int(size * 1.5)
    image.paste(gradient(width, height, colors), (x, y), rounded_mask(width, height, height // 2))
    ImageDraw.Draw(image).text((x + width / 2, y + height / 2), text, font=text_font, fill=text_color, anchor="mm")
    return width, height


def fetch_icon(url, size):
    try:
        resp = requests.get(url, timeout=10)
        icon = Image.open(BytesIO(resp.content)).convert("RGB")
    except Exception:
        icon = Image.new("RGB", (size, size), "#dddddd")
    icon = icon.resize((size, size))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    return icon, mask


@lru_cache(maxsize=4096)
def glyph(char):
    image = Image.new("L", (60, 60))
    ImageDraw.Draw(image).text((10, 10), char, font=font(40), fill=255)
    return image.tobytes()


def drawable(text):
    missing = glyph("\U0010fffd")
    chars = []
    for char in unicodedata.normalize("NFKC", text):
        if char.isspace() or glyph(char) != missing:
            chars.append(char)
    return " ".join("".join(chars).split())


def shorten(draw, text, text_font, max_width):
    if draw.textlength(text, font=text_font) <= max_width:
        return text
    while text and draw.textlength(text + "…", font=text_font) > max_width:
        text = text[:-1]
    return text + "…"


def format_count(count):
    if count >= 10000:
        return f"{(count // 1000) / 10:g}万人"
    return f"{count:,}人"


@lru_cache(maxsize=32)
def render_card(channel_name, channel_icon, platform, subscriber_count, rank):
    colors = RANK_COLORS[rank]
    channel_name = drawable(channel_name) or "?"
    rank_text_color = TEXT if rank == "S+" else "#ffffff"
    count_label = ("フォロワー " if platform == "twitch" else "登録者 ") + format_count(subscriber_count)

    image = Image.new("RGB", (WIDTH, HEIGHT), BACKGROUND)
    dots = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    dot_draw = ImageDraw.Draw(dots)
    for i in range(70):
        x = (i * 173) % WIDTH
        y = (i * 97 + (i // 7) * 41) % HEIGHT
        r = 10 + (i * 7) % 14
        color = (255, 138, 30, 45) if i % 2 else (31, 174, 122, 45)
        dot_draw.ellipse((x - r, y - r, x + r, y + r), fill=color)
    image.paste(dots, (0, 0), dots)
    draw = ImageDraw.Draw(image)

    card_w, card_h = 520, 500
    card_x, card_y = (WIDTH - card_w) // 2, 28
    image.paste(gradient(card_w, card_h, colors), (card_x, card_y), rounded_mask(card_w, card_h, 32))
    draw.rounded_rectangle((card_x + 8, card_y + 8, card_x + card_w - 9, card_y + card_h - 9), radius=24, fill="#ffffff")

    rank_font = font(34)
    platform_text = "Twitch" if platform == "twitch" else "YouTube"
    platform_font = font(26)
    rank_w = int(draw.textlength(rank, font=rank_font)) + 34
    platform_w = int(draw.textlength(platform_text, font=platform_font)) + 26
    pills_x = card_x + (card_w - rank_w - 12 - platform_w) // 2
    paste_pill(image, pills_x, card_y + 34, rank, 34, colors, rank_text_color)
    paste_pill(image, pills_x + rank_w + 12, card_y + 40, platform_text, 26, [PLATFORM_COLORS.get(platform, "#ef3d3d")] * 2)

    icon, mask = fetch_icon(channel_icon, 210)
    image.paste(icon, (card_x + (card_w - 210) // 2, card_y + 108), mask)

    name_font = font(40)
    draw.text((card_x + card_w / 2, card_y + 375), shorten(draw, channel_name, name_font, card_w - 70), font=name_font, fill=TEXT, anchor="mm")
    draw.text((card_x + card_w / 2, card_y + 432), count_label, font=font(28), fill=DIM, anchor="mm")

    draw.text((60, 70), "スプラ実況者ガチャ", font=font(30), fill=TEXT, anchor="ls")
    draw.text((WIDTH - 60, 75), "splive", font=font(40), fill="#1fae7a", anchor="rs")

    output = BytesIO()
    image.save(output, format="PNG", optimize=True)
    return output.getvalue()
