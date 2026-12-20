#!/usr/bin/env python3
"""DroidVault UI - logo, animations, menu box, exit screen."""
import os
import sys
import time
import random
import shutil
import re
import unicodedata

# ===== Edit these =====
APP_NAME = "DroidVault"
VERSION = "v0.9"
TAGLINE = "Encrypted Folder Vault for Android"
DEV_NAME = "Machchhindra Kalingada"
EMAIL = "mkalingada841@gmail.com"
WHATSAPP = "+91 95456 51849"
# ======================

ANIM = os.environ.get("DV_NOANIM") is None and sys.stdout.isatty()
RST = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"

FONT = {
    "D": ["████ ", "█   █", "█   █", "█   █", "████ "],
    "R": ["████ ", "█   █", "████ ", "█  █ ", "█   █"],
    "O": [" ███ ", "█   █", "█   █", "█   █", " ███ "],
    "I": ["█████", "  █  ", "  █  ", "  █  ", "█████"],
    "V": ["█   █", "█   █", "█   █", " █ █ ", "  █  "],
    "A": [" ███ ", "█   █", "█████", "█   █", "█   █"],
    "U": ["█   █", "█   █", "█   █", "█   █", " ███ "],
    "L": ["█    ", "█    ", "█    ", "█    ", "█████"],
    "T": ["█████", "  █  ", "  █  ", "  █  ", "  █  "],
}

THEMES = {
    "Neon":   [51, 45, 39, 33, 63, 99, 135, 171, 207, 201],      # cyan -> magenta
    "Matrix": [46, 47, 48, 49, 50, 51, 45, 39, 33, 27],          # green -> blue
    "Sunset": [226, 220, 214, 208, 202, 197, 198, 199, 200, 201],  # gold -> pink
    "Fire":   [196, 202, 208, 214, 220, 226, 190, 154, 118, 82],   # fire -> lime
    "Ice":    [93, 99, 105, 111, 117, 123, 159, 195, 231, 225],    # violet -> ice
}
PALETTES = list(THEMES.values())
THEME_FILE = os.path.join(os.path.expanduser("~"), ".config", "droidvault", "theme")


def saved_theme():
    try:
        with open(THEME_FILE, encoding="utf-8") as f:
            name = f.read().strip()
        return name if name in THEMES else "Random"
    except OSError:
        return "Random"


def set_theme(name):
    """Save the theme and apply it right away. 'Random' picks a new one every launch."""
    os.makedirs(os.path.dirname(THEME_FILE), exist_ok=True)
    with open(THEME_FILE, "w", encoding="utf-8") as f:
        f.write(name)
    PAL[:] = THEMES[name] if name in THEMES else random.choice(PALETTES)


PAL = list(THEMES.get(saved_theme()) or random.choice(PALETTES))


def fg(code):
    return f"\033[38;5;{code}m"


def width():
    return max(36, min(shutil.get_terminal_size((48, 24)).columns, 52))


def clear():
    sys.stdout.write("\033[H\033[2J\033[3J")
    sys.stdout.flush()


def word_rows(word):
    return [" ".join(FONT[ch][r] for ch in word) for r in range(5)]


def logo_rows():
    return word_rows("DROID") + [""] + word_rows("VAULT")


_LEVELS = (0, 95, 135, 175, 215, 255)


def xterm_rgb(n):
    """256-colour code -> (r, g, b)."""
    if n >= 232:
        v = 8 + 10 * (n - 232)
        return v, v, v
    n -= 16
    return _LEVELS[n // 36], _LEVELS[(n // 6) % 6], _LEVELS[n % 6]


def smooth(f, wrap=True):
    """Truecolour shade at float position f along the theme (f = 0 .. len(PAL))."""
    n = len(PAL)
    if wrap:
        f %= n
    else:
        f = min(max(f, 0), n - 1)
    a = int(f)
    b = (a + 1) % n if wrap else min(a + 1, n - 1)
    t = f - a
    ra, ga, ba = xterm_rgb(PAL[a])
    rb, gb, bb = xterm_rgb(PAL[b])
    r, g, bl = (round(x + (y - x) * t) for x, y in ((ra, rb), (ga, gb), (ba, bb)))
    return f"\033[38;2;{r};{g};{bl}m"


def color_row(text, shift, total):
    out = []
    for i, ch in enumerate(text):
        if ch == " ":
            out.append(ch)
        else:
            out.append(smooth(i * (len(PAL) - 1) / max(total - 1, 1) + shift) + ch)
    return "".join(out) + RST


def center(text, visible_len=None):
    n = visible_len if visible_len is not None else len(text)
    return " " * max(0, (width() - n) // 2) + text


def draw_logo(shift=0):
    rows = logo_rows()
    w = max(len(r) for r in rows)
    for r in rows:
        print(center(color_row(r.ljust(w), shift, w), w))


def typewriter(text, color="", delay=0.018):
    pad = " " * max(0, (width() - len(text)) // 2)
    sys.stdout.write(pad + color)
    for ch in text:
        sys.stdout.write(ch)
        sys.stdout.flush()
        if ANIM:
            time.sleep(delay)
    sys.stdout.write(RST + "\n")


def progress(label, seconds=0.9):
    bar_w = width() - 14
    steps = 24
    for s in range(steps + 1):
        done = int(bar_w * s / steps)
        bar = fg(PAL[s * (len(PAL) - 1) // steps]) + "█" * done + DIM + "░" * (bar_w - done) + RST
        sys.stdout.write(f"\r  {bar} {s * 100 // steps:>3}%")
        sys.stdout.flush()
        if ANIM:
            time.sleep(seconds / steps)
    sys.stdout.write("\n")
    print(center(DIM + label + RST, len(label)))


def intro():
    clear()
    print()
    rows = len(logo_rows())
    frames = 14 if ANIM else 1
    for f in range(frames):
        if f:
            sys.stdout.write(f"\033[{rows}A")
        draw_logo(shift=f)
        if ANIM:
            time.sleep(0.06)
    print()
    typewriter(TAGLINE, fg(PAL[0]) + BOLD)
    typewriter(f"{VERSION}  •  by {DEV_NAME}", DIM, delay=0.01)
    print()
    progress("Secure engine ready: Argon2id + AES-256-GCM")
    if ANIM:
        time.sleep(0.4)


def header():
    clear()
    print()
    draw_logo(shift=random.randrange(len(PAL)))
    print()
    print(center(fg(PAL[0]) + BOLD + TAGLINE + RST, len(TAGLINE)))


def dwidth(text):
    """Width on screen: emoji and wide characters take 2 columns."""
    w = 0
    for ch in text:
        o = ord(ch)
        if unicodedata.combining(ch) or o in (0xFE0F, 0x200D):
            continue
        if o >= 0x1F300 or unicodedata.east_asian_width(ch) in ("W", "F"):
            w += 2
        else:
            w += 1
    return w


SYMBOLS = {
    "+": ("\u2714", 82),    # check
    "OK": ("\u2714", 82),
    "X": ("\u2718", 196),   # cross
    "!": ("\u26a0", 214),   # warning
    "*": ("\u279c", 45),    # arrow
    "i": ("\u2139", 75),    # info
}
_TAG = re.compile(r"^(\s*(?:\x1b\[[0-9;]*m)?\s*)\[(\+|OK|X|!|\*|i)\]")
_TEST = re.compile(r"^(\s*)(PASS|FAIL)  ")


def stylize(line):
    m = _TAG.match(line)
    if m:
        sym, col = SYMBOLS[m.group(2)]
        return m.group(1) + fg(col) + BOLD + sym + RST + (fg(col) if m.group(2) == "X" else "") + line[m.end():]
    m = _TEST.match(line)
    if m:
        sym, col = ("\u2714", 82) if m.group(2) == "PASS" else ("\u2718", 196)
        return m.group(1) + fg(col) + BOLD + sym + RST + " " + line[m.end():]
    return line


class ProgressBar:
    """Live progress bar: percent, speed and time left. Drawn on one line that updates in place."""
    def __init__(self):
        self.active = False
        self.transient = False   # True: each finished step clears its line, the next one reuses it

    def _out(self):
        return sys.stdout.raw if isinstance(sys.stdout, StyledOut) else sys.stdout

    def start(self, total, label):
        if total <= 0:          # nothing to do: no empty 100% bar
            self.active = False
            return
        self.total = max(total, 1)
        self.done_b = 0
        self.label = label
        self.t0 = time.time()
        self.last = 0
        self.active = True
        self.draw()

    def tick(self, n):
        if not self.active:
            return
        self.done_b += n
        if time.time() - self.last >= 0.1 or self.done_b >= self.total:
            self.draw()

    def text(self):
        pct = min(100, self.done_b * 100 // self.total)
        w = max(8, width() - 34)
        fill = w * pct // 100
        bar = "".join(smooth(k * (len(PAL) - 1) / max(w - 1, 1), wrap=False) + "█" for k in range(fill)) + RST + DIM + "░" * (w - fill) + RST
        el = time.time() - self.t0
        speed = self.done_b / el if el > 0.05 else 0
        left = (self.total - self.done_b) / speed if speed > 0 else 0
        info = f"{speed / 1048576:5.1f}MB/s" if pct < 100 else f"{el:5.1f}s   "
        if pct < 100 and speed > 0:
            info += f" {int(left):>3}s"
        return f"  {fg(PAL[0])}{self.label:<10}{RST} {bar} {BOLD}{pct:>3}%{RST} {DIM}{info}{RST}"

    def draw(self):
        out = self._out()
        out.write("\r\033[K" + self.text())
        out.flush()
        self.last = time.time()

    def redraw(self):
        if self.active:
            self.draw()

    def done(self):
        if self.active:
            self.done_b = self.total
            if self.transient:
                self._out().write("\r\033[K")
            else:
                self.draw()
                self._out().write("\n")
            self._out().flush()
            self.active = False


BAR = ProgressBar()


class StyledOut:
    """Turns [+] [!] [X] [*] [i] and PASS/FAIL into coloured symbols. CLI output stays plain."""
    def __init__(self, raw):
        self.raw = raw
        self.buf = ""

    def write(self, text):
        self.buf += text
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            if BAR.active:
                self.raw.write("\r\033[K" + stylize(line) + "\n")
                BAR.redraw()
            else:
                self.raw.write(stylize(line) + "\n")
        return len(text)

    def flush(self):
        if self.buf:
            self.raw.write(stylize(self.buf))
            self.buf = ""
        self.raw.flush()

    def __getattr__(self, name):
        return getattr(self.raw, name)


def enable_styled_output():
    if not isinstance(sys.stdout, StyledOut):
        sys.stdout = StyledOut(sys.stdout)


BORDER_STYLES = ("clockwise", "counter-clockwise", "two-snakes", "four-corners",
                 "side-centers", "curtain", "rise", "wipe", "center-out", "sparkle")


def _border_order(style, top, H, R):
    """Return border cells [(time 0..1, row, col, char)] in the order this style draws them."""
    per = [(0, col, top[col - 1]) for col in range(1, R + 1)]
    per += [(r, R, "│") for r in range(1, H - 1)]
    per += [(H - 1, col, "╰" if col == 1 else ("╯" if col == R else "─")) for col in range(R, 0, -1)]
    per += [(r, 1, "│") for r in range(H - 2, 0, -1)]
    n = len(per)

    def circ(a, b):
        d = abs(a - b) % n
        return min(d, n - d)

    corners = (0, R - 1, R + H - 2, 2 * R + H - 3)
    middles = ((R - 1) / 2, R + (H - 3) / 2, R + H - 2 + (R - 1) / 2, 2 * R + H - 2 + (H - 3) / 2)
    raw = []
    for k, (row, col, ch) in enumerate(per):
        if style == "clockwise":
            v = k
        elif style == "counter-clockwise":
            v = (n - k) % n
        elif style == "two-snakes":
            v = circ(k, (R - 1) / 2)
        elif style == "four-corners":
            v = min(circ(k, c) for c in corners)
        elif style == "side-centers":
            v = min(circ(k, m) for m in middles)
        elif style == "curtain":
            v = row
        elif style == "rise":
            v = H - 1 - row
        elif style == "wipe":
            v = col
        elif style == "center-out":
            v = abs(col - (R + 1) / 2) / R if row in (0, H - 1) else 0.6 + row / H
        else:
            v = random.random()
        raw.append((v, row, col, ch))
    top_v = max(v for v, _, _, _ in raw) or 1
    return sorted((v / top_v, row, col, ch) for v, row, col, ch in raw)


def _animate_border(cells, H, color, seconds=0.45):
    frames = 24
    out = sys.stdout.raw if isinstance(sys.stdout, StyledOut) else sys.stdout
    sys.stdout.flush()
    i = 0
    for f in range(1, frames + 1):
        parts = []
        while i < len(cells) and cells[i][0] <= f / frames:
            _, row, col, ch = cells[i]
            parts.append(f"\0337\033[{H - row}A\r\033[{col}C{color}{ch}{RST}\0338")
            i += 1
        if parts:
            out.write("".join(parts))
            out.flush()
        time.sleep(seconds / frames)


def box(lines, title=None, color=None, align="left", animate=False):
    """lines: list of (plain_text, colored_text_or_None)."""
    c = color or fg(PAL[0])
    animate = animate and ANIM
    w = width() - 2
    inner = w - 2
    top = "╭" + "─" * inner + "╮"
    if title:
        t = f" {title} "
        left = (inner - dwidth(t)) // 2
        top = "╭" + "─" * left + t + "─" * (inner - dwidth(t) - left) + "╮"
    side = " " if animate else c + "│" + RST
    print(" " + (" " * (inner + 2) if animate else c + top + RST))
    for plain, colored in lines:
        shown = colored if colored is not None else plain
        if align == "center":
            left = max(0, (inner - dwidth(plain)) // 2)
            right = max(0, inner - dwidth(plain) - left)
            print(" " + side + " " * left + shown + " " * right + side)
        else:
            pad = inner - 1 - dwidth(plain)
            print(" " + side + " " + shown + " " * max(0, pad) + side)
    print(" " + (" " * (inner + 2) if animate else c + "╰" + "─" * inner + "╯" + RST))
    if animate:
        H = len(lines) + 2
        _animate_border(_border_order(random.choice(BORDER_STYLES), top, H, inner + 2), H, c)


def menu(items, status, animate=False):
    print()
    lines = [("", None)]
    nw = len(f"[{len(items)}]")
    for i, label in enumerate(items, 1):
        num = f"[{i}]".rjust(nw)
        lines.append((f"{num}  {label}", fg(PAL[2]) + BOLD + num + RST + "  " + label))
    lines.append(("", None))
    zero = "[0]".rjust(nw)
    lines.append((f"{zero}  \U0001F6AA Exit", fg(196) + BOLD + zero + RST + "  \U0001F6AA Exit"))
    lines.append(("", None))
    box(lines, title=f"◈ {APP_NAME} {VERSION}", animate=animate)
    print(center(DIM + status + RST, len(status)))


def outro():
    clear()
    print()
    draw_logo(shift=random.randrange(len(PAL)))
    print()
    typewriter("Thank you for using DroidVault!", fg(PAL[0]) + BOLD)
    typewriter("Your files stay encrypted and private.", DIM, delay=0.01)
    print()
    wa_digits = "".join(ch for ch in WHATSAPP if ch.isdigit())
    hi = fg(PAL[0]) + BOLD
    lines = [
        ("", None),
        ("Developed by", DIM + "Developed by" + RST),
        (DEV_NAME, hi + DEV_NAME + RST),
        ("", None),
        (f"\U0001F4E7 {EMAIL}", "\U0001F4E7 " + EMAIL),
        (f"\U0001F4F1 {WHATSAPP}", "\U0001F4F1 " + WHATSAPP),
        (f"\U0001F4AC wa.me/{wa_digits}", "\U0001F4AC " + fg(PAL[3]) + f"wa.me/{wa_digits}" + RST),
        ("", None),
        ("For support, custom tools or feedback,", DIM + "For support, custom tools or feedback," + RST),
        ("contact us anytime.", DIM + "contact us anytime." + RST),
        ("", None),
    ]
    box(lines, title="◈ Contact", align="center", animate=True)
    print()


if __name__ == "__main__":
    intro()
    header()
    menu(["Lock folder (keep original)", "Lock folder + delete original", "Unlock vault",
          "Show files in vault", "Check vault health", "Run self-test"], "Storage OK  •  2 vaults")
    outro()
