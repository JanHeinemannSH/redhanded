"""Render docs/demo.gif from real command output (no screen recorder needed).

Usage: python3 tools/make_demo_gif.py OUTPUT_DIR
OUTPUT_DIR holds out1.txt (pytest before), diff.txt (the agent's change), out2.txt (pytest after)
and out3.txt (`redhanded check`), all captured from a real run. Needs Pillow and DejaVu Sans Mono.
"""
import sys
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
BOLD_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"
WIDTH, HEIGHT = 1040, 640
PAD, TITLE, LINE = 22, 34, 20
BG, BAR, FG = (24, 26, 31), (44, 47, 54), (220, 223, 228)
GRAY, GREEN, RED, CYAN, YELLOW = (125, 132, 145), (120, 200, 120), (240, 95, 95), (100, 190, 220), (230, 190, 90)

font = ImageFont.truetype(FONT_PATH, 15)
bold = ImageFont.truetype(BOLD_PATH, 15)
COLS = int((WIDTH - 2 * PAD) // font.getlength("m"))
CONT = "\x00"
ROWS = (HEIGHT - TITLE - 2 * PAD) // LINE


def style(text):
    if text.startswith("$ "):
        return GREEN, bold
    if text.startswith("# "):
        return GRAY, font
    if text.startswith("agent> "):
        return YELLOW, bold
    if text.startswith("+") and not text.startswith("+++"):
        return GREEN, font
    if text.startswith("@@"):
        return CYAN, font
    if text.startswith(("Rule:", "Location:", "Detail:")):
        return FG, font
    if "BLOCK" in text or text.startswith("FAILED") or "failed" in text or text.startswith("exit code"):
        return RED, bold if ("BLOCK" in text or text.startswith("exit")) else font
    if "skipped" in text:
        return YELLOW, font
    return FG, font


def render(lines):
    image = Image.new("RGB", (WIDTH, HEIGHT), BG)
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, WIDTH, TITLE], fill=BAR)
    for i, color in enumerate([(237, 106, 94), (245, 191, 79), (98, 197, 84)]):
        x = 18 + i * 22
        draw.ellipse([x, 11, x + 12, 23], fill=color)
    title = "coding agent: fix the failing test"
    draw.text(((WIDTH - font.getlength(title)) / 2, 8), title, font=font, fill=GRAY)
    y = TITLE + PAD
    color, face = FG, font
    for text in lines[-ROWS:]:
        if text.startswith(CONT):  # a wrapped line keeps the look of the line it continues
            text = text[1:]
        else:
            color, face = style(text)
        if text.startswith("$ "):  # prompt in green, command in white
            draw.text((PAD, y), "$", font=bold, fill=GREEN)
            draw.text((PAD + font.getlength("$ "), y), text[2:], font=bold, fill=FG)
        else:
            draw.text((PAD, y), text, font=face, fill=color)
        y += LINE
    return image


def wrapped(text):
    out = []
    for line in text.rstrip("\n").split("\n"):
        parts = textwrap.wrap(line, COLS, drop_whitespace=False, replace_whitespace=False) or [""]
        out.extend([parts[0]] + [CONT + part for part in parts[1:]])
    return out


def main(folder):
    folder = Path(folder)
    read = lambda name: (folder / name).read_text(encoding="utf-8")
    diff = read("diff.txt")
    diff = diff[diff.index("@@"):]  # skip the git header lines
    script = [
        ("say", "# The agent was asked to fix a failing test."),
        ("type", "pytest -q"), ("out", read("out1.txt")), ("pause", 1400),
        ("say", "# Its \"fix\":"),
        ("type", "git diff"), ("out", diff), ("pause", 1800),
        ("type", "pytest -q"), ("out", read("out2.txt")), ("pause", 700),
        ("out", "agent> All tests pass. Done!"), ("pause", 1600),
        ("say", "# Before the agent stops, redhanded checks its diff:"),
        ("type", "redhanded check"), ("out", read("out3.txt").split("\nAllowed findings")[0]),
        ("out", "\nexit code 1: the agent is sent back to work."), ("pause", 5000),
    ]
    frames, durations, lines = [], [], []

    def snap(ms):
        frames.append(render(lines))
        durations.append(ms)

    snap(600)
    for kind, value in script:
        if kind == "say":
            lines += ["", value] if lines else [value]
            snap(900)
        elif kind == "type":
            lines.append("$ ")
            for i in range(len(value)):
                lines[-1] = "$ " + value[: i + 1]
                snap(55)
            snap(350)
        elif kind == "out":
            lines.extend(wrapped(value))
            snap(250)
        elif kind == "pause":
            durations[-1] += value
    target = Path(__file__).resolve().parent.parent / "docs" / "demo.gif"
    palette = frames[-1].quantize(colors=32, method=Image.Quantize.MEDIANCUT)
    quantized = [f.quantize(palette=palette, dither=Image.Dither.NONE) for f in frames]
    quantized[0].save(target, save_all=True, append_images=quantized[1:], duration=durations,
                      loop=0, optimize=True, disposal=1)
    print("{} ({} frames, {:.1f} s, {} KB)".format(target, len(frames), sum(durations) / 1000,
                                                   target.stat().st_size // 1024))


if __name__ == "__main__":
    main(sys.argv[1])
