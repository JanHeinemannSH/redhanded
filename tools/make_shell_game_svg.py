"""Draw the shell-game animation at the top of the README: the agent hides a failing test under a cup,
shuffles, says "All tests pass", and redhanded finds its red handprint and lifts the cup.

Usage: python3 tools/make_shell_game_svg.py
Writes docs/shell_game.svg. See tools/readme_art.py for what it needs.
"""
from readme_art import (CREAM, EASE, GREEN, HOLD, IN, INK, MUTED, OUT, POP, RED, RED_DARK, RED_TEXT, Font,
                        Timeline, move, svg, write)

W, H = 1200, 600
SLOTS = [400, 600, 800]
CENTER = 600
TABLE_Y = 372  # back edge of the table
BASE_Y = 470  # where the cups stand
CUP_H = 132
LIFT = 82
BALL_CUP = 1  # the cup that hides the failing test
REST = {"left": (500, 408), "right": (700, 408)}  # hands on the table
RAISED = {"left": (446, 170), "right": (754, 170)}  # hands up, caught

FELT, FELT_LIGHT, FELT_DARK = "#1c6b5c", "#237c6a", "#114a41"
STEEL, STEEL_LIGHT, STEEL_DARK = "#7fa6e0", "#a5c3f0", "#5c82bf"
CUP, CUP_SHADE, CUP_BAND = "#f3e3c3", "#d9c09a", "#2c3a63"

DEFS = """<defs>
<radialGradient id="glow" cx=".5" cy=".42" r=".62"><stop offset="0" stop-color="#33406e"/>\
<stop offset="1" stop-color="{ink}"/></radialGradient>
<linearGradient id="felt" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{light}"/>\
<stop offset="1" stop-color="{felt}"/></linearGradient>
<linearGradient id="beam" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff6d8" stop-opacity=".36"/>\
<stop offset="1" stop-color="#fff6d8" stop-opacity=".12"/></linearGradient>
<linearGradient id="cup"><stop offset="0" stop-color="#fff6e2"/><stop offset=".45" stop-color="{cup}"/>\
<stop offset="1" stop-color="{shade}"/></linearGradient>
<linearGradient id="band"><stop offset="0" stop-color="#4a5c95"/><stop offset="1" stop-color="{band}"/></linearGradient>
<linearGradient id="steel" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{slight}"/>\
<stop offset="1" stop-color="{steel}"/></linearGradient>
<radialGradient id="ball" cx=".35" cy=".3" r=".8"><stop offset="0" stop-color="#ff7a78"/>\
<stop offset=".6" stop-color="{red}"/><stop offset="1" stop-color="{reddark}"/></radialGradient>
</defs>""".format(ink=INK, light=FELT_LIGHT, felt=FELT, cup=CUP, shade=CUP_SHADE, band=CUP_BAND,
                  slight=STEEL_LIGHT, steel=STEEL, red=RED, reddark=RED_DARK)


def g(content, cls=None, x=None, y=0):
    """A group: placed at x, y and, inside of that, moved by the animation track `cls`."""
    if cls:
        content = '<g class="{}">{}</g>'.format(cls, content)
    return content if x is None else '<g transform="translate({} {})">{}</g>'.format(x, y, content)


def cup():
    """Upside-down cup. Its origin is the middle of the rim on the table."""
    return ('<path fill="url(#cup)" d="M-43-124Q-41-132-30-134Q0-139 30-134Q41-132 43-124L62-4Q0 18-62-4Z"/>'
            '<path fill="url(#band)" d="M-45-111L-42-126Q0-113 42-126L45-111Q0-97-45-111Z"/>'
            '<path fill="url(#band)" d="M-59.500-20L-62-4Q0 18 62-4L59.500-20Q0 1-59.500-20Z"/>')


def handprint():
    """The print the agent leaves on the cup, in cup coordinates."""
    return ('<g transform="translate(-2 -58) rotate(-9) scale(.56)" fill="{0}" stroke="{0}" stroke-linecap="round">'
            '<path stroke="none" d="M-25-6Q0-18 25-6Q30 16 17 32Q0 42-17 32Q-30 16-25-6Z"/>'
            '<path fill="none" stroke-width="13" d="M-22-24L-27-48M-7-29L-9-60M9-29L11-58M24-22L31-43M36 10L48-4"/>'
            '</g>').format(RED)


def grip():
    """A red glove that holds something from above. Its origin is the top of the cup."""
    return ('<rect x="-19" y="-42" width="38" height="20" rx="7" fill="{steel}"/>'
            '<path fill="{red}" d="M-34 0Q-36-28 0-28Q36-28 34 0Z"/>'
            '<path stroke="{red}" stroke-width="19" stroke-linecap="round" d="M-24-4V14M0-4V20M24-4V14"/>'
            '<path stroke="{dark}" stroke-width="3" stroke-linecap="round" d="M-12-2V12M12-2V12"/>'
            ).format(steel=STEEL_DARK, red=RED, dark=RED_DARK)


def palm():
    """The same glove, held up and open."""
    return ('<rect x="-19" y="26" width="38" height="22" rx="7" fill="{steel}"/>'
            '<path fill="{red}" d="M-31-8Q0-18 31-8Q34 18 20 34H-20Q-34 18-31-8Z"/>'
            '<path stroke="{red}" stroke-width="16" stroke-linecap="round" fill="none" '
            'd="M-23-6L-29-38M-8-10L-10-50M8-10L10-50M23-6L29-38M24 14L46-2"/>'
            '<path stroke="{dark}" stroke-width="3" stroke-linecap="round" fill="none" d="M-16 8Q0 18 16 6"/>'
            ).format(steel=STEEL_DARK, red=RED, dark=RED_DARK)


def ball():
    return ('<circle cy="-29" r="29" fill="url(#ball)"/>'
            '<path stroke="{}" stroke-width="7" stroke-linecap="round" d="M-10-39L10-19M10-39L-10-19"/>').format(CREAM)


def body():
    return ('<path fill="{dark}" d="M470 380Q470 262 540 254H660Q730 262 730 380Z"/>'
            '<path fill="url(#steel)" d="M484 380Q484 268 546 262H654Q716 268 716 380Z"/>'
            '<path fill="{ink}" d="M548 262H652L616 380H584Z" opacity=".9"/>'
            '<path fill="{cream}" d="M566 262H634L604 372H596Z"/>'
            '<rect x="574" y="200" width="52" height="66" fill="{dark}"/>'
            '<path fill="{ink}" d="M600 276L562 258V296ZM600 276L638 258V296Z" stroke="{ink}" stroke-width="6" '
            'stroke-linejoin="round"/><circle cx="600" cy="277" r="9" fill="{band}"/>'
            ).format(dark=STEEL_DARK, ink=INK, cream=CREAM, band="#4a5c95")


def face(mood):
    """One expression, in coordinates of the head's center."""
    white = '<ellipse cx="{}" cy="-6" rx="19" ry="{}" fill="#fff"/>'
    if mood == "happy":
        return ('<g fill="{0}"><ellipse cx="-38" cy="-6" rx="10" ry="13"/><ellipse cx="38" cy="-6" rx="10" ry="13"/></g>'
                '<path fill="none" stroke="{0}" stroke-width="7" stroke-linecap="round" d="M-24 27Q0 46 24 27"/>'
                ).format(INK)
    if mood == "focus":
        eyes = white.format(-38, 19) + white.format(38, 19)
        pupils = g('<circle cx="-38" cy="3" r="9"/><circle cx="38" cy="3" r="9"/>', "look")
        return (eyes + '<g fill="{0}">{1}</g><path fill="none" stroke="{0}" stroke-width="7" stroke-linecap="round" '
                'd="M-58-34L-22-26M58-34L22-26M-24 34L22 31"/>'
                '<path fill="#ff8fa6" d="M4 32L30 30Q34 54 19 55Q5 55 4 32Z"/>'
                '<path stroke="#d75f7c" stroke-width="3" stroke-linecap="round" d="M18 35V45"/>').format(INK, pupils)
    if mood == "grin":
        return ('<path fill="none" stroke="{0}" stroke-width="8" stroke-linecap="round" '
                'd="M-54-2Q-38-22-22-2M54-2Q38-22 22-2"/><path fill="{0}" d="M-44 18H44Q40 56 0 56Q-40 56-44 18Z"/>'
                '<path fill="#fff" d="M-38 18H38Q37 30 34 33H-34Q-37 30-38 18Z"/>').format(INK)
    return (white.format(-38, 24) + white.format(38, 24)
            + '<g fill="{0}"><circle cx="-38" cy="-6" r="7"/><circle cx="38" cy="-6" r="7"/>'
              '<ellipse cy="38" rx="12" ry="15"/></g>'
              '<path fill="none" stroke="{0}" stroke-width="7" stroke-linecap="round" d="M-60-38L-32-47M60-38L32-47"/>'
              '<path fill="#bfe3ff" d="M88-50Q104-26 96-16Q87-8 79-17Q73-28 88-50Z"/>'.format(INK))


def head(faces, lamp):
    return ('<path stroke="{dark}" stroke-width="8" d="M0-66V-92"/><circle cy="-98" r="12" fill="{light}"/>{lamp}'
            '<rect x="-114" y="-24" width="24" height="48" rx="9" fill="{dark}"/>'
            '<rect x="90" y="-24" width="24" height="48" rx="9" fill="{dark}"/>'
            '<rect x="-100" y="-70" width="200" height="142" rx="40" fill="{dark}"/>'
            '<rect x="-100" y="-70" width="200" height="134" rx="40" fill="url(#steel)"/>{faces}'
            ).format(dark=STEEL_DARK, light=STEEL_LIGHT, lamp=lamp, faces=faces)


def bubble(text, color, check=False):
    """A speech bubble whose origin is the tip of its tail."""
    font = Font("display")
    size, pad = 40, 30
    width = font.width(text, size) + 2 * pad + (46 if check else 0)
    mark = ('<path fill="none" stroke="{}" stroke-width="8" stroke-linecap="round" stroke-linejoin="round" '
            'd="M{:.0f}-41l10 11l20-25"/>').format(color, width - pad + 28 - 34) if check else ""
    return ('<path fill="{0}" d="M0 0L30-46L62-18Z"/><rect x="26" y="-84" width="{1:.0f}" height="78" rx="26" fill="{0}"/>'
            '{2}{3}').format(CREAM, width, font.draw(text, size, 26 + pad, -31, color), mark)


def receipt():
    mono, bold = Font("mono"), Font("mono-bold")
    zigzag = "".join("l13 -11l13 11" for _ in range(10))
    rows = [("Rule", "py-test-skipped"), ("Location", "test_pricing.py:5"), ("Exit code", "1")]
    out = ['<path fill="#0a0e1c" opacity=".35" d="M8 13{}V420H8Z"/>'.format(zigzag),
           '<path fill="{}" d="M0 5{}V420H0Z"/>'.format(CREAM, zigzag),
           mono.draw("redhanded receipt", 20, 130, 48, INK, "middle"),
           '<path stroke="{}" stroke-width="2" stroke-dasharray="7 6" d="M22 66H238"/>'.format(MUTED),
           '<rect x="22" y="84" width="216" height="58" rx="8" fill="{}"/>'.format(RED),
           bold.draw("BLOCKED", 38, 130, 127, "#fff", "middle")]
    for i, (label, value) in enumerate(rows):
        out.append(mono.draw(label, 17, 22, 176 + 58 * i, "#6a7087"))
        out.append(bold.draw(value, 21, 22, 201 + 58 * i, INK))
    return "".join(out)


def table(width=W, height=H):
    return ('<path fill="url(#felt)" d="M0 {y}H{w}V{h}H0Z"/><path fill="{edge}" d="M0 {y}H{w}V{y2}H0Z"/>'
            ).format(y=TABLE_Y, y2=TABLE_Y + 9, w=width, h=height, edge="#8a5a3c")


def shadow(rx=74):
    return '<ellipse cy="6" rx="{}" ry="15" fill="{}" opacity=".75"/>'.format(rx, FELT_DARK)


BEAM = '<path fill="url(#beam)" d="M-34-500H34L104 0Q104 32 0 32Q-104 32-104 0Z"/>'

# Which slots trade places. The cup behind always is the one drawn first, so nothing jumps to the front.
SWAPS = [(0, 2), (1, 2), (0, 1), (1, 2), (0, 2), (0, 1), (1, 2), (0, 1), (1, 2), (0, 1), (1, 2), (0, 2),
         (1, 2)]


def shuffle(tl, start):
    """Adds the keyframes of the shuffle. Returns the end time and the slot of each cup."""
    slot_of = [0, 1, 2]
    held = {"left": None, "right": None}  # the cup in each hand
    t = start
    for cup_id in range(3):
        tl.key("x%d" % cup_id, "transform", start, move(SLOTS[cup_id]), HOLD)
        tl.key("h%d" % cup_id, "transform", start, move(0, 0, 1), HOLD)
    for n, swap in enumerate(SWAPS):
        speed = n / (len(SWAPS) - 1)
        length, gap = 0.54 - 0.37 * speed ** 0.7, 0.18 - 0.13 * speed ** 0.5
        back, front = sorted(slot_of.index(slot) for slot in swap)
        if swap == (0, 2) and slot_of[1] != 1:
            raise ValueError("the middle cup would be drawn on the wrong side")
        # A hand that already holds one of the two cups keeps it, the other one moves over.
        free = [c for c in (back, front) if c not in held.values()]
        for hand in sorted(held, key=lambda h: h == "right"):
            if held[hand] not in (back, front):
                wanted = min(free, key=lambda c: slot_of[c] * (1 if hand == "left" else -1))
                free.remove(wanted)
                held[hand] = wanted
        for hand, cup_id in held.items():
            tl.key("gx-" + hand, "transform", t + gap, move(SLOTS[slot_of[cup_id]]), EASE)
            tl.key("gy-" + hand, "transform", t + gap, move(0, BASE_Y - CUP_H), OUT)
        t += gap
        mid = (SLOTS[swap[0]] + SLOTS[swap[1]]) / 2
        tl.key("look", "transform", t, move((mid - CENTER) / 11), EASE)
        tl.key("nod", "transform", t, move((mid - CENTER) / 12, 5), EASE)
        slot_of[back], slot_of[front] = slot_of[front], slot_of[back]
        for cup_id, (dy, scale) in {back: (-54, 0.9), front: (15, 1.05)}.items():
            hand = [h for h in held if held[h] == cup_id][0]
            old_x = SLOTS[slot_of[back if cup_id == front else front]]
            new_x = SLOTS[slot_of[cup_id]]
            tl.key("x%d" % cup_id, "transform", t, move(old_x), EASE)
            tl.key("x%d" % cup_id, "transform", t + length, move(new_x), HOLD)
            tl.key("h%d" % cup_id, "transform", t, move(0, 0, 1), OUT)
            tl.key("h%d" % cup_id, "transform", t + length / 2, move(0, dy, scale), IN)
            tl.key("h%d" % cup_id, "transform", t + length, move(0, 0, 1), HOLD)
            top = BASE_Y + dy - CUP_H * scale
            tl.key("gy-" + hand, "transform", t + length / 2, move(0, top), IN)
            tl.key("gx-" + hand, "transform", t + length, move(new_x), EASE)
            tl.key("gy-" + hand, "transform", t + length, move(0, BASE_Y - CUP_H), EASE)
        t += length
    return t, slot_of


def hands_to(tl, t, places, ease=EASE):
    for hand, (x, y) in places.items():
        tl.key("gx-" + hand, "transform", t, move(x), ease)
        tl.key("gy-" + hand, "transform", t, move(0, y), ease)


def build():
    tl = Timeline()
    top = BASE_Y - CUP_H

    # 1. the failing test sits on the table, one hand holds its cup up
    tl.key("curtain", "opacity", 0, 1, OUT)
    tl.key("curtain", "opacity", 0.3, 0)
    start = {"left": REST["left"], "right": (SLOTS[1], top - LIFT)}
    hands_to(tl, 0, start)
    hands_to(tl, 1.7, start)
    tl.key("lift", "transform", 0, move(0, -LIFT), HOLD)
    tl.key("lift", "transform", 1.7, move(0, -LIFT), EASE)
    # 2. the cup comes down over it
    down = 2.15
    tl.key("lift", "transform", down, move(), HOLD)
    hands_to(tl, down, {"left": REST["left"], "right": (SLOTS[1], top)})
    # 3. shuffle, faster and faster
    end, slot_of = shuffle(tl, down + 0.1)
    found = SLOTS[slot_of[BALL_CUP]]
    tl.key("look", "transform", end + 0.2, move())
    tl.key("nod", "transform", end + 0.3, move(), OUT)
    hands_to(tl, end + 0.35, REST)
    # 4. the agent looks up, grins, reports
    grin = end + 0.3
    say = grin + 0.35
    # 5. redhanded types its command, looks along the cups and finds the handprint
    check = say + 1.5
    beam = check + 0.75
    lift = beam + 1.35
    caught = lift + 0.15
    hands_to(tl, caught, REST, POP)
    hands_to(tl, caught + 0.35, RAISED)
    tl.key("nod", "transform", caught, move(), POP)
    tl.key("nod", "transform", caught + 0.3, move(0, -9))
    tl.key("lift", "transform", lift, move(), POP)
    tl.key("lift", "transform", lift + 0.4, move(0, -LIFT))
    tl.steps("ball", "opacity", (0, 1), (down, 0), (lift, 1))
    tl.steps("ballat", "transform", (0, move(SLOTS[1])), (down, move(found)))
    tl.steps("happy", "opacity", (0, 1), (down, 0))
    tl.steps("focus", "opacity", (0, 0), (down, 1), (grin, 0))
    tl.steps("grin", "opacity", (0, 0), (grin, 1), (caught, 0))
    tl.steps("caught", "opacity", (0, 0), (caught, 1))
    tl.steps("grip", "opacity", (0, 1), (caught + 0.05, 0))
    for name, on, off in [("pass", say, caught), ("uh", caught + 0.3, None)]:
        tl.steps(name + "-o", "opacity", (0, 0), (on, 1), *([(off, 0)] if off else []))
        tl.key(name, "transform", 0, "scale(.4)", HOLD)
        tl.key(name, "transform", on, "scale(.4)", POP)
        tl.key(name, "transform", on + 0.3, "scale(1)")
    command = "redhanded check"
    tl.key("chip", "transform", 0, move(0, 90), HOLD)
    tl.key("chip", "transform", check - 0.3, move(0, 90), OUT)
    tl.key("chip", "transform", check, move())
    bold = Font("mono-bold")
    advance = bold.width("m", 26)
    for i in range(len(command) + 1):
        tl.key("type", "transform", 0 if i == 0 else check + 0.04 * i, move(i * advance), HOLD)
    tl.key("beam-o", "opacity", 0, 0, HOLD)
    tl.key("beam-o", "opacity", beam, 0, OUT)
    tl.key("beam-o", "opacity", beam + 0.2, 1)
    tl.key("beam", "transform", 0, move(SLOTS[0]), HOLD)
    for i, x in enumerate(SLOTS[:slot_of[BALL_CUP] + 1]):
        tl.key("beam", "transform", beam + 0.2 + 0.4 * i, move(x), HOLD)
        tl.key("beam", "transform", beam + 0.35 + 0.4 * i, move(x), EASE)
    tl.key("print", "opacity", 0, 0, HOLD)
    tl.key("print", "opacity", lift - 0.35, 0, OUT)
    tl.key("print", "opacity", lift - 0.1, 1)
    tl.key("receipt", "transform", 0, move(0, 420), HOLD)
    tl.key("receipt", "transform", caught + 0.55, move(0, 420), OUT)
    tl.key("receipt", "transform", caught + 1.15, move())
    # 6. the caught scene stays for a while, then the loop starts again
    tl.final = caught + 4.4
    tl.seconds = tl.final + 0.35
    tl.key("curtain", "opacity", tl.final, 0, IN)
    tl.key("curtain", "opacity", tl.seconds, 1)

    faces = "".join(g(face(mood), mood) for mood in ("happy", "focus", "grin", "caught"))
    lamp = g('<circle cy="-98" r="24" fill="{0}" opacity=".3"/><circle cy="-98" r="12" fill="{0}"/>'.format(RED), "caught")
    label = '<rect x="-84" y="24" width="168" height="36" rx="18" fill="{}"/>{}'.format(
        INK, Font("mono-bold").draw("failing test", 20, 0, 49, RED_TEXT, "middle"))
    parts = ['<rect width="{}" height="{}" fill="url(#glow)"/>'.format(W, H), g(body(), None, 0, -10),
             g(g(head(faces, lamp), "nod"), None, CENTER, 144), table()]
    parts += [g(g(shadow(), "x%d" % c), None, 0, BASE_Y) for c in range(3)]
    parts.append(g(g(g(ball() + label, "ball"), "ballat"), None, 0, BASE_Y))
    for c in range(3):
        shape = g(cup() + g(handprint(), "print"), "lift") if c == BALL_CUP else cup()
        parts.append(g(g(g(shape, "h%d" % c), "x%d" % c), None, 0, BASE_Y))
    parts.append(g(g(g(BEAM, "beam"), "beam-o"), None, 0, BASE_Y))
    for hand, mirror in (("left", -1), ("right", 1)):
        open_hand = '<g transform="rotate({}) scale({} 1)">{}</g>'.format(12 * mirror, -mirror, palm())
        parts.append(g(g(g(grip(), "grip") + g(open_hand, "caught"), "gy-" + hand), "gx-" + hand))
    parts.append(g(g(g(bubble("All tests pass!", "#1d7a4c", check=True), "pass"), "pass-o"), None, 726, 138))
    parts.append(g(g(g(bubble("Uh...", INK), "uh"), "uh-o"), None, 820, 128))
    prompt_w = bold.width("$ " + command, 26) + 56
    chip = ('<rect width="{w:.0f}" height="52" rx="14" fill="{bg}"/>{prompt}{text}'
            '<g transform="translate({x:.1f} 11)"><g class="type"><rect width="{cover:.0f}" height="30" fill="{bg}"/>'
            '<rect width="12" height="30" rx="2" fill="{cursor}"/></g></g>').format(
                w=prompt_w + 14, bg=INK, prompt=bold.draw("$", 26, 26, 35, GREEN),
                text=bold.draw(command, 26, 26 + 2 * advance, 35, CREAM),
                x=26 + 2 * advance, cover=len(command) * advance, cursor=MUTED)
    clip = '<clipPath id="chip"><rect width="{:.0f}" height="52" rx="14"/></clipPath>'.format(prompt_w + 14)
    chip = '<g clip-path="url(#chip)">{}</g>'.format(chip)
    parts.append(g(g(receipt(), "receipt"), None, 48, 236))
    parts.append(g(g(chip, "chip"), None, round(CENTER - prompt_w / 2), 540))
    parts.append('<rect class="curtain" width="{}" height="{}" fill="{}"/>'.format(W, H, INK))
    frame = '<clipPath id="frame"><rect width="{}" height="{}" rx="24"/></clipPath>'.format(W, H)
    return svg(W, H, "The shell game", "A robot hides a failing test under one of three cups, shuffles them faster and "
               "faster and says all tests pass. redhanded check finds the red handprint, lifts the cup and blocks it.",
               tl.css() + DEFS + frame + clip + '<g clip-path="url(#frame)">\n' + "\n".join(parts) + "\n</g>")


if __name__ == "__main__":
    write("shell_game.svg", build())
