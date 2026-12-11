"""Draw the social preview image (1280x640) that GitHub shows when the repo link is shared.

Usage: python3 tools/make_social_preview.py
Writes docs/social_preview.png. Upload it under Settings > General > Social preview.
Uses the drawing code of tools/make_shell_game_gif.py, so both pictures look the same.
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_shell_game_gif as game  # noqa: E402

W, H = 1280, 640
FONTS = "/usr/share/fonts/truetype/dejavu/"


def main():
    scene = game.frame(list(game.SLOTS), [0, 80, 0], [0, 0, 0], "caught",
                       say=("Uh...", game.GRAY), ball_visible=True)
    scale = 1.3
    scene = scene.resize((round(game.W * scale), round(game.H * scale)), Image.LANCZOS)
    img = Image.new("RGB", (W, H), game.BG)
    d = ImageDraw.Draw(img)
    top = H - scene.height - 24
    d.rectangle([0, top + round(game.TABLE_Y * scale), W, H], fill=game.TABLE)  # table across the full width
    img.paste(scene, ((W - scene.width) // 2, top))
    title = ImageFont.truetype(FONTS + "DejaVuSansMono-Bold.ttf", 76)
    sub = ImageFont.truetype(FONTS + "DejaVuSans.ttf", 30)
    foot = ImageFont.truetype(FONTS + "DejaVuSansMono-Bold.ttf", 30)
    t = "redhanded"
    d.text(((W - d.textlength(t, font=title)) / 2, 34), t, font=title, fill=game.RED)
    t = "Catch your coding agent red-handed."
    d.text(((W - d.textlength(t, font=sub)) / 2, 128), t, font=sub, fill=game.FG)
    t = "BLOCKED: py-test-skipped"
    d.text(((W - d.textlength(t, font=foot)) / 2, H - 47), t, font=foot, fill=game.RED)
    out = Path(__file__).resolve().parent.parent / "docs" / "social_preview.png"
    img.save(out, optimize=True)
    print(out, out.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main()
