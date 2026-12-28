"""Card drawing for Markets Made Simple (1200 x 1200 PNG cards).

Uses cairo's simple text API with the Fira Sans fonts in ./fonts
(the workflow copies them into ~/.fonts so cairo can find them).
"""
import math
import cairocffi as cairo

W = H = 1200
GREEN = (0.06, 0.24, 0.18); CREAM = (0.965, 0.945, 0.905); GOLD = (0.91, 0.70, 0.23)
INK = (0.10, 0.12, 0.11); SOFT = (0.38, 0.42, 0.40); UP = (0.10, 0.55, 0.32)
DOWN = (0.80, 0.20, 0.18); WHITE = (1, 1, 1); LINE = (0.87, 0.84, 0.77)
BRAND = "Markets Made Simple"
BYLINE = "by Abedi Kingsley  ·  @abedikingsley1"

FAMS = {"black": "Fira Sans Black", "xb": "Fira Sans ExtraBold", "semi": "Fira Sans SemiBold",
        "med": "Fira Sans Medium", "bold": "Fira Sans", "reg": "Fira Sans"}


def _ctx():
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    c = cairo.Context(s)
    c.set_source_rgb(*CREAM); c.paint()
    return s, c


def font(c, size, w="bold"):
    c.select_font_face(FAMS.get(w, "Fira Sans"), 0, 1 if w == "bold" else 0)
    c.set_font_size(size)


def tw(c, t, size, w="bold"):
    font(c, size, w); return c.text_extents(t)[4]


def text(c, x, y, t, size, col=INK, w="bold", align="l"):
    font(c, size, w); adv = c.text_extents(t)[4]
    if align == "r": x -= adv
    if align == "c": x -= adv / 2
    c.set_source_rgb(*col); c.move_to(x, y); c.show_text(t)
    return adv


def fit(c, t, size, maxw, w="bold", minsize=18):
    """Shrink font size until the text fits maxw."""
    while size > minsize and tw(c, t, size, w) > maxw:
        size -= 1
    return size


def wrap(c, t, size, maxw, w="reg"):
    font(c, size, w); words = t.split(); lines = []; cur = ""
    for wd in words:
        tr = (cur + " " + wd).strip()
        if c.text_extents(tr)[4] > maxw and cur:
            lines.append(cur); cur = wd
        else:
            cur = tr
    if cur: lines.append(cur)
    return lines


def para(c, x, y, t, size, maxw, col=INK, w="reg", lead=1.32):
    for ln in wrap(c, t, size, maxw, w):
        text(c, x, y, ln, size, col, w); y += size * lead
    return y


def rr(c, x, y, w, h, r, col):
    c.new_path()
    c.arc(x + w - r, y + r, r, -math.pi / 2, 0); c.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    c.arc(x + r, y + h - r, r, math.pi / 2, math.pi); c.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    c.close_path(); c.set_source_rgb(*col); c.fill()


def tri(c, x, y, up, col, s=16):
    c.new_path()
    if up:
        c.move_to(x, y); c.line_to(x + s, y); c.line_to(x + s / 2, y - s * 0.9)
    else:
        c.move_to(x, y - s * 0.9); c.line_to(x + s, y - s * 0.9); c.line_to(x + s / 2, y)
    c.close_path(); c.set_source_rgb(*col); c.fill()


def header(c, kicker, title, sub):
    c.set_source_rgb(*GREEN); c.rectangle(0, 0, W, 300); c.fill()
    rr(c, 70, 62, 22, 22, 4, GOLD); text(c, 104, 83, kicker.upper(), 24, GOLD, "semi")
    text(c, 70, 180, title, fit(c, title, 74, W - 140, "black", 40), WHITE, "black")
    text(c, 72, 240, sub, fit(c, sub, 30, W - 144, "med"), (0.78, 0.86, 0.82), "med")


def footer(c, src):
    c.set_source_rgb(*LINE); c.rectangle(70, 1068, W - 140, 2); c.fill()
    text(c, 70, 1118, BRAND, 28, GREEN, "black")
    text(c, 70, 1152, BYLINE, 22, SOFT, "med")
    y = 1112
    for ln in wrap(c, src, 19, 500, "reg")[:3]:
        text(c, W - 70, y, ln, 19, SOFT, "reg", "r"); y += 25


def pill(c, xr, y, txt, good, neutral=False):
    """Change pill, right-aligned at xr. good=True green, False red; neutral grey."""
    col = SOFT if neutral else (UP if good else DOWN)
    bg = (0.93, 0.93, 0.91) if neutral else ((0.90, 0.96, 0.92) if good else (0.98, 0.91, 0.90))
    w = tw(c, txt, 28, "xb") + (40 if neutral else 70)
    rr(c, xr - w, y, w, 56, 28, bg)
    if not neutral:
        tri(c, xr - w + 20, y + 37, txt.strip().startswith("+"), col, 16)
    text(c, xr - 22, y + 38, txt, 28, col, "xb", "r")


# ---------------------------------------------------------------- cards
def morning_card(path, date_label, rows, src):
    """rows: list of dicts name, desc, value, change, good (True/False/None)"""
    s, c = _ctx()
    header(c, "Morning Market Card", date_label, "Latest closes before today's open")
    n = len(rows); gap = 14; top = 330
    rh = min(128, int((1020 - top - gap * (n - 1)) / max(n, 1)))
    y = top
    for r in rows:
        rr(c, 70, y, W - 140, rh, 20, WHITE)
        mid = y + rh / 2
        text(c, 105, mid - 6, r["name"], 38, INK, "xb")
        text(c, 105, mid + 33, r["desc"], 22, SOFT, "med")
        neutral = r.get("good") is None
        pill(c, W - 100, mid - 28, r["change"], bool(r.get("good")), neutral)
        pw = tw(c, r["change"], 28, "xb") + (40 if neutral else 70)
        text(c, W - 100 - pw - 30, mid + 16, r["value"], 46, INK, "black", "r")
        y += rh + gap
    if any(r["name"] == "Naira" for r in rows):
        text(c, W / 2, 1045, "Naira: a fall in ₦ per $ means the naira got stronger (shown green).", 19, SOFT, "reg", "c")
    footer(c, src)
    s.write_to_png(path)


def close_card(path, date_label, asi, asi_chg, asi_pct, adv, dec, value_label, gainers, losers, src):
    s, c = _ctx()
    header(c, "Market Close Card", "NGX · " + date_label, "How Nigerian stocks closed today")
    rr(c, 70, 330, W - 140, 170, 22, WHITE)
    text(c, 110, 390, "ALL-SHARE INDEX", 22, GOLD, "semi")
    text(c, 110, 465, asi, 64, INK, "black")
    up = not asi_pct.strip().startswith("-")
    pill(c, W - 110, 395, asi_pct, up, asi_pct.strip() in ("0.00%", "+0.00%"))
    text(c, W - 110, 478, asi_chg + " points", 24, SOFT, "med", "r")
    stats = [(str(adv), "gainers", UP), (str(dec), "losers", DOWN), (value_label, "traded", GREEN)]
    bw = (W - 140 - 40) / 3; x = 70
    for v, l, col in stats:
        rr(c, x, 520, bw, 120, 20, WHITE)
        text(c, x + bw / 2, 580, v, fit(c, v, 44, bw - 30, "black"), col, "black", "c")
        text(c, x + bw / 2, 618, l, 22, SOFT, "med", "c"); x += bw + 20
    cw = (W - 140 - 20) / 2; x = 70
    for title, items, col in (("TOP GAINERS", gainers, UP), ("TOP LOSERS", losers, DOWN)):
        rr(c, x, 660, cw, 380, 22, WHITE)
        text(c, x + 30, 715, title, 22, col, "semi")
        yy = 785
        if not items:
            text(c, x + 30, yy, "None today", 26, SOFT, "med")
        for sym, p, ch in items[:3]:
            text(c, x + 30, yy, sym, fit(c, sym, 30, cw - 200, "xb"), INK, "xb")
            text(c, x + 30, yy + 34, p, 22, SOFT, "med")
            text(c, x + cw - 30, yy + 10, ch, 32, col, "black", "r"); yy += 105
        x += cw + 20
    footer(c, src)
    s.write_to_png(path)


def lesson_card(path, number, L):
    """L: dict title, subtitle, body, rows [[label, value],...], takeaway, source"""
    s, c = _ctx()
    header(c, "Investing Lesson  ·  #%02d" % number, L["title"], L["subtitle"])
    y = 360
    y = para(c, 70, y, L["body"], 31, W - 140, INK, "med", 1.34)
    rows = L.get("rows") or []
    if rows:
        y += 12
        bh = 95 + 62 * len(rows)
        rr(c, 70, y, W - 140, bh, 22, WHITE)
        text(c, 110, y + 58, (L.get("rows_title") or "EXAMPLE").upper(), 22, GOLD, "semi")
        yy = y + 118
        for i, (a, b) in enumerate(rows):
            last = (i == len(rows) - 1) and L.get("highlight_last", True)
            bs = fit(c, b, 38 if last else 32, 420, "black" if last else "xb")
            text(c, W - 110, yy, b, bs, GREEN, "black" if last else "xb", "r")
            avail = W - 220 - tw(c, b, bs, "black" if last else "xb") - 30
            text(c, 110, yy, a, fit(c, a, 30, avail, "xb" if last else "semi"), INK, "xb" if last else "semi")
            yy += 62
        y += bh + 20
    lines = wrap(c, L["takeaway"], 28, W - 220, "med")
    th = 80 + 36 * len(lines)
    th = min(th, 1050 - y)
    rr(c, 70, y, W - 140, th, 22, GREEN)
    text(c, 110, y + 52, "TAKEAWAY", 22, GOLD, "semi")
    yy = y + 92
    for ln in lines:
        text(c, 110, yy, ln, 28, WHITE, "med"); yy += 36
    footer(c, (L.get("source") + ". " if L.get("source") else "") + "Education, not financial advice.")
    s.write_to_png(path)
    return y + th  # bottom, for layout checks
