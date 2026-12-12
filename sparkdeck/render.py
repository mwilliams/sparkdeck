"""PIL renderer: draws key tiles, dial faces and the touch strip ticker.

Same code feeds the real device (120x120 / 800x100 JPEG) and the web UI mock.
"""
import math

from PIL import Image, ImageDraw, ImageFont

from .store import CATALOG

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

GREEN = (34, 197, 94)
AMBER = (245, 158, 11)
RED = (239, 68, 68)
BLUE = (56, 152, 236)
GREY = (130, 138, 150)
WHITE = (240, 242, 245)
BG = (12, 13, 18)

KEY_W = KEY_H = 120
STRIP_W, STRIP_H = 800, 100
_FONT_CACHE = {}


def _font(size, bold=False):
    key = (size, bold)
    if key not in _FONT_CACHE:
        _FONT_CACHE[key] = ImageFont.truetype(FONT_BOLD if bold else FONT, size)
    return _FONT_CACHE[key]


def _fmt(value, spec):
    if value is None:
        return "-"
    if spec == "short":
        v = float(value)
        for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
            if abs(v) >= div:
                return f"{v / div:.1f}{suf}"
        return f"{v:.0f}"
    if spec:
        return spec % value
    return f"{value:g}"


def threshold_color(mid, value, custom=None):
    if custom:
        c = custom.lstrip("#")
        if len(c) == 6:
            try:
                return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
            except ValueError:
                pass
    meta = CATALOG.get(mid) or {}
    if value is None:
        return GREY
    warn, alert, invert = meta.get("warn"), meta.get("alert"), meta.get("invert")
    if warn is None:
        return BLUE
    try:
        v = float(value)
    except (TypeError, ValueError):
        return BLUE
    if invert:  # lower is worse
        if alert is not None and v <= alert:
            return RED
        return AMBER if v <= warn else GREEN
    if alert is not None and v >= alert:
        return RED
    return AMBER if v >= warn else GREEN


def _value_text(mid, store, cfg=None):
    texts = store.texts if hasattr(store, "texts") else {}
    with store._lock:
        raw = dict(store.values).get(mid)
        txt = dict(store.texts).get(mid)
    override = (cfg or {}).get("text")
    if override:
        return override, raw, txt
    meta = CATALOG.get(mid) or {}
    if meta.get("kind") == "text" or meta.get("kind") == "bool":
        if meta.get("kind") == "bool" and raw is not None:
            t = meta.get("texts", {})
            return (t.get("on") if raw else t.get("off")), raw, txt
        return txt or "-", raw, txt
    return _fmt(raw, meta.get("fmt")), raw, txt


def _fit_text(draw, text, width, size, bold=False):
    text = str(text)
    while size > 8 and draw.textlength(text, font=_font(size, bold)) > width:
        size -= 1
    font = _font(size, bold)
    if draw.textlength(text, font=font) > width:
        low, high = 0, len(text)
        while low < high:
            mid = (low + high + 1) // 2
            if draw.textlength(text[:mid] + "…", font=font) <= width:
                low = mid
            else:
                high = mid - 1
        text = text[:low] + "…"
    return text, font


def _label(draw, x, y, w, label, color=GREY):
    text, font = _fit_text(draw, label.upper(), w - 12, 15)
    draw.text((x + w / 2, y), text, font=font, fill=color, anchor="mt")


def _key_fraction(raw, meta, cfg):
    lo, hi = meta.get("lo", 0), meta.get("hi", 1)
    custom_lo, custom_hi = cfg.get("lo", lo), cfg.get("hi", hi)
    if all(isinstance(v, (int, float)) and math.isfinite(v)
           for v in (custom_lo, custom_hi)) and custom_hi > custom_lo:
        lo, hi = custom_lo, custom_hi
    return max(0.0, min(1.0, (float(raw) - lo) / max(hi - lo, 1e-9)))


# --------------------------------------------------------------------------- keys

def draw_key(store, mid, cfg=None, size=KEY_W):
    cfg = cfg or {}
    style = cfg.get("style", "number")
    img = Image.new("RGB", (size, size), BG)
    d = ImageDraw.Draw(img)
    label = cfg.get("label") or (CATALOG.get(mid) or {}).get("label", mid or "Metric")
    text, raw, _ = _value_text(mid, store, cfg)
    color = threshold_color(mid, raw, cfg.get("color"))
    unit = (CATALOG.get(mid) or {}).get("unit", "")

    s = size / KEY_W
    d.rounded_rectangle((2 * s, 2 * s, size - 3 * s, size - 3 * s),
                        radius=13 * s, fill=(20, 24, 33), outline=(45, 54, 69))
    d.rounded_rectangle((44 * s, 27 * s, 76 * s, 29 * s), radius=s, fill=color)
    _label(d, 0, 8 * s, size, str(label))
    text = str(text or "–")

    if style == "bar" and isinstance(raw, (int, float)):
        meta = CATALOG.get(mid) or {}
        frac = _key_fraction(raw, meta, cfg)
        text, f = _fit_text(d, text, size - 16 * s, int(34 * s), bold=True)
        tw = d.textlength(text, font=f)
        d.text(((size - tw) / 2, 30 * s), text, font=f, fill=WHITE)
        d.rounded_rectangle((14 * s, 92 * s, size - 14 * s, 104 * s),
                            radius=6 * s, fill=(40, 44, 52))
        if frac > 0:
            d.rounded_rectangle((14 * s, 92 * s, (14 + 92 * frac) * s, 104 * s),
                                radius=6 * s, fill=color)
    elif style == "ring" and isinstance(raw, (int, float)):
        meta = CATALOG.get(mid) or {}
        frac = _key_fraction(raw, meta, cfg)
        cx, cy, r = size / 2, 62 * s, 32 * s
        d.arc([cx - r, cy - r, cx + r, cy + r], 135, 405, fill=(40, 44, 52), width=int(9 * s))
        end = 135 + 270 * frac
        if frac > 0.005:
            d.arc([cx - r, cy - r, cx + r, cy + r], 135, end, fill=color, width=int(9 * s))
        text, f = _fit_text(d, text, 49 * s, int(26 * s), bold=True)
        tw = d.textlength(text, font=f)
        d.text((cx - tw / 2, cy - 14 * s), text, font=f, fill=WHITE)
        if unit:
            fu = _font(int(13 * s))
            tw = d.textlength(unit, font=fu)
            d.text((cx - tw / 2, cy + 12 * s), unit, font=fu, fill=GREY)
    elif style == "sparkline":
        hist = store.hist(mid)[-40:]
        text, f = _fit_text(d, text, size - 16 * s, int(24 * s), bold=True)
        tw = d.textlength(text, font=f)
        d.text((size - tw - 8 * s, 34 * s), text, font=f, fill=color)
        if len(hist) > 1:
            hi = max(max(hist), 1e-6)
            lo = min(min(hist), 0)
            pts = []
            n = len(hist)
            for i, v in enumerate(hist):
                x = 8 * s + (size - 16 * s) * i / (n - 1)
                y = 106 * s - (45 * s) * (v - lo) / max(hi - lo, 1e-9)
                pts.append((x, y))
            d.polygon([(pts[0][0], 107 * s), *pts, (pts[-1][0], 107 * s)],
                      fill=tuple(int(channel * 0.28) + 12 for channel in color))
            d.line(pts, fill=color, width=max(1, round(2 * s)))
    elif style == "status":
        meta = CATALOG.get(mid) or {}
        on = bool(raw)
        scolor = GREEN if on else RED
        if raw is None:
            scolor = GREY
        d.ellipse([18 * s, 52 * s, 34 * s, 68 * s], fill=scolor)
        text, f = _fit_text(d, text, size - 52 * s, int(20 * s), bold=True)
        d.text((42 * s, 50 * s), text, font=f, fill=WHITE)
    elif style == "text":
        size_px = int(19 * s)
        words = str(text).split()
        longest = max((d.textlength(w2, font=_font(size_px, bold=True)) for w2 in words), default=0)
        while longest > size - 12 and size_px > 10:
            size_px -= 1
            longest = max((d.textlength(w2, font=_font(size_px, bold=True)) for w2 in words), default=0)
        f = _font(size_px, bold=True)
        lines, cur = [], ""
        for w2 in words:
            trial = (cur + " " + w2).strip()
            if d.textlength(trial, font=f) <= size - 12:
                cur = trial
            else:
                if cur:
                    lines.append(cur)
                cur = w2
        if cur:
            lines.append(cur)
        lines = lines[:3]
        y = 40 * s + (30 * s - len(lines) * 10 * s)
        for ln in lines:
            ln, line_font = _fit_text(d, ln, size - 12, size_px, bold=True)
            d.text((size / 2, y), ln, font=line_font,
                   fill=cfg.get("custom_color") or WHITE, anchor="mt")
            y += 22 * s
    else:  # number
        text, f = _fit_text(d, text, size - 16 * s, int(40 * s), bold=True)
        tw = d.textlength(text, font=f)
        d.text(((size - tw) / 2, 36 * s), text, font=f, fill=color)
        if unit:
            fu = _font(int(14 * s))
            d.text((size - d.textlength(unit, font=fu) - 8 * s, 88 * s), unit, font=fu, fill=GREY)
    return img


# --------------------------------------------------------------------------- dials

def draw_dial(store, mid, cfg=None, size=KEY_W):
    """Dial face mock: ring gauge + value (the real deck gets set_dial_ring segments)."""
    cfg = cfg or {}
    img = Image.new("RGB", (size, size), BG)
    d = ImageDraw.Draw(img)
    meta = CATALOG.get(mid) or {}
    text, raw, _ = _value_text(mid, store, cfg)
    color = threshold_color(mid, raw, cfg.get("color"))
    frac = 0.0
    if raw is not None and isinstance(raw, (int, float)):
        frac = max(0.0, min(1.0, (float(raw) - meta.get("lo", 0)) /
                            max(meta.get("hi", 1) - meta.get("lo", 0), 1e-9)))
    cx, cy, r = size / 2, size / 2, 44 * (size / KEY_W)
    # 24 segments like the hardware ring
    for i in range(24):
        a0 = 90 + i * 15 + 2
        a1 = a0 + 11
        lit = i / 24 < frac
        d.arc([cx - r, cy - r, cx + r, cy + r], a0, a1, fill=color if lit else (35, 38, 46), width=7)
    f = _font(int(22 * (size / KEY_W)), bold=True)
    tw = d.textlength(text, font=f)
    d.text((cx - tw / 2, cy - 12), text, font=f, fill=WHITE)
    fu = _font(int(12 * (size / KEY_W)))
    lab = meta.get("label", mid).upper()
    tw = d.textlength(lab, font=fu)
    d.text((cx - tw / 2, cy + 12), lab, font=fu, fill=GREY)
    return img


def draw_dial_segment(store, mid, cfg=None, width=STRIP_W // 4, height=STRIP_H):
    """Compact dial face for one 200x100 touchscreen segment of the real Stream Deck+.

    The Plus has NO LED ring on its knobs (unlike the Studio) — the only place a
    dial's gauge can appear is the touchscreen segment above the knob, so the
    ring is drawn into the image itself.
    """
    cfg = cfg or {}
    img = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(img)
    meta = CATALOG.get(mid) or {}
    text, raw, _ = _value_text(mid, store, cfg)
    color = threshold_color(mid, raw, cfg.get("color"))
    frac = 0.0
    if raw is not None and isinstance(raw, (int, float)):
        frac = max(0.0, min(1.0, (float(raw) - meta.get("lo", 0)) /
                            max(meta.get("hi", 1) - meta.get("lo", 0), 1e-9)))
    cx, cy, r = 46, height // 2, 32
    for i in range(24):
        a0 = 90 + i * 15 + 2
        a1 = a0 + 11
        lit = i / 24 < frac
        d.arc([cx - r, cy - r, cx + r, cy + r], a0, a1,
              fill=color if lit else (35, 38, 46), width=5)
    f = _font(17, bold=True)
    tw = d.textlength(text, font=f)
    d.text((cx - tw / 2, cy - 10), text, font=f, fill=WHITE)
    lab = meta.get("label", mid).upper()
    fu = _font(13)
    d.text((92, 22), lab, font=fu, fill=GREY)
    unit = meta.get("unit", "")
    if unit and meta.get("kind") == "num":
        d.text((92, 46), unit, font=fu, fill=(90, 96, 110))
    return img


def compose_real_strip(store, strip_img, dial_pairs):
    """Real Stream Deck Plus touchscreen layout, 800x100.

    Top 76px: 4 dial gauges, 200px each (the Plus knobs have no LED ring).
    Bottom 24px: the scrolling ticker band (strip_img is expected pre-rendered
    at that band height by the daemon).
    """
    band = 24
    img = Image.new("RGB", (STRIP_W, STRIP_H), BG)
    for i, (mid, cfg) in enumerate(dial_pairs[:4]):
        seg = draw_dial_segment(store, mid, cfg, STRIP_W // 4, STRIP_H - band)
        img.paste(seg, (i * (STRIP_W // 4), 0))
    band_img = strip_img if strip_img.height == band else strip_img.resize((STRIP_W, band))
    img.paste(band_img, (0, STRIP_H - band))
    d = ImageDraw.Draw(img)
    d.line([(0, STRIP_H - band), (STRIP_W, STRIP_H - band)], fill=(35, 38, 46))
    return img


# --------------------------------------------------------------------------- strip

def strip_items(store, metric_ids, h=STRIP_H, fit_width=None):
    """Render the strip content. With fit_width, items are justified edge-to-edge."""
    compact = h <= 32
    f_val = _font(16 if compact else 34, bold=True)
    f_lab = _font(11 if compact else 15)
    pad = 24 if compact else 44
    dd = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    segs = []
    for mid in metric_ids:
        meta = CATALOG.get(mid) or {}
        text, raw, _ = _value_text(mid, store)
        color = threshold_color(mid, raw)
        lab = meta.get("label", mid).upper()
        unit = meta.get("unit", "")
        if unit and meta.get("kind") == "num":
            text = f"{text} {unit}"
        wv = max(dd.textlength(text, font=f_val),
                 dd.textlength(lab, font=f_lab)) + 4
        if compact:
            wv = dd.textlength(lab, font=f_lab) + dd.textlength(text, font=f_val) + 12
        segs.append((mid, lab, text, color, wv))
    total = int(sum(s[4] + pad * 2 for s in segs) + 40)
    if fit_width:
        if total < fit_width and segs:
            pad += (fit_width - total) // (2 * len(segs))
            total = fit_width
    else:
        total = max(total, STRIP_W * 2)
    img = Image.new("RGB", (total, h), BG)
    d = ImageDraw.Draw(img)
    x = (total - sum(s[4] + pad * 2 for s in segs) - 12 * max(0, len(segs) - 1)) // 2 if fit_width else 20
    for i, (mid, lab, text, color, wv) in enumerate(segs):
        if compact:
            d.text((x, (h - 11) // 2 + 1), lab, font=f_lab, fill=GREY)
            lw = d.textlength(lab, font=f_lab) + 7
            d.text((x + lw, (h - 16) // 2), text, font=f_val, fill=color)
            x += wv + pad
        else:
            d.text((x, 14), lab, font=f_lab, fill=GREY)
            d.text((x, 40), text, font=f_val, fill=color)
            x += wv + pad
        if i < len(segs) - 1:
            d.line([(x - pad // 2, 4), (x - pad // 2, h - 4)], fill=(35, 38, 46))
            x += 12
    return img


def draw_strip(store, metric_ids, offset=0, page_name="", h=STRIP_H):
    """Static (non-scrolling) strip: all items fit the 800px width, scaled down."""
    base = strip_items(store, metric_ids, h=h, fit_width=STRIP_W)
    img = Image.new("RGB", (STRIP_W, h), BG)
    if base.width > STRIP_W:
        base = base.resize((STRIP_W, h), Image.LANCZOS)
    img.paste(base, (0, 0))
    d = ImageDraw.Draw(img)
    if h >= 60 and page_name:
        f = _font(14)
        tw = d.textlength(page_name, font=f)
        d.rectangle([STRIP_W - tw - 20, 8, STRIP_W - 6, 30], fill=(30, 33, 40))
        d.text((STRIP_W - tw - 13, 10), page_name, font=f, fill=GREY)
    return img


# --------------------------------------------------------------------------- deck mock (web UI)

def compose_deck(store, page_cfg, scale=2):
    """Composite mock of the whole deck for the config UI preview."""
    ks = KEY_W * scale
    gap = 8 * scale
    cols, rows = 4, 2
    dial_r_area = ks
    body_w = cols * ks + (cols - 1) * gap
    strip_h = int(STRIP_H * body_w / STRIP_W)
    page_h = strip_h + gap + dial_r_area + gap + rows * (ks + gap) + 16 * scale
    img = Image.new("RGB", (body_w, page_h), (18, 20, 26))
    strip = draw_strip(store, page_cfg.get("strip", []), page_name=page_cfg.get("name", ""))
    img.paste(strip.resize((body_w, strip_h)), (0, 0))
    y = strip_h + gap
    for i in range(4):
        dial = draw_dial(store, page_cfg["dials"][i]["metric"], page_cfg["dials"][i], size=KEY_W)
        img.paste(dial.resize((ks, ks)), (i * (ks + gap), y))
    y += dial_r_area + gap
    for i in range(8):
        kcfg = page_cfg["keys"][i]
        tile = draw_key(store, kcfg["metric"], kcfg, size=KEY_W)
        img.paste(tile.resize((ks, ks)), ((i % 4) * (ks + gap), y + (i // 4) * (ks + gap)))
    return img
