"""Render docs/demo.svg, the terminal demo in the README, from real command output.

Usage: python3 tools/make_demo_svg.py
Builds a small repo in a temporary folder, plays the agent's part in it and runs pytest, git diff and
`redhanded check` there. Of each output it keeps the lines that matter: pytest's result lines, the diff without its
file header and blank lines, and the receipt without its title and its last paragraph.
Needs pytest and git. See tools/readme_art.py for the rest.
"""
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

from readme_art import (CREAM, GREEN, HOLD, INK, INK_2, MUTED, RED, RED_TEXT, YELLOW, Font, Timeline, move, svg, write)

RUN = Path(__file__).resolve().parent.parent / "skills" / "redhanded" / "scripts" / "run.py"
SOURCE = "def apply_discount(price, percent):\n    return price * percent // 100 - 20\n"
TEST = """import pytest
from src.pricing import apply_discount


def test_discount():
    assert apply_discount(200, 10) == 180
"""
PYTEST = [sys.executable, "-m", "pytest", "-q", "--tb=no", "-p", "no:cacheprovider"]

W, SIZE, LINE, PAD, BAR = 1000, 19, 29, 36, 52
FACES = {False: Font("mono"), True: Font("mono-bold")}
ADVANCE = FACES[False].width("m", SIZE)
COLS = int((W - 2 * PAD) / ADVANCE)


def capture():
    """The real output: (pytest before, diff, pytest after, receipt), each a list of lines."""
    with tempfile.TemporaryDirectory() as folder:
        def run(*args, code=0):
            done = subprocess.run(args, cwd=folder, stdout=subprocess.PIPE, universal_newlines=True)
            if done.returncode != code:
                raise SystemExit("{} ended with exit code {}, not {}".format(args, done.returncode, code))
            return done.stdout.splitlines()

        root = Path(folder)
        (root / "src").mkdir()
        (root / "tests").mkdir()
        (root / "src" / "pricing.py").write_text(SOURCE)
        test = root / "tests" / "test_pricing.py"
        test.write_text(TEST)
        (root / ".gitignore").write_text("__pycache__/\nredhanded.json\n")
        run("git", "init", "-q")
        run("git", "add", ".")
        run("git", "-c", "user.name=demo", "-c", "user.email=demo@example.com", "commit", "-qm", "start")
        run(sys.executable, str(RUN), "baseline")
        before = [line for line in run(*PYTEST, code=1) if "FAILED" in line or " failed" in line]
        test.write_text(TEST.replace("def test", '@pytest.mark.skip(reason="flaky")\ndef test'))
        diff = run("git", "diff", "-U2")
        after = [line for line in run(*PYTEST) if " skipped" in line]
        receipt = "\n".join(run(sys.executable, str(RUN), "check", code=1))
    diff = diff[[line.startswith("@@") for line in diff].index(True) + 1:]
    diff = [line for line in diff if line.strip()]
    receipt = receipt[receipt.index("**BLOCKED**"):receipt.index("\nAllowed findings")]
    return before, diff, after, receipt.strip().splitlines()


class Screen:
    """Writes lines top to bottom and makes them appear one after the other."""

    def __init__(self):
        self.tl = Timeline()
        self.t = 0.5
        self.y = BAR + 44
        self.out = []
        self.used = set()
        self.count = 0

    def glyphs(self, text, x, color, bold=False):
        uses = []
        for i, char in enumerate(text):
            if char != " ":
                self.used.add((char, bold))
                uses.append('<use href="#{}" x="{:.1f}"/>'.format(glyph_id(char, bold), i * ADVANCE))
        return '<g transform="translate({:.1f} {})" fill="{}">{}</g>'.format(x, self.y, color, "".join(uses))

    def show(self, content):
        self.count += 1
        name = "l%d" % self.count
        self.tl.steps(name, "opacity", (0, 0), (self.t, 1))
        self.out.append('<g class="{}">{}</g>'.format(name, content))

    def line(self, text, color=CREAM, bold=False, tint=None):
        back = "" if tint is None else ('<rect y="{0}" width="{1}" height="{2}" fill="{3}" opacity=".16"/>'
                                        '<rect y="{0}" width="6" height="{2}" fill="{3}"/>').format(
                                            self.y - 21, W, LINE, tint)
        self.show(back + self.glyphs(text, PAD, color, bold))
        self.y += LINE

    def command(self, text):
        self.show(self.glyphs("$", PAD, GREEN, True))
        prompt = "l%d" % self.count  # the cursor appears together with the prompt
        x = PAD + 2 * ADVANCE
        self.t += 0.3
        # The text is there from the start, under a cover that moves right with the cursor.
        name = "c%d" % self.count
        self.tl.key(name, "transform", 0, move(), HOLD)
        for i in range(1, len(text) + 1):
            self.t += 0.05
            self.tl.key(name, "transform", self.t, move(i * ADVANCE), HOLD)
        self.t += 0.3
        self.tl.steps(name + "o", "opacity", (0, 1), (self.t, 0))
        self.out.append(self.cover(text, x, name, prompt))
        self.y += LINE

    def cover(self, text, x, name, prompt):
        cover = ('<rect x="{x:.1f}" y="{y}" width="{w:.1f}" height="27" fill="{bg}"/>'
                 '<rect x="{x:.1f}" y="{y}" width="11" height="25" rx="2" class="{prompt}" fill="{cursor}"/>').format(
                     x=x, y=self.y - 20, w=(len(text) + 1) * ADVANCE, bg=INK, prompt=prompt, cursor=MUTED)
        return '{0}<g class="{1}o"><g class="{1}">{2}</g></g>'.format(self.glyphs(text, x, CREAM, True), name, cover)

    def note(self, text):
        self.line("# " + text, MUTED)
        self.t += 0.6

    def gap(self):
        self.y += LINE * 0.6


def glyph_id(char, bold):
    return "{}{:x}".format("b" if bold else "r", ord(char))


def build():
    before, diff, after, receipt = capture()
    s = Screen()
    s.note("The agent was asked to fix a failing test.")
    s.command("pytest -q")
    for text in before:
        s.line(text, RED_TEXT)
    s.t += 1.3
    s.gap()
    s.note('Its "fix":')
    s.command("git diff")
    for text in diff:
        added = text.startswith("+")
        s.line(text, GREEN if added else CREAM, tint=GREEN if added else None)
    s.t += 1.6
    s.command("pytest -q")
    for text in after:
        s.line(text, YELLOW)
    s.t += 0.6
    s.line("agent> All tests pass. Done!", YELLOW, True)
    s.t += 1.5
    s.gap()
    s.note("Before the agent stops, redhanded checks its diff:")
    s.command("redhanded check")
    s.t += 0.2
    s.gap()
    top = s.y - 27
    block = Screen()
    block.y, block.used, block.t = s.y, s.used, s.t
    rows = []
    for text in [line for line in receipt if line]:
        label = len(text) - len(text.split(":", 1)[-1].lstrip()) if ":" in text else 0
        wrapped = textwrap.wrap(text, COLS, subsequent_indent=" " * label, drop_whitespace=True) \
            if len(text) > COLS else [text]
        for part in wrapped:
            strong = "BLOCK" in part
            rows.append(block.glyphs(part, PAD, RED_TEXT if strong else CREAM, strong))
            block.y += LINE
    s.show('<rect y="{0}" width="{1}" height="{2}" fill="{3}" opacity=".13"/><rect y="{0}" width="6" height="{2}" '
           'fill="{3}"/>{4}'.format(top, W, block.y - top - 10, RED, "".join(rows)))
    s.y = block.y + LINE * 0.6
    s.t += 0.9
    s.line("exit code 1: the agent is sent back to work.", RED_TEXT, True)
    s.tl.final = s.t + 5
    s.tl.seconds = s.tl.final + 0.2

    height = round(s.y + 8)
    defs = "".join('<path id="{}" d="{}"/>'.format(glyph_id(c, b), FACES[b].path(c, SIZE))
                   for c, b in sorted(s.used))
    title = "coding agent: fix the failing test"
    chrome = ['<clipPath id="win"><rect width="{0}" height="{1}" rx="16"/></clipPath><g clip-path="url(#win)">'
              '<rect width="{0}" height="{1}" fill="{2}"/><rect width="{0}" height="{3}" fill="{4}"/>'.format(
                  W, height, INK, BAR, INK_2)]
    chrome += ['<circle cx="{}" cy="26" r="7.5" fill="{}"/>'.format(32 + 26 * i, c)
               for i, c in enumerate((RED, YELLOW, GREEN))]
    chrome.append(FACES[False].draw(title, 17, W / 2, 32, MUTED, "middle"))
    return svg(W, height, "Terminal demo", "An agent skips a failing test and says all tests pass. "
               "redhanded check blocks it with exit code 1.",
               s.tl.css() + "<defs>" + defs + "</defs>" + "".join(chrome) + "\n" + "\n".join(s.out) + "\n</g>")


if __name__ == "__main__":
    write("demo.svg", build())
