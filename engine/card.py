"""Writes a person's name on a card, for example the birthday card. Where it goes on the picture is in config.json."""
import base64
import io
import unicodedata
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT = Path(__file__).resolve().parent / "fonts/LibreBaskerville.ttf"
READ = lambda name: None  # gets a picture from the database, as base64. A card can have a logo on it, so it is not kept with the code
CAPITAL = 0.764  # how high a capital is, for letters of size 1
SMALL = 0.7  # a name that would need smaller letters than this gets two lines


def letters(size):
    return ImageFont.truetype(FONT, size, layout_engine=ImageFont.Layout.BASIC)  # the same result on every computer


def spell(name, font):
    """The name in capitals. Empty if the font does not have all its letters, because it would show boxes instead."""
    look = lambda text: (font.getmask(text).size, bytes(font.getmask(text)))
    unknown, found = look("\U0010ffff"), ""
    for letter in " ".join(unicodedata.normalize("NFC", name).upper().split()):
        if letter != " " and look(letter) == unknown:
            letter = "".join(c for c in unicodedata.normalize("NFKD", letter) if not unicodedata.combining(c))  # without its accent
            if not letter or any(look(c) == unknown for c in letter):
                return ""
        found += letter
    return found


def fit(name, size, width):
    """The lines the name is written on, and how large."""
    font = letters(size)
    largest = lambda lines: min(1, width / max(font.getlength(line) for line in lines))
    words = name.split(" ")
    lines = [name]
    if largest(lines) < SMALL and len(words) > 1:
        lines = max(([" ".join(words[:i]), " ".join(words[i:])] for i in range(1, len(words))), key=largest)
        return lines, size * min(largest(lines), 0.8)  # so that both fit between what is above and below
    return lines, size * largest(lines)


def with_name(card, name):
    """The card as a JPEG. card: picture (its name in the database), and x, y (the middle), size and width of the name on it."""
    picture = READ(card["picture"])
    if not picture:
        raise FileNotFoundError(f"The picture of the card is not in the database ({card['picture']}).")
    image = Image.open(io.BytesIO(base64.b64decode(picture))).convert("RGB")
    name = spell(name, letters(card["size"]))
    if name:
        lines, size = fit(name, card["size"], card["width"])
        step, font, draw = size * 1.35, letters(size), ImageDraw.Draw(image)
        for i, line in enumerate(lines):
            draw.text((card["x"], card["y"] + size * CAPITAL / 2 + step * (i - (len(lines) - 1) / 2)), line, font=font, fill="black", anchor="ms")
    result = io.BytesIO()
    image.save(result, "JPEG", quality=90, subsampling=0)
    return result.getvalue()
