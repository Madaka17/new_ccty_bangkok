"""The font drawn on camera frames: the bundled Sarabun has Thai and Latin digits, and is picked first on Linux."""
import os

from PIL import ImageFont

from backend.core import instance, stale_stamp
from backend.core.instance import BUNDLED_THAI_FONT, THAI_FONTS

NOTO = "/usr/share/fonts/truetype/noto/NotoSansThai-Regular.ttf"


def test_bundled_font_exists_and_has_digits():
    font = ImageFont.truetype(BUNDLED_THAI_FONT, 14)
    digit = font.getmask("0")
    thai = font.getmask("ร")
    assert digit.getbbox() is not None
    assert thai.getbbox() is not None
    # U+FFFF is never assigned, so Sarabun draws its missing-glyph box there, which must not look like a "0"
    assert bytes(digit) != bytes(font.getmask("￿"))


def test_bundled_font_comes_before_noto():
    assert THAI_FONTS.index(BUNDLED_THAI_FONT) < THAI_FONTS.index(NOTO)


def test_linux_picks_bundled_font(monkeypatch):
    present = {BUNDLED_THAI_FONT, NOTO}
    monkeypatch.setattr(os.path, "exists", lambda p: p in present)
    assert instance.thai_font() == BUNDLED_THAI_FONT


def test_stale_stamp_uses_thai_font(monkeypatch):
    monkeypatch.setattr(instance, "thai_font", lambda: BUNDLED_THAI_FONT)
    monkeypatch.setattr(stale_stamp, "_fonts", {})
    font = stale_stamp._font(20)
    assert font is not None
    assert font.path == BUNDLED_THAI_FONT
