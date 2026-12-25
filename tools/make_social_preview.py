"""Draw the social preview image (1280x640) that GitHub shows when the repo link is shared.

Usage: python3 tools/make_social_preview.py [CHROMIUM]
Writes docs/social_preview.png. Upload it under Settings > General > Social preview.
Uses the drawing code of tools/make_shell_game_svg.py, so both pictures look the same. A Chromium or Chrome program
turns the drawing into a PNG; the default is `chromium` on the PATH.
"""
import subprocess
import sys
import tempfile
from pathlib import Path

import make_shell_game_svg as game
from readme_art import CREAM, DOCS, INK, RED, RED_TEXT, Font, svg

W, H = 1280, 640


def build():
    display, mono = Font("display"), Font("mono-bold")
    x = 880  # center of the robot
    faces, lamp = game.face("caught"), '<circle cy="-98" r="12" fill="{}"/>'.format(RED)
    parts = [game.DEFS, '<rect width="{}" height="{}" fill="url(#glow)"/>'.format(W, H),
             game.g(game.body(), None, x - 600, 86), game.g(game.head(faces, lamp), None, x, 222),
             game.g(game.table(W, H), None, 0, 90)]
    for hand_x, side in ((x - 168, -1), (x + 168, 1)):
        parts.append('<g transform="translate({} 236) rotate({}) scale({} 1.15)">{}</g>'.format(
            hand_x, 12 * side, -1.15 * side, game.palm()))
    for cup_x, lift in ((x - 210, 0), (x, 0), (x + 210, 92)):
        parts.append(game.g(game.shadow(), None, cup_x, 580))
        if lift:
            parts.append(game.g(game.ball(), None, cup_x, 580))
        parts.append(game.g(game.cup() + (game.handprint() if lift else ""), None, cup_x, 580 - lift))
    parts.append(display.draw("redhanded", 104, 64, 214, RED))
    parts.append(display.draw("Catch your coding", 48, 68, 296, CREAM))
    parts.append(display.draw("agent red-handed.", 48, 68, 352, CREAM))
    parts.append('<rect x="68" y="516" width="444" height="64" rx="14" fill="{}"/>'.format(INK))
    parts.append(mono.draw("BLOCKED", 28, 92, 558, RED_TEXT))
    parts.append(mono.draw("py-test-skipped", 28, 92 + mono.width("BLOCKED ", 28), 558, CREAM))
    return svg(W, H, "redhanded", "Catch your coding agent red-handed.", "\n".join(parts))


def main(chromium="chromium"):
    out = DOCS / "social_preview.png"
    with tempfile.TemporaryDirectory() as folder:
        page = Path(folder) / "page.html"
        page.write_text('<body style="margin:0">' + build(), encoding="utf-8")
        subprocess.run([chromium, "--headless", "--no-sandbox", "--hide-scrollbars", "--screenshot=" + str(out),
                        "--window-size={},{}".format(W, H), page.as_uri()], check=True, stderr=subprocess.DEVNULL)
    print(out, out.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main(*sys.argv[1:])
