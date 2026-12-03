"""Renders the Wrapped stats on top of the PNG templates."""
import base64
import io
import logging
import os
import unicodedata
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

log = logging.getLogger(__name__)

TEMPLATE_DIR = os.path.join("assets", "wrapped_cat", "input")
FONT_PATH = os.path.join(
    "assets", "fonts", "Montserrat_Arabic_Regular", "Montserrat_Arabic_Regular.ttf"
)
TEXT_COLOR = "black"
SIDE_MARGIN = 40      # px kept free at the image edges
MIN_FONT_SIZE = 24    # text shrinks down to this size, then gets an ellipsis
JPEG_QUALITY = 88

# pos = (x, y) of the text's top. align "center" centres the text on x;
# align "left" starts it at x. Values are for the 1080×1920 templates.
L, C = "left", "center"
TEMPLATES = {
    "year_overall_cat": {
        "activities_last_year": {"pos": (720, 860), "size": 48, "align": L},
        "total_elevation_m": {"pos": (800, 1045), "size": 48, "align": L},
        "dominant_sport": {"pos": (825, 1230), "size": 48, "align": L},
        "total_time_minutes": {"pos": (720, 1410), "size": 48, "align": L},
        "total_distance_km": {"pos": (515, 1600), "size": 48, "align": L},
    },
    "liked_activity_cat": {
        # Up to 2 lines, so it starts higher than the old single-line position.
        "activity_name": {"pos": (540, 1230), "size": 50, "align": C, "max_lines": 2, "min_size": 36},
        "activity_kudos": {"pos": (540, 1390), "size": 85, "align": C},
    },
    "random_data_cat": {
        "photo_count": {"pos": (730, 882), "size": 44, "align": L},
        "kudos_count": {"pos": (680, 1035), "size": 44, "align": L},
        "comment_count": {"pos": (810, 1180), "size": 44, "align": L},
        "train_time": {"pos": (600, 1333), "size": 44, "align": L},
        "total_mates": {"pos": (735, 1485), "size": 44, "align": L},
        "social_ratio": {"pos": (440, 1637), "size": 44, "align": L},
    },
    "total_elevation_cat": {
        "total_elevation_m": {"pos": (540, 1225), "size": 60, "align": C},
        "everest_count": {"pos": (540, 1625), "size": 60, "align": C},
    },
    "total_km_cat": {
        "total_distance_km": {"pos": (540, 1065), "size": 60, "align": C},
        "distance_comp": {"pos": (540, 1540), "size": 60, "align": C},
    },
    "total_time_cat": {
        "total_time_minutes": {"pos": (540, 1270), "size": 60, "align": C},
        "total_time_days": {"pos": (540, 1580), "size": 60, "align": C},
    },
    "total_pr_cat": {
        "total_pr": {"pos": (540, 1040), "size": 80, "align": C},
    },
    "total_watts_cat": {
        "total_kWh": {"pos": (540, 920), "size": 60, "align": C},
        "total_house_power": {"pos": (540, 1350), "size": 60, "align": C},
    },
    "multi_sport_cat": {
        "total_sports": {"pos": (540, 850), "size": 80, "align": C},
        "main_sport": {"pos": (350, 1260), "size": 60, "align": L},
        "secondary_sport": {"pos": (350, 1360), "size": 60, "align": L},
        "third_sport": {"pos": (350, 1460), "size": 60, "align": L},
    },
}


def _podium(stats: dict, position: str) -> str:
    data = stats["sport_podium"].get(position) or {}
    return f'{data["sport"]} ({data["count"]})' if data.get("sport") else ""


FIELD_MAPPING = {
    "activities_last_year": lambda s: s["activities_last_year"],
    "total_distance_km": lambda s: s["total_distance_km"],
    "total_time_minutes": lambda s: s["total_time_minutes"],
    "total_time_days": lambda s: s["total_time_days"],
    "total_elevation_m": lambda s: s["total_elevation_m"],
    "dominant_sport": lambda s: s["dominant_sport"] or "-",
    "distance_comp": lambda s: s["distance_comparasion"],
    "everest_count": lambda s: s["everest_equivalent"],
    "total_kWh": lambda s: s["total_energy_kwh"],
    "total_house_power": lambda s: s["house_power_days"],
    "activity_name": lambda s: s["most_kudos_activity"]["name"] or "",
    "activity_kudos": lambda s: str(s["most_kudos_activity"]["kudos"]),
    "photo_count": lambda s: str(s["total_photos"]),
    "kudos_count": lambda s: str(s["total_kudos"]),
    "comment_count": lambda s: str(s["total_comments"]),
    "train_time": lambda s: s["train_time"],
    "total_mates": lambda s: str(s["total_mates"]),
    "social_ratio": lambda s: s["social_ratio"],
    "total_pr": lambda s: str(s["total_prs"]),
    "total_sports": lambda s: str(s["sports_practiced"]),
    "main_sport": lambda s: _podium(s, "first"),
    "secondary_sport": lambda s: _podium(s, "second"),
    "third_sport": lambda s: _podium(s, "third"),
}


@lru_cache(maxsize=None)
def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_PATH, size)


@lru_cache(maxsize=None)
def _template(name: str) -> Image.Image:
    with Image.open(os.path.join(TEMPLATE_DIR, f"{name}.png")) as im:
        return im.convert("RGB")


def _drawable(text: str) -> str:
    """Drop emoji / symbols the template font has no glyph for (they render as boxes)."""
    cleaned = "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("So", "Cs", "Co", "Cn") and ch not in "‍️"
    )
    return " ".join(cleaned.split())


def _wrap(draw, text: str, font, max_width: int) -> list:
    lines, current = [], ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if current and draw.textlength(candidate, font=font) > max_width:
            lines.append(current)
            current = word
        else:
            current = candidate
    return lines + [current] if current else lines


def _ellipsize(draw, text: str, font, max_width: int) -> str:
    if draw.textlength(text, font=font) <= max_width:
        return text
    while text and draw.textlength(text + "…", font=font) > max_width:
        text = text[:-1]
    return text.rstrip() + "…"


def _fit_text(draw, text: str, size: int, max_width: int, max_lines: int, min_size: int):
    """Largest font (down to min_size) at which the text fits in max_lines lines;
    if it never fits, the last line is cut with '…'."""
    while True:
        font = _font(size)
        lines = _wrap(draw, text, font, max_width) if max_lines > 1 else [text]
        if len(lines) <= max_lines and all(draw.textlength(l, font=font) <= max_width for l in lines):
            return lines, font
        if size <= min_size:
            kept = lines[:max_lines]
            if len(lines) > max_lines:
                kept[-1] += " " + " ".join(lines[max_lines:])
            return [_ellipsize(draw, l, font, max_width) for l in kept], font
        size -= 2


def render_image(name: str, stats: dict) -> bytes:
    img = _template(name).copy()
    draw = ImageDraw.Draw(img)
    width = img.width

    for field, cfg in TEMPLATES[name].items():
        text = _drawable(str(FIELD_MAPPING[field](stats) or ""))
        if not text:
            continue
        x, y = cfg["pos"]
        if cfg["align"] == C:
            max_width = 2 * min(x, width - x) - 2 * SIDE_MARGIN
            anchor = "ma"  # horizontally centred, top-aligned like the default
        else:
            max_width = width - x - SIDE_MARGIN
            anchor = "la"
        lines, font = _fit_text(
            draw, text, cfg["size"], max_width,
            cfg.get("max_lines", 1), cfg.get("min_size", MIN_FONT_SIZE),
        )
        for i, line in enumerate(lines):
            draw.text((x, y + i * int(font.size * 1.2)), line, fill=TEXT_COLOR, font=font, anchor=anchor)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    return buf.getvalue()


def generate_wrapped_images_base64(stats: dict) -> list:
    """[{"name": "total_km_cat.jpg", "data": "<base64 jpeg>"}, ...]"""
    return [
        {"name": f"{name}.jpg", "data": base64.b64encode(render_image(name, stats)).decode()}
        for name in TEMPLATES
    ]
