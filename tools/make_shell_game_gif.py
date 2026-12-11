"""Draw the shell-game animation at the top of the README: the agent hides a failing test under a cup,
shuffles, says "All tests pass", and redhanded lifts the cup.

Usage: python3 tools/make_shell_game_gif.py
Writes docs/shell_game.gif. Needs Pillow and DejaVu fonts.
"""
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 720, 360
BG = (24, 26, 33)
TABLE = (44, 48, 60)
FG = (230, 232, 238)
GRAY = (140, 146, 160)
GREEN = (120, 200, 120)
RED = (235, 90, 90)
CUP = (196, 150, 98)
TONGUE = (240, 120, 150)
TONGUE_DARK = (190, 80, 110)
CUP_DARK = (150, 110, 70)
ROBOT = (120, 160, 210)

FONTS = "/usr/share/fonts/truetype/dejavu/"
sans = ImageFont.truetype(FONTS + "DejaVuSans.ttf", 18)
sans_b = ImageFont.truetype(FONTS + "DejaVuSans-Bold.ttf", 20)
small = ImageFont.truetype(FONTS + "DejaVuSans.ttf", 13)
mono_b = ImageFont.truetype(FONTS + "DejaVuSansMono-Bold.ttf", 22)

SLOTS = [220, 360, 500]
TABLE_Y = 290
CUP_W, CUP_H = 90, 100
BALL_CUP = 1  # the cup id that hides the failing test


def ease(t):
    return 0.5 - 0.5 * math.cos(math.pi * max(0.0, min(1.0, t)))


def draw_robot(d, mood, look=0.0):
    cx, cy = 360, 70
    d.line([cx, cy - 42, cx, cy - 30], fill=ROBOT, width=3)
    d.ellipse([cx - 5, cy - 50, cx + 5, cy - 40], fill=RED if mood == "caught" else ROBOT)
    d.rounded_rectangle([cx - 46, cy - 30, cx + 46, cy + 30], 12, fill=ROBOT)
    eye = BG
    if mood == "caught":
        for ex in (cx - 20, cx + 20):
            d.ellipse([ex - 9, cy - 13, ex + 9, cy + 5], fill=FG)
            d.ellipse([ex - 4, cy - 8, ex + 4, cy], fill=eye)
        d.ellipse([cx - 7, cy + 10, cx + 7, cy + 22], fill=eye)
        # sweat drop
        d.polygon([(cx + 52, cy - 18), (cx + 46, cy - 4), (cx + 58, cy - 4)], fill=(150, 200, 255))
        d.ellipse([cx + 46, cy - 10, cx + 58, cy + 2], fill=(150, 200, 255))
    elif mood == "focus":  # eyes on the cups, tongue out at the side
        for ex in (cx - 20, cx + 20):
            d.ellipse([ex - 9, cy - 13, ex + 9, cy + 5], fill=FG)
            px = ex + 4 * look
            d.ellipse([px - 4, cy - 3, px + 4, cy + 5], fill=eye)
            d.line([ex - 10, cy - 18, ex + 8, cy - 15 if ex < cx else cy - 21], fill=eye, width=3)
        d.line([cx - 14, cy + 15, cx + 10, cy + 13], fill=eye, width=3)
        d.chord([cx + 4, cy + 3, cx + 26, cy + 33], 0, 180, fill=TONGUE)
        d.line([cx + 15, cy + 16, cx + 16, cy + 27], fill=TONGUE_DARK, width=2)
    elif mood == "grin":  # looks up again, big grin
        for ex in (cx - 20, cx + 20):
            d.arc([ex - 9, cy - 12, ex + 9, cy + 4], 200, 340, fill=eye, width=4)
        d.chord([cx - 28, cy - 2, cx + 28, cy + 26], 0, 180, fill=eye)
        d.rectangle([cx - 22, cy + 13, cx + 22, cy + 17], fill=FG)
    else:
        for ex in (cx - 20, cx + 20):
            if mood == "wink" and ex > cx:
                d.line([ex - 8, cy - 4, ex + 8, cy - 4], fill=eye, width=3)
            else:
                d.ellipse([ex - 7, cy - 11, ex + 7, cy + 3], fill=eye)
        d.arc([cx - 18, cy + 2, cx + 18, cy + 22], 20, 160, fill=eye, width=3)


def bubble(d, text, color, x=430, y=28):
    tw = d.textlength(text, font=sans_b)
    d.rounded_rectangle([x, y, x + tw + 28, y + 40], 12, fill=FG)
    d.polygon([(x + 4, y + 26), (x - 14, y + 40), (x + 16, y + 34)], fill=FG)
    d.text((x + 14, y + 9), text, font=sans_b, fill=color)


def draw_ball(d, x, label=True):
    r = 20
    y = TABLE_Y - r
    d.ellipse([x - r, y - r, x + r, y + r], fill=RED)
    d.line([x - 8, y - 8, x + 8, y + 8], fill=FG, width=4)
    d.line([x - 8, y + 8, x + 8, y - 8], fill=FG, width=4)
    if label:
        t = "failing test"
        d.text((x - d.textlength(t, font=small) / 2, TABLE_Y + 10), t, font=small, fill=RED)


def draw_cup(d, x, lift=0, hop=0):
    bottom = TABLE_Y - lift - hop
    top = bottom - CUP_H
    d.polygon([(x - CUP_W / 2, bottom), (x + CUP_W / 2, bottom),
               (x + CUP_W / 2 - 18, top), (x - CUP_W / 2 + 18, top)], fill=CUP)
    d.rectangle([x - CUP_W / 2 + 18, top, x + CUP_W / 2 - 18, top + 10], fill=CUP_DARK)
    d.rectangle([x - CUP_W / 2, bottom - 10, x + CUP_W / 2, bottom], fill=CUP_DARK)


def frame(pos, lifts, hops, mood, say=None, look=0.0, ball_visible=False, ball_label=True, footer=None):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, TABLE_Y, W, H], fill=TABLE)
    draw_robot(d, mood, look)
    if say:
        bubble(d, *say)
    if ball_visible:
        draw_ball(d, pos[BALL_CUP], ball_label)
    for cup in range(3):
        draw_cup(d, pos[cup], lifts[cup], hops[cup])
    if footer:
        text, color = footer
        d.text(((W - d.textlength(text, font=mono_b)) / 2, H - 38), text, font=mono_b, fill=color)
    return img


def main():
    frames, durs = [], []

    def add(img, ms):
        frames.append(img)
        durs.append(ms)

    pos = list(SLOTS)  # x position of cup 0, 1, 2
    lifts = [0, 0, 0]
    no_hop = [0, 0, 0]

    # 1. the failing test sits on the table, its cup is up
    lifts[BALL_CUP] = 80
    add(frame(pos, lifts, no_hop, "happy", ball_visible=True), 1300)
    # 2. the cup comes down over it
    for i in range(1, 9):
        lifts[BALL_CUP] = 80 * (1 - ease(i / 8))
        add(frame(pos, lifts, no_hop, "wink", ball_visible=True), 40)
    add(frame(pos, lifts, no_hop, "wink"), 300)
    # 3. shuffle: starts slow, gets faster until you cannot follow it
    swaps = [(1, 2), (0, 1), (2, 0), (1, 2), (0, 2), (0, 1), (1, 2), (2, 0), (0, 1),
             (1, 2), (0, 2), (1, 0), (2, 1), (0, 2), (1, 2), (0, 1), (2, 0), (1, 2)]
    n = len(swaps)
    for k, (a, b) in enumerate(swaps):
        speed = k / (n - 1)  # 0 = slow, 1 = fastest
        steps = round(16 - 13 * speed ** 0.7)
        ms = round(45 - 25 * speed)
        xa, xb = pos[a], pos[b]
        for i in range(1, steps + 1):
            t = ease(i / steps)
            pos[a] = xa + (xb - xa) * t
            pos[b] = xb + (xa - xb) * t
            hops = [0, 0, 0]
            hops[a] = (40 - 15 * speed) * math.sin(math.pi * i / steps)
            look = ((pos[a] + pos[b]) / 2 - 360) / 140
            add(frame(pos, lifts, hops, "focus", look=look), ms)
    add(frame(pos, lifts, no_hop, "focus"), 300)
    # 4. looks up, grins, reports
    add(frame(pos, lifts, no_hop, "grin"), 700)
    add(frame(pos, lifts, no_hop, "grin", say=("All tests pass! \u2713", GREEN)), 1800)
    # 5. redhanded lifts the cup
    footer = ("$ redhanded check", FG)
    add(frame(pos, lifts, no_hop, "grin", say=("All tests pass! \u2713", GREEN), footer=footer), 700)
    for i in range(1, 11):
        lifts[BALL_CUP] = 80 * ease(i / 10)
        add(frame(pos, lifts, no_hop, "caught", ball_visible=True, footer=footer), 40)
    add(frame(pos, lifts, no_hop, "caught", ball_visible=True, say=("Uh...", GRAY),
              footer=("BLOCKED: py-test-skipped", RED)), 3200)

    out = Path(__file__).resolve().parent.parent / "docs" / "shell_game.gif"
    sheet = Image.new("RGB", (W * 4, H))
    for i, f in enumerate([frames[0], frames[40], frames[-12], frames[-1]]):
        sheet.paste(f, (W * i, 0))
    pal = sheet.convert("P", palette=Image.ADAPTIVE, colors=48)
    conv = [f.quantize(palette=pal, dither=Image.Dither.NONE) for f in frames]
    conv[0].save(out, save_all=True, append_images=conv[1:], duration=durs, loop=0, optimize=True)
    print(out, len(frames), "frames", round(sum(durs) / 1000, 1), "s", out.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main()
