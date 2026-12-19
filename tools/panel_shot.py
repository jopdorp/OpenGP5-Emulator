#!/usr/bin/env python3
"""Draws a pedal's front panel from tools/panels/<pedal>.json with one of our UI's screens in it, and labels each
control with what it does on that screen. Needs Pillow.

    panel_shot.py [--ui ~/Documents/livewdf-pocket-pedals/livewdf-ui] [--out <ui>/panels] [pedal ...]
"""
import argparse, json, os
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
SHOTS = {"gp50": "gp50", "blackbox": "roomy/blackbox-240x240", "nanocore": "roomy/nanocore-320x240"}
SCREENS = [("01-play", "play", "Play page"), ("03-detail-knobs", "knobs", "Knob page"), ("08-rig-list", "rigs", "Rig list"),
           (("extra-tuner-note", "11-tuner"), "tuner", "Tuner"), ("14-looper-record", "looper", "Looper recording")]
BLACK, TEAL, WHITE, GREY, DIM, BODY, EDGE = (0, 0, 0), (57, 227, 181), (255, 255, 255), (140, 142, 140), (70, 72, 74), (24, 24, 26), (96, 98, 100)
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans%s.ttf"

# what an action means per context ("" = everywhere else); None = it does nothing there
WORDS = {
    "SELECT": {"play": "next block", "knobs": "next knob page", "rigs": "next rig", "looper": "patch -/+", "tuner": None},
    "MOVE": {"play": "move block", "": None},
    "OK": {"play": "open block", "knobs": "pick device", "rigs": "load rig", "tuner": "mute", "home": "into chain", "looper": None},
    "TOGGLE": {"play": "block on/off", "": None},
    "BACK": {"looper": "back to play", "play": None, "home": None, "": "back"},
    "SAVE": {"rigs": "load + save", "": "save"},
    "GLOBAL": {"": "global page"}, "RIGS": {"": "rig list"}, "METRONOME": {"": "metronome"},
    "TAP": {"play": None, "knobs": None, "": "tap tempo"},
    "ASSIGN": {"play": "assign mode", "knobs": "assign mode", "": None},
    "VALUE": {"play": ["value 1", "value 2", "patch level"], "knobs": ["value 1", "value 2", "value 3"],
              "looper": ["rec level", None, "play level"], "": None},
    "FOOT": {"": ["patch down", "patch up"]},
    "TUNER": {"tuner": None, "": "tuner"}, "LOOPER": {"looper": "leave looper", "": "looper"},
    "EXPRESSION": {"": "volume / wah"}, "PATCH_STEP": {"": "patch -/+"}, "HOME": {"": "home"}, "MENU": {"": "menu"},
    "VOLUME": {"": "volume"}, "JUMP_KIND": {"": "go to {}"}, "TOGGLE_KIND": {"": "{} on/off"},
}
ORDER = ["turn", "push+turn", "move", "push", "press", "hold"]
PRESS = {"turn": "turn", "turn_pushed": "push+turn", "long": "hold", "press": "press", "short": "press", "value": "move"}


def font(size, bold=False):
    return ImageFont.truetype(FONT % ("-Bold" if bold else ""), size)


def words(action, arg, ctx):
    w = WORDS[action]
    w = w.get(ctx, w.get(""))
    if isinstance(w, list):
        return w[arg]
    return w.format(arg.upper()) if w and "{}" in w else w


def actions(desc, ctx, control):
    """[(press word, action words)] for one control or chord on this context, context rows before std rows"""
    c = next((c for c in desc["controls"] if c["id"] == control), {"kind": "chord"})
    if c.get("volume"):
        return [("turn", "output volume")]
    out, taken = [], set()
    for rows in (desc["map"].get(ctx, []), desc["map"]["std"]):
        for ctl, press, action, *arg in rows:
            if ctl != control or press in ("hint", "hint_end", "cancel") or press in taken or "*" in taken and press not in ("turn", "turn_pushed", "value"):
                continue
            taken.add(press)
            if action == "LOOP":
                if press == "*":
                    first = "push" if c["kind"] == "push_encoder" else "press"
                    out += [(first, "play"), ("hold", "stop")] if arg[0] == 0 else [("hold", "clear")]
                continue
            w, p = words(action, arg[0] if arg else 0, ctx), "push" if press == "short" and c["kind"] == "push_encoder" else PRESS[press]
            if w and p not in (q for q, _ in out):      # a press that leaves the context swallows its short
                out.append((p, w))
    if not out and control in desc.get("power", []):
        out = [("hold", "power on/off")]
    return sorted(out, key=lambda a: ORDER.index(a[0]))


def screen_png(ui, pedal, names):
    for n in (names if isinstance(names, tuple) else (names,)):
        p = os.path.join(ui, SHOTS[pedal], n + ".png")
        if os.path.exists(p):
            return p


def draw(desc, png, ctx, title):
    sw, sh = desc["screen"]["w"], desc["screen"]["h"]
    s = max(1, round(520 / sw))
    u = s * sw / desc["screen"]["width"]
    pw, ph = (round(v * u) for v in desc["panel"]["size"])
    title_f, line_f, print_f, head_f = font(22, True), font(20), font(max(16, round(7 * u)), True), font(26, True)
    callouts = []
    for c in desc["controls"]:
        x, y = c["at"]
        side = "left" if x < desc["panel"]["size"][0] / 2 else "right"
        callouts.append({"c": c, "side": side, "ax": x * u, "ay": y * u, "lines": actions(desc, ctx, c["id"])})
    chords = sorted({r[0] for rows in desc["map"].values() for r in rows if "+" in r[0]})
    chord_boxes = [(k, actions(desc, ctx, k)) for k in chords]

    col, gap = 300, 70
    has_left = any(k["side"] == "left" for k in callouts)
    ox, oy = (col + gap if has_left else 40), 110
    lh = 26
    for side in ("left", "right"):
        clusters = []                       # stacked callouts centred on their anchors, merged while they overlap
        for k in sorted((k for k in callouts if k["side"] == side), key=lambda k: k["ay"]):
            k["h"] = 28 + lh * max(1, len(k["lines"])) + 14
            clusters.append([k])
            while True:
                c = clusters[-1]
                top = max(oy - 30, sum(oy + i["ay"] - 14 - sum(j["h"] for j in c[:n]) for n, i in enumerate(c)) / len(c))
                if len(clusters) > 1 and top < clusters[-2][-1]["y"] + clusters[-2][-1]["h"]:
                    clusters[-2:] = [clusters[-2] + c]
                    continue
                for i in c:
                    i["y"], top = top, top + i["h"]
                break
    chord_y = oy + ph + 30
    chord_h = max((28 + lh * max(1, len(l)) for _, l in chord_boxes), default=0)
    W = ox + pw + gap + col
    H = max([chord_y + chord_h] + [k["y"] + k["h"] for k in callouts]) + 30

    im = Image.new("RGB", (W, H), BLACK)
    d = ImageDraw.Draw(im)
    d.text((24, 18), f"{desc['name'].split()[-1]}: {title}", font=head_f, fill=WHITE)
    note = ("today's controls" if desc["id"] == "gp50" else "control map: proposal, not on the pedal today")
    if desc["panel"].get("approximate"):
        note += "; layout approximate"
    d.text((24, 54), note, font=line_f, fill=GREY)

    for k in callouts:
        c, live = k["c"], bool(k["lines"])
        ex = ox - 1 if k["side"] == "left" else ox + pw + 1
        lx = ox - gap + 8 if k["side"] == "left" else ox + pw + gap - 8
        ty = k["y"] + 14
        d.line([(ox + k["ax"], oy + k["ay"]), (ex, oy + k["ay"]), (lx, ty)], fill=TEAL if live else DIM, width=2)

    d.rounded_rectangle([ox, oy, ox + pw, oy + ph], radius=round(10 * u), fill=BODY, outline=EDGE, width=3)
    for y in desc["panel"].get("rules", []):
        d.line([(ox, oy + y * u), (ox + pw, oy + y * u)], fill=EDGE, width=2)
    for x, y, t in desc["panel"].get("prints", []):
        d.text((ox + x * u, oy + y * u), t, font=print_f, fill=GREY, anchor="mm")
    sx, sy = (round(v * u) for v in desc["screen"]["at"])
    d.rectangle([ox + sx - 6, oy + sy - 6, ox + sx + sw * s + 5, oy + sy + sh * s + 5], fill=BLACK, outline=EDGE, width=2)
    im.paste(Image.open(png).convert("RGB").resize((sw, sh), Image.NEAREST).resize((sw * s, sh * s), Image.NEAREST), (ox + sx, oy + sy))

    for k in callouts:
        c, live = k["c"], bool(k["lines"])
        cx, cy, ring = ox + k["ax"], oy + k["ay"], TEAL if live else DIM
        if "size" in c:
            w, h = c["size"][0] * u / 2, c["size"][1] * u / 2
            d.rounded_rectangle([cx - w, cy - h, cx + w, cy + h], radius=round(3 * u), fill=(44, 45, 47), outline=ring, width=3)
            d.text((cx, cy), c["label"], font=font(round(min(6, c["size"][1] * .7) * u), True), fill=WHITE if live else GREY, anchor="mm")
        else:
            r = c["r"] * u
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(44, 45, 47), outline=ring, width=3)
            if c["kind"] == "footswitch":
                d.ellipse([cx - r * .6, cy - r * .6, cx + r * .6, cy + r * .6], outline=GREY, width=2)
            elif c["kind"] == "expression":
                d.ellipse([cx - r * .45, cy - r * .45, cx + r * .45, cy + r * .45], fill=BLACK)
            elif c["kind"] != "key":
                d.line([(cx, cy - r * .85), (cx, cy - r * .35)], fill=WHITE if live else GREY, width=3)
        where = c.get("print", "below")
        if where != "none" and "size" not in c:
            off = c.get("r", 0) * u + 6 * u + 4
            d.text((cx, cy - off if where == "above" else cy + off), c["label"], font=print_f, fill=GREY, anchor="mm")

        lx = ox - gap if k["side"] == "left" else ox + pw + gap
        anchor_l = "r" if k["side"] == "left" else "l"
        d.text((lx, k["y"] + 14), c["label"], font=title_f, fill=WHITE if live else GREY, anchor=anchor_l + "m")
        for i, (press, w) in enumerate(k["lines"] or [("", "nothing here")]):
            d.text((lx, k["y"] + 14 + lh * (i + 1)), f"{press}: {w}" if press else w, font=line_f,
                   fill=TEAL if live else DIM, anchor=anchor_l + "m")

    labels = {c["id"]: c["label"] for c in desc["controls"]}
    x = ox + pw / 2 - 150 * (len(chord_boxes) - 1)
    for key, lines in chord_boxes:
        d.text((x, chord_y + 14), " + ".join(labels[p] for p in key.split("+")) + " together", font=title_f,
               fill=WHITE if lines else GREY, anchor="mm")
        for i, (press, w) in enumerate(lines or [("", "nothing here")]):
            d.text((x, chord_y + 14 + lh * (i + 1)), f"{press}: {w}" if press else w, font=line_f, fill=TEAL if lines else DIM, anchor="mm")
        x += 300
    return im


def sheet(images, path):
    h = max(i.height for i in images)
    out = Image.new("RGB", (sum(i.width for i in images) + 20 * (len(images) - 1), h), BLACK)
    x = 0
    for i in images:
        out.paste(i, (x, 0))
        x += i.width + 20
    out.save(path)


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--ui", default=os.path.expanduser("~/Documents/livewdf-pocket-pedals/livewdf-ui"))
    a.add_argument("--out")
    a.add_argument("pedals", nargs="*", default=list(SHOTS))
    a = a.parse_args()
    out = a.out or os.path.join(a.ui, "panels")
    os.makedirs(out, exist_ok=True)
    for pedal in a.pedals:
        desc = json.load(open(os.path.join(HERE, "panels", pedal + ".json")))
        images = []
        for names, ctx, title in SCREENS:
            png = screen_png(a.ui, pedal, names)
            im = draw(desc, png, ctx, title)
            im.save(os.path.join(out, f"{pedal}-{os.path.basename(png)}"))
            images.append(im)
        sheet(images, os.path.join(out, f"sheet-{pedal}.png"))


if __name__ == "__main__":
    main()
