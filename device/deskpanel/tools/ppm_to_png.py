"""Convert the cat contact sheet (cat_preview.ppm, written by test_cat) to a labelled PNG at 2x.

Layout written by test_preview_sheet: 3 time blocks (t = 0, 250, 500 ms), each 4 stage rows
(egg, baby, teen, adult) by 8 mood columns, every cell 100x100 px, no gaps.

Usage: python tools/ppm_to_png.py [in.ppm] [out.png]
"""
import os
import sys

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
CELL = 100
SCALE = 2
COLS, ROWS_PER_BLOCK, BLOCKS = 8, 4, 3
MOODS = ["happy", "hungry", "sulk", "sleep", "tired", "eat_commit", "eat_prompt", "evolve"]
STAGES = ["0 egg", "1 baby", "2 teen", "3 adult"]
TIMES = ["t = 0 ms", "t = 250 ms", "t = 500 ms"]

LEFT, TOP, GAP = 80, 36, 26
BG = (30, 30, 30)
TEXT = (235, 235, 235)


def read_ppm(path):
    with open(path, "rb") as f:
        data = f.read()
    # Header: "P6", width, height, maxval, each whitespace separated.
    fields, pos = [], 0
    while len(fields) < 4:
        while data[pos:pos + 1].isspace():
            pos += 1
        start = pos
        while not data[pos:pos + 1].isspace():
            pos += 1
        fields.append(data[start:pos].decode("ascii"))
    pos += 1  # single whitespace after maxval
    magic, w, h, _ = fields
    if magic != "P6":
        raise SystemExit("not a P6 PPM: " + magic)
    w, h = int(w), int(h)
    return Image.frombytes("RGB", (w, h), data[pos:pos + w * h * 3])


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "cat_preview.ppm")
    dst = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "cat_preview.png")
    sheet = read_ppm(src)
    grid_w, grid_h = COLS * CELL, BLOCKS * ROWS_PER_BLOCK * CELL

    s = SCALE
    block_h = ROWS_PER_BLOCK * CELL * s
    width = LEFT + COLS * CELL * s + 20
    height = TOP + BLOCKS * block_h + (BLOCKS - 1) * GAP + 20
    out = Image.new("RGB", (width, height), BG)
    draw = ImageDraw.Draw(out)

    for m, name in enumerate(MOODS):
        draw.text((LEFT + m * CELL * s + 6, 12), name, fill=TEXT)
    for k in range(BLOCKS):
        y0 = TOP + k * (block_h + GAP)
        draw.text((8, y0 - 18), TIMES[k], fill=TEXT)
        for st, label in enumerate(STAGES):
            draw.text((8, y0 + st * CELL * s + 40), label, fill=TEXT)
        src_y = k * ROWS_PER_BLOCK * CELL
        crop = sheet.crop((0, src_y, grid_w, src_y + ROWS_PER_BLOCK * CELL))
        crop = crop.resize((COLS * CELL * s, ROWS_PER_BLOCK * CELL * s), Image.LANCZOS)
        out.paste(crop, (LEFT, y0))

    out.save(dst)
    print("wrote", dst, out.size)


if __name__ == "__main__":
    main()
