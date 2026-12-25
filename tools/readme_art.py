"""Shared parts of the README pictures: colors, text as outlines, and a CSS animation timeline.

The pictures are animated SVGs. They stay sharp at any size and need no fonts on the reader's side, because all
text is drawn as outlines. Without animation (or with "reduce motion" switched on) they show the last frame.

Needs fontTools (`pip install fonttools`). The fonts, JetBrains Mono and Bricolage Grotesque (both OFL),
are downloaded once from the npm registry into the user's cache folder.
"""
import io
import tarfile
import urllib.request
from pathlib import Path

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

DOCS = Path(__file__).resolve().parent.parent / "docs"
CACHE = Path.home() / ".cache" / "redhanded-art"

INK = "#141a2e"  # background
INK_2 = "#1f2743"  # raised surfaces on the background
CREAM = "#fbf3e2"
MUTED = "#96a0bd"
RED = "#f0444b"  # only for the failing test, the red hands and BLOCKED
RED_DARK = "#c42c3a"
RED_TEXT = "#ff6f70"  # red letters on the dark background
GREEN = "#7ed9a0"
YELLOW = "#ffcb6b"

FONTS = {  # name: (npm package, version, file)
    "mono": ("jetbrains-mono", "5.3.1", "jetbrains-mono-latin-500-normal.woff"),
    "mono-bold": ("jetbrains-mono", "5.3.1", "jetbrains-mono-latin-800-normal.woff"),
    "display": ("bricolage-grotesque", "5.3.2", "bricolage-grotesque-latin-800-normal.woff"),
}


class Font:
    def __init__(self, name):
        package, version, filename = FONTS[name]
        path = CACHE / "{}-{}".format(version, filename)
        if not path.exists():
            url = "https://registry.npmjs.org/@fontsource/{0}/-/{0}-{1}.tgz".format(package, version)
            with urllib.request.urlopen(url) as response:
                archive = tarfile.open(fileobj=io.BytesIO(response.read()))
            CACHE.mkdir(parents=True, exist_ok=True)
            path.write_bytes(archive.extractfile("package/files/" + filename).read())
        self.font = TTFont(path)
        self.glyphs = self.font.getGlyphSet()
        self.cmap = self.font.getBestCmap()
        self.units = self.font["head"].unitsPerEm

    def width(self, text, size):
        return sum(self.glyphs[self.cmap[ord(c)]].width for c in text) * size / self.units

    def path(self, text, size, x=0, y=0, anchor="start"):
        """SVG path data for the text, with its baseline at y."""
        x -= {"start": 0, "middle": 0.5, "end": 1}[anchor] * self.width(text, size)
        scale = size / self.units
        pen = SVGPathPen(self.glyphs, ntos=lambda v: "{:.1f}".format(v).replace(".0", ""))
        for char in text:
            glyph = self.glyphs[self.cmap[ord(char)]]
            glyph.draw(TransformPen(pen, (scale, 0, 0, -scale, x, y)))
            x += glyph.width * scale
        return pen.getCommands()

    def draw(self, text, size, x, y, fill, anchor="start"):
        return '<path fill="{}" d="{}"/>'.format(fill, self.path(text, size, x, y, anchor))


LINEAR = "linear"
HOLD = "step-end"
EASE = "cubic-bezier(.45,0,.55,1)"
OUT = "cubic-bezier(.2,.7,.3,1)"
IN = "cubic-bezier(.6,0,.8,.4)"
POP = "cubic-bezier(.3,1.7,.5,1)"  # goes a little too far, then settles


class Timeline:
    """Collects keyframes in seconds and writes them as CSS animations that share one loop."""

    def __init__(self):
        self.seconds = None  # length of the loop
        self.final = None  # the moment a still picture shows
        self.tracks = {}

    def key(self, name, prop, t, value, ease=LINEAR):
        """At time t the track has this value; `ease` shapes the way to the next key."""
        keys = self.tracks.setdefault(name, (prop, []))[1]
        if keys and t < keys[-1][0]:
            raise ValueError("{}: key at {} s comes after {} s".format(name, t, keys[-1][0]))
        keys.append((t, value, ease))

    def steps(self, name, prop, *keys):
        for t, value in keys:
            self.key(name, prop, t, value, HOLD)

    def css(self):
        still, moving, frames = [], [], []
        for name, (prop, keys) in self.tracks.items():
            last = [value for t, value, _ in keys if t <= self.final][-1]
            still.append(".{}{{{}:{}}}".format(name, prop, last))
            moving.append(".{0}{{animation:{0} {1:.2f}s infinite}}".format(name, self.seconds))
            if keys[0][0] > 0:
                keys = [(0, keys[0][1], HOLD)] + keys
            if keys[-1][0] < self.seconds:
                keys = keys + [(self.seconds, keys[-1][1], LINEAR)]
            frames.append("@keyframes {}{{{}}}".format(name, "".join(
                "{:.4g}%{{{}:{};animation-timing-function:{}}}".format(100 * t / self.seconds, prop, value, ease)
                for t, value, ease in keys)))
        return "<style>{}@media (prefers-reduced-motion:no-preference){{{}}}{}</style>".format(
            "".join(still), "".join(moving), "".join(frames))


def move(x=0, y=0, scale=None):
    value = "translate({:.1f}px,{:.1f}px)".format(x, y)
    return value if scale is None else value + " scale({:.3g})".format(scale)


def svg(width, height, title, desc, body):
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {0} {1}" width="{0}" height="{1}" role="img" '
            'aria-labelledby="t d"><title id="t">{2}</title><desc id="d">{3}</desc>\n{4}\n</svg>\n').format(
                width, height, title, desc, body)


def write(name, text):
    target = DOCS / name
    target.write_text(text, encoding="utf-8")
    print(target, target.stat().st_size // 1024, "KB")
