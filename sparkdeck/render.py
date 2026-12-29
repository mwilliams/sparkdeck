"""PIL renderer: draws key tiles, dial faces and the touch strip ticker.

Same code feeds the real device (120x120 / 800x100 JPEG) and the web UI mock.
"""
import math
import re
import time

from PIL import Image, ImageDraw, ImageFont

from .store import CATALOG

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

GREEN = (34, 197, 94)
AMBER = (255, 214, 77)
RED = (239, 68, 68)
BLUE = (56, 152, 236)
GREY = (130, 138, 150)
LABEL = (216, 224, 236)
WHITE = (240, 242, 245)
BG = (12, 13, 18)

THEMES = {
    "neon": ((11, 19, 30), (36, 75, 99), (56, 231, 247), (233, 68, 200)),
    "amber": ((26, 20, 13), (76, 54, 26), (255, 196, 92), (213, 147, 70)),
    "glacier": ((12, 20, 33), (45, 67, 104), (167, 208, 255), (120, 132, 255)),
}


THEME_LABELS = {"neon": "Neon Grid", "amber": "Amber Terminal", "glacier": "Glacier"}


PALETTE_FIELDS = ("panel", "border", "accent", "detail")


def palette_for(page):
    palette = page.get("palette")
    return {"preset": page.get("theme", "neon"),
            **(palette if isinstance(palette, dict) else {})}


def theme_colors(theme):
    if not isinstance(theme, dict):
        return THEMES.get(theme, THEMES["neon"]) if isinstance(theme, str) else THEMES["neon"]
    name = theme.get("preset")
    preset = THEMES.get(name, THEMES["neon"]) if isinstance(name, str) else THEMES["neon"]
    colors = []
    for field, default in zip(PALETTE_FIELDS, preset):
        value = theme.get(field)
        if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            colors.append(tuple(int(value[i:i+2], 16) for i in (1, 3, 5)))
        else:
            colors.append(default)
    return tuple(colors)


def themed(item, page):
    return {**item, "theme": palette_for(page)}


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


def blend(a, b, fraction):
    fraction = max(0.0, min(1.0, fraction))
    return tuple(round(x + (y - x) * fraction) for x, y in zip(a, b))


def swipe_frame(old, new, t, next_dir=True):
    """One frame of a horizontal page swipe: old exits, new enters.

    t in [0, 1]; next_dir True slides left (old exits left, new enters from
    the right), False slides right. The two pastes tile the full width at
    every t, so no background shows through the seam.
    """
    w, h = old.size
    canvas = Image.new(old.mode, old.size)
    off = int(round(t * w))
    if next_dir:
        canvas.paste(old, (-off, 0))
        canvas.paste(new, (w - off, 0))
    else:
        canvas.paste(old, (off, 0))
        canvas.paste(new, (off - w, 0))
    return canvas


def metric_limits(mid, cfg=None):
    meta = CATALOG.get(mid, {})
    cfg = cfg or {}
    warn, critical = cfg.get("warn", meta.get("warn")), cfg.get("critical", meta.get("alert"))
    invert = meta.get("invert", False)
    if not all(isinstance(value, (int, float)) and math.isfinite(value)
               for value in (warn, critical)) or (warn <= critical if invert else warn >= critical):
        warn, critical = meta.get("warn"), meta.get("alert")
    return warn, critical, invert


def threshold_color(mid, value, custom=None, cfg=None):
    if value is None:
        return GREY
    if isinstance(custom, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", custom):
        return tuple(int(custom[i:i + 2], 16) for i in (1, 3, 5))
    warn, critical, invert = metric_limits(mid, cfg)
    if warn is None or critical is None or not isinstance(value, (int, float)):
        return BLUE
    sign = -1 if invert else 1
    v, warn, critical = value * sign, warn * sign, critical * sign
    if v >= warn:
        return blend(AMBER, RED, (v - warn) / (critical - warn))
    return blend(GREEN, AMBER, 1 + (v - warn) / (critical - warn))


def metric_color(mid, value, cfg, accent):
    color = threshold_color(mid, value, cfg.get("color"), cfg)
    return accent if color == BLUE and not cfg.get("color") else color


def _value_text(mid, store, cfg=None):
    with store._lock:
        raw = store.values.get(mid)
        txt = store.texts.get(mid)
    override = (cfg or {}).get("text")
    if override:
        return override, raw, txt
    meta = CATALOG.get(mid) or {}
    if meta.get("kind") == "text" or meta.get("kind") == "bool":
        if meta.get("kind") == "bool" and raw is not None:
            t = meta.get("texts", {})
            return (t.get("on") if raw else t.get("off")), raw, txt
        return txt or "-", raw, txt
    mode = (cfg or {}).get("mode", "live")
    if mode in ("peak", "avg"):
        history = store.hist(mid, (cfg or {}).get("window", 60))
        raw = (max(history) if mode == "peak" else sum(history) / len(history)) if history else None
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


def _label(draw, x, y, w, label, color=LABEL):
    scale = w / KEY_W
    text, font = _fit_text(draw, label.upper(), w - 24 * scale, max(8, round(15 * scale)))
    draw.text((x + w / 2, y), text, font=font, fill=color, anchor="mt")


def _key_fraction(raw, meta, cfg):
    lo, hi = meta.get("lo", 0), meta.get("hi", 1)
    custom_lo, custom_hi = cfg.get("lo", lo), cfg.get("hi", hi)
    if all(isinstance(v, (int, float)) and math.isfinite(v)
           for v in (custom_lo, custom_hi)) and custom_hi > custom_lo:
        lo, hi = custom_lo, custom_hi
    return max(0.0, min(1.0, (float(raw) - lo) / max(hi - lo, 1e-9)))


def draw_load_indicator(draw, mid, raw, text, unit, style, cfg, s, panel, border, accent):
    meta = CATALOG.get(mid, {})
    numeric = isinstance(raw, (int, float)) and math.isfinite(raw)
    fraction = _key_fraction(raw, meta, cfg) if numeric else 0
    color = metric_color(mid, raw, cfg, accent)
    if style == "fill":
        x0, y0, x1, y1 = (value * s for value in (14, 36, 106, 101))
        draw.rounded_rectangle((x0, y0, x1, y1), radius=7*s,
                               fill=blend(panel, BG, .45), outline=border)
        top = y1 - (y1 - y0 - 4*s) * fraction
        if fraction > 0:
            for y in range(round(top), round(y1 - 2*s)):
                depth = (y - top) / max(y1 - top, 1)
                draw.line((x0 + 2*s, y, x1 - 2*s, y),
                          fill=blend(color, panel, .35 + .5*depth))
            draw.line((x0 + 2*s, top, x1 - 2*s, top), fill=color, width=max(1, round(2*s)))
        center = 67
    elif style == "needle":
        cx, cy, radius = 60*s, 80*s, 38*s
        bounds = (cx-radius, cy-radius, cx+radius, cy+radius)
        draw.arc(bounds, 180, 360, fill=border, width=max(1, round(6*s)))
        if fraction > 0:
            draw.arc(bounds, 180, 180+180*fraction, fill=color, width=max(1, round(5*s)))
        for tick in range(9):
            angle = math.pi * (1 + tick/8)
            points = tuple((cx + math.cos(angle)*r*s, cy + math.sin(angle)*r*s) for r in (32, 35))
            draw.line(points, fill=LABEL)
        if numeric:
            angle = math.pi * (1 + fraction)
            tip = cx + math.cos(angle)*30*s, cy + math.sin(angle)*30*s
            draw.line((cx, cy, *tip), fill=color, width=max(1, round(2*s)))
            draw.ellipse((cx-3*s, cy-3*s, cx+3*s, cy+3*s), fill=color)
        center = 96
    else:
        for i in range(10):
            x, height = (13 + i*9.5)*s, (12 + i*3)*s
            top, bottom = 102*s - height, 102*s
            lit = fraction > i/10
            shade = blend(color, panel, .35) if lit else blend(border, panel, .25)
            draw.rounded_rectangle((x, top, x+6*s, bottom), radius=s, fill=shade)
            if lit:
                draw.line((x+s, top+s, x+5*s, top+s), fill=color, width=max(1, round(2*s)))
        center = 47
    value = text + (unit if unit == "%" else f" {unit}" if unit else "")
    value, font = _fit_text(draw, value, 94*s, round((23 if style == "needle" else 30)*s), bold=True)
    if style == "fill":
        draw.text((60*s, center*s + s), value, font=font, fill=BG, anchor="mm")
    draw.text((60*s, center*s), value, font=font, fill=WHITE, anchor="mm")


# --------------------------------------------------------------------------- keys

def draw_key(store, mid, cfg=None, size=KEY_W):
    cfg = cfg or {}
    style = cfg.get("style", "number")
    img = Image.new("RGB", (size, size), BG)
    d = ImageDraw.Draw(img)
    label = cfg.get("label") or (CATALOG.get(mid) or {}).get("label", mid or "Metric")
    text, raw, _ = _value_text(mid, store, cfg)
    unit = (CATALOG.get(mid) or {}).get("unit", "")

    s = size / KEY_W
    panel, border, accent, secondary = theme_colors(cfg.get("theme"))
    color = metric_color(mid, raw, cfg, accent)
    d.polygon([(3*s, 3*s), (105*s, 3*s), (117*s, 15*s), (117*s, 117*s),
               (15*s, 117*s), (3*s, 105*s)], fill=panel, outline=border)
    for y in range(round(31*s), round(108*s)):
        edge = max(7*s, y - 97*s)
        d.line((edge, y, size - 7*s, y),
               fill=blend(panel, (4, 8, 13), (y / s - 31) / 117))
    d.line([(6*s, 37*s), (6*s, 26*s), (17*s, 26*s)],
           fill=secondary, width=max(1, round(2*s)))
    d.line([(102*s, 114*s), (114*s, 114*s), (114*s, 101*s)], fill=secondary)
    d.rounded_rectangle((44 * s, 27 * s, 76 * s, 29 * s), radius=s, fill=color)
    _label(d, 0, 8 * s, size, str(label))
    text = str(text or "–")

    if style == "uptime":
        online, _, _ = _value_text("eng.online", store)
        uptime, _, _ = _value_text("eng.uptime", store)
        indicator = {
            "ONLINE": ((68, 255, 145), (14, 64, 41)),
            "OFFLINE": ((255, 102, 110), (74, 25, 32)),
        }
        status = online if online in indicator else "CHECKING"
        foreground, background = indicator.get(status, (LABEL, border))
        d.rounded_rectangle((10*s, 39*s, 110*s, 70*s), radius=7*s,
                            fill=background, outline=foreground)
        d.ellipse((17*s, 50*s, 25*s, 58*s), fill=foreground)
        value, font = _fit_text(d, status, 72*s, round(16*s), bold=True)
        d.text((65*s, 54*s), value, font=font, fill=foreground, anchor="mm")
        value, font = _fit_text(d, uptime if status == "ONLINE" else "—", 102*s,
                                round(24*s), bold=True)
        d.text((size/2, 92*s), value, font=font, fill=WHITE, anchor="mm")
    elif style in ("segments", "needle", "fill"):
        draw_load_indicator(d, mid, raw, text, unit, style, cfg, s, panel, border, accent)
    elif style == "heatmap":
        window = cfg.get("window", 60)
        seconds = window if window in (60, 300, 900) else 60
        buckets = [None] * 12
        invert = metric_limits(mid, cfg)[2]
        cutoff = time.monotonic() - seconds
        for stamp, value in store.series(mid, seconds):
            index = min(11, max(0, int((stamp - cutoff) * 12 / seconds)))
            current = buckets[index]
            if current is None or (value < current if invert else value > current):
                buckets[index] = value
        value, font = _fit_text(d, text, size - 16*s, int(31*s), bold=True)
        d.text((size/2, 36*s), value, font=font, fill=color, anchor="mt")
        for i, sample in enumerate(buckets):
            shade = border if sample is None else metric_color(mid, sample, cfg, accent)
            if sample is not None and metric_limits(mid, cfg)[0] is None:
                shade = blend(panel, shade, .25 + .75 * _key_fraction(sample, CATALOG.get(mid, {}), cfg))
            d.rounded_rectangle(((8+i*9)*s, 78*s, (14+i*9)*s, 91*s), radius=s, fill=shade)
        mode = cfg.get("mode", "live")
        d.text((size/2, 98*s), f"{seconds//60}M · {mode.upper()}",
               font=_font(max(8, int(11*s))), fill=LABEL, anchor="mt")
    elif style == "split":
        second = cfg.get("secondary") or "sys.gpupower"
        second_label = (CATALOG.get(second) or {}).get("label", second)
        second_text, _, _ = _value_text(second, store)
        for value, y, font_size, shade in (
            (text, 35, 33, color),
            (second_label.upper(), 74, 11, LABEL),
            (second_text, 89, 18, accent),
        ):
            value, font = _fit_text(d, value, size - 16*s, int(font_size*s), bold=True)
            d.text((size/2, y*s), value, font=font, fill=shade, anchor="mt")
    elif style == "bar" and isinstance(raw, (int, float)):
        meta = CATALOG.get(mid) or {}
        frac = _key_fraction(raw, meta, cfg)
        text, f = _fit_text(d, text, size - 16 * s, int(34 * s), bold=True)
        tw = d.textlength(text, font=f)
        d.text(((size - tw) / 2, 30 * s), text, font=f, fill=WHITE)
        d.rounded_rectangle((14 * s, 92 * s, size - 14 * s, 104 * s),
                            radius=6 * s, fill=(40, 44, 52))
        if frac > 0:
            start, end = ((106 - 92 * frac, 106) if cfg.get("direction") == "left"
                          else (14, 14 + 92 * frac))
            d.rounded_rectangle((start * s, 92 * s, end * s, 104 * s),
                                radius=6 * s, fill=blend(color, panel, .24))
            d.line((start*s, 94*s, end*s, 94*s), fill=color, width=max(1, round(2*s)))
    elif style == "ring" and isinstance(raw, (int, float)):
        meta = CATALOG.get(mid) or {}
        frac = _key_fraction(raw, meta, cfg)
        cx, cy, r = size / 2, 65 * s, 31 * s
        d.arc([cx - r, cy - r, cx + r, cy + r], 135, 405, fill=(40, 44, 52), width=int(9 * s))
        end = 135 + 270 * frac
        if frac > 0.005:
            d.arc([cx - r, cy - r, cx + r, cy + r], 135, end,
                  fill=blend(color, panel, .25), width=max(1, round(9*s)))
            d.arc([cx - r, cy - r, cx + r, cy + r], 135, end,
                  fill=color, width=max(1, round(3*s)))
        text, f = _fit_text(d, text, 49 * s, int(26 * s), bold=True)
        tw = d.textlength(text, font=f)
        d.text((cx - tw / 2, cy - 14 * s), text, font=f, fill=WHITE)
        if unit:
            fu = _font(int(13 * s))
            tw = d.textlength(unit, font=fu)
            d.text((cx - tw / 2, cy + 12 * s), unit, font=fu, fill=LABEL)
    elif style == "sparkline":
        hist = store.hist(mid, cfg.get("window", 60))
        if len(hist) > 64:
            hist = [max(hist[i*len(hist)//64:(i+1)*len(hist)//64]) for i in range(64)]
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
            trace = [(start, end, metric_color(mid, sample, cfg, accent))
                     for start, end, sample in zip(pts, pts[1:], hist[1:])]
            for start, end, shade in trace:
                d.polygon((start, end, (end[0], 107*s), (start[0], 107*s)),
                          fill=blend(panel, shade, .24))
            for limit, shade in zip(metric_limits(mid, cfg)[:2], (AMBER, RED)):
                if limit is not None and lo <= limit <= hi:
                    y = 106*s - 45*s*(limit-lo)/max(hi-lo, 1e-9)
                    for x in range(round(8*s), round(size-8*s), max(2, round(7*s))):
                        d.line((x, y, x+3*s, y), fill=blend(panel, shade, .45))
            for start, end, shade in trace:
                d.line((*start, *end), fill=shade, width=max(1, round(2*s)))
    elif style == "status":
        status_color = GREY if raw is None else GREEN if raw else RED
        face = blend(panel, status_color, .12)
        outline = blend(border, status_color, .35)
        d.rounded_rectangle((11*s, 39*s, 109*s, 106*s), radius=9*s,
                            fill=face, outline=outline)
        value, font = _fit_text(d, text, 88*s, round(39*s), bold=True)
        left, _, right, _ = d.textbbox((0, 0), value, font=font, anchor="mm")
        x = size/2 - (left + right)/2
        d.text((x, 66*s), value, font=font, fill=WHITE, anchor="mm")
        d.rounded_rectangle((45*s, 91*s, 75*s, 95*s), radius=2*s, fill=status_color)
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
            d.text((size - d.textlength(unit, font=fu) - 8 * s, 88 * s), unit, font=fu, fill=LABEL)
    return img


# --------------------------------------------------------------------------- per-stream keys

def _stream_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _stream_tokens(value):
    if not _stream_number(value):
        return "—"
    value = max(0, int(value))
    return f"{value / 1000:.1f}k" if value >= 1000 else str(value)


def _stream_ttft(value):
    if not _stream_number(value) or value < 0:
        return "—"
    return f"{value:.0f}ms" if value < 1000 else f"{value / 1000:.2f}s"


def draw_stream_key(stream, slot, size=KEY_W, theme="neon"):
    """Draw one stable button for an active engine request (or an idle slot)."""
    img = Image.new("RGB", (size, size), BG)
    d = ImageDraw.Draw(img)
    s = size / KEY_W
    panel, border, accent, secondary = theme_colors(theme)
    state = (stream or {}).get("state", "idle")
    color = GREEN if state == "decode" else AMBER if state in ("prefill", "queued") else GREY
    if state == "error":
        color = RED
    d.polygon([(3*s, 3*s), (105*s, 3*s), (117*s, 15*s), (117*s, 117*s),
               (15*s, 117*s), (3*s, 105*s)], fill=panel, outline=border)
    for y in range(round(31*s), round(108*s)):
        edge = max(7*s, y - 97*s)
        d.line((edge, y, size - 7*s, y),
               fill=blend(panel, (4, 8, 13), (y / s - 31) / 117))
    d.line([(6*s, 37*s), (6*s, 26*s), (17*s, 26*s)], fill=secondary,
           width=max(1, round(2*s)))
    d.line([(102*s, 114*s), (114*s, 114*s), (114*s, 101*s)], fill=secondary)
    d.rounded_rectangle((44*s, 27*s, 76*s, 29*s), radius=s, fill=color)
    _label(d, 0, 8*s, size, f"S{slot + 1}", color=LABEL)

    if stream is None:
        value, font = _fit_text(d, "IDLE", 96*s, round(22*s), bold=True)
        d.text((60*s, 51*s), value, font=font, fill=GREY, anchor="mm")
        value, font = _fit_text(d, "NO STREAM", 96*s, round(10*s))
        d.text((60*s, 88*s), value, font=font, fill=LABEL, anchor="mm")
        return img

    tps = stream.get("decode_tok_s")
    value = f"{tps:.1f}" if _stream_number(tps) and tps >= 0 else "—"
    value, font = _fit_text(d, value, 100*s, round(32*s), bold=True)
    d.text((60*s, 45*s), value, font=font, fill=color, anchor="mm")
    unit = "tok/s" if value != "—" else str(state).upper()
    unit, font = _fit_text(d, unit, 100*s, round(11*s))
    d.text((60*s, 66*s), unit, font=font, fill=LABEL, anchor="mm")
    ttft, font = _fit_text(d, "TTFT " + _stream_ttft(stream.get("ttft_ms")),
                           100*s, round(10*s))
    d.text((60*s, 83*s), ttft, font=font, fill=LABEL, anchor="mm")
    context, font = _fit_text(d, "CTX " + _stream_tokens(stream.get("prompt_tokens")),
                              100*s, round(10*s))
    d.text((60*s, 99*s), context, font=font, fill=accent, anchor="mm")
    return img


def stream_keys(store, page_cfg):
    """Return all eight physical keys, preserving each request's assigned slot."""
    snapshot = store.stream_snapshot()
    by_slot = {item["slot"]: item for item in snapshot["streams"]}
    theme = palette_for(page_cfg)
    return [draw_stream_key(by_slot.get(slot), slot, theme=theme) for slot in range(8)]


# --------------------------------------------------------------------------- dials

def draw_dial(store, mid, cfg=None, size=KEY_W):
    """Dial face mock: ring gauge + value (the real deck gets set_dial_ring segments)."""
    cfg = cfg or {}
    panel, border, accent, _ = theme_colors(cfg.get("theme"))
    img = Image.new("RGB", (size, size), panel)
    d = ImageDraw.Draw(img)
    meta = CATALOG.get(mid) or {}
    text, raw, _ = _value_text(mid, store, cfg)
    color = metric_color(mid, raw, cfg, accent)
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
        d.arc([cx - r, cy - r, cx + r, cy + r], a0, a1, fill=color if lit else border, width=7)
    f = _font(int(22 * (size / KEY_W)), bold=True)
    tw = d.textlength(text, font=f)
    d.text((cx - tw / 2, cy - 12), text, font=f, fill=WHITE)
    fu = _font(int(12 * (size / KEY_W)))
    lab = meta.get("label", mid).upper()
    tw = d.textlength(lab, font=fu)
    d.text((cx - tw / 2, cy + 12), lab, font=fu, fill=LABEL)
    return img


def draw_dial_segment(store, mid, cfg=None, width=STRIP_W // 4, height=STRIP_H):
    """Compact dial face for one 200x100 touchscreen segment of the real Stream Deck+.

    The Plus has NO LED ring on its knobs (unlike the Studio) — the only place a
    dial's gauge can appear is the touchscreen segment above the knob, so the
    ring is drawn into the image itself.
    """
    cfg = cfg or {}
    panel, border, accent, _ = theme_colors(cfg.get("theme"))
    img = Image.new("RGB", (width, height), panel)
    d = ImageDraw.Draw(img)
    meta = CATALOG.get(mid) or {}
    text, raw, _ = _value_text(mid, store, cfg)
    color = metric_color(mid, raw, cfg, accent)
    frac = 0.0
    if raw is not None and isinstance(raw, (int, float)):
        frac = max(0.0, min(1.0, (float(raw) - meta.get("lo", 0)) /
                            max(meta.get("hi", 1) - meta.get("lo", 0), 1e-9)))
    compact = height < 65
    cx, cy = (32 if compact else 46), height // 2
    r = min(32, (height - 10) // 2)
    for i in range(24):
        a0 = 90 + i * 15 + 2
        a1 = a0 + 11
        lit = i / 24 < frac
        d.arc([cx - r, cy - r, cx + r, cy + r], a0, a1,
              fill=color if lit else border, width=4 if compact else 5)
    value, font = _fit_text(d, text, 2 * r - 9, 15 if compact else 17, bold=True)
    d.text((cx, cy), value, font=font, fill=WHITE, anchor="mm")
    label_x = 64 if compact else 92
    lab, font = _fit_text(d, meta.get("label", mid).upper(), width - label_x - 8, 13)
    d.text((label_x, cy - 12), lab, font=font, fill=LABEL)
    unit = meta.get("unit", "")
    if unit and meta.get("kind") == "num":
        d.text((label_x, cy + 5), unit, font=_font(11), fill=LABEL)
    return img


def draw_page_navigation(draw, navigation, width, height, theme, inference_offline=False):
    panel, border, accent, secondary = theme_colors(theme)
    draw.rectangle((0, 0, width, height), fill=panel)
    draw.line((0, height - 1, width, height - 1), fill=border)
    if inference_offline:
        border, accent = (86, 23, 32), (255, 139, 145)
    draw.rounded_rectangle((width * .32, 2, width * .68, height - 3),
                           radius=5, fill=border)
    previous, current, following = navigation
    if inference_offline:
        # Preserve the page name and suppress temporary dial feedback during an outage.
        current = current.split(" · ", 1)[0] + " · INFERENCE OFFLINE"
    entries = (
        (width * .16, f"←  {previous}", LABEL),
        (width / 2, current, accent),
        (width * .84, f"{following}  →", LABEL),
    )
    for x, label, color in entries:
        text, font = _fit_text(draw, label, width * .28, 14, bold=True)
        draw.text((x, height / 2 - 1), text, font=font, fill=color, anchor="mm")
    draw.line((width * .47, height - 1, width * .53, height - 1), fill=secondary)


def compose_real_strip(store, strip_img, dial_pairs, navigation=None):
    """Compose the 800×100 Plus screen with navigation, gauges, and metrics."""
    band = 24
    nav_height = 22 if navigation else 0
    gauge_height = STRIP_H - band
    img = Image.new("RGB", (STRIP_W, STRIP_H), BG)
    for i, (mid, cfg) in enumerate(dial_pairs[:4]):
        seg = draw_dial_segment(store, mid, cfg, STRIP_W // 4, gauge_height - nav_height)
        img.paste(seg, (i * (STRIP_W // 4), nav_height))
    band_img = strip_img if strip_img.height == band else strip_img.resize((STRIP_W, band))
    img.paste(band_img, (0, STRIP_H - band))
    d = ImageDraw.Draw(img)
    d.line([(0, STRIP_H - band), (STRIP_W, STRIP_H - band)], fill=(35, 38, 46))
    if navigation:
        theme = dial_pairs[0][1].get("theme", "neon") if dial_pairs else "neon"
        offline = store.snapshot()["values"].get("eng.online") is False
        draw_page_navigation(d, navigation, STRIP_W, nav_height, theme, inference_offline=offline)
    return img


# --------------------------------------------------------------------------- strip

def strip_items(store, metric_ids, h=STRIP_H, fit_width=None, theme="neon"):
    """Render the strip content. With fit_width, items are justified edge-to-edge."""
    panel, border, accent, secondary = theme_colors(theme)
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
        if color == BLUE:
            color = accent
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
    img = Image.new("RGB", (total, h), panel)
    d = ImageDraw.Draw(img)
    content = sum(segment[4] + pad for segment in segs) + 12 * max(0, len(segs) - 1) - pad
    x = max(8, int((total - content) / 2))
    d.line((0, 0, total - 1, 0), fill=border)
    d.line((0, h - 1, 28, h - 1), fill=secondary)
    for i, (mid, lab, text, color, wv) in enumerate(segs):
        if compact:
            d.text((x, (h - 11) // 2 + 1), lab, font=f_lab, fill=LABEL)
            lw = d.textlength(lab, font=f_lab) + 7
            d.text((x + lw, (h - 16) // 2), text, font=f_val, fill=color)
            x += wv + pad
        else:
            d.text((x, 14), lab, font=f_lab, fill=LABEL)
            d.text((x, 40), text, font=f_val, fill=color)
            x += wv + pad
        if i < len(segs) - 1:
            d.line([(x - pad // 2, 4), (x - pad // 2, h - 4)], fill=(35, 38, 46))
            x += 12
    return img


def draw_strip(store, metric_ids, offset=0, page_name="", h=STRIP_H, theme="neon"):
    """Static (non-scrolling) strip: all items fit the 800px width, scaled down."""
    base = strip_items(store, metric_ids, h=h, fit_width=STRIP_W, theme=theme)
    img = Image.new("RGB", (STRIP_W, h), BG)
    if base.width > STRIP_W:
        base = base.resize((STRIP_W, h), Image.LANCZOS)
    img.paste(base, (0, 0))
    d = ImageDraw.Draw(img)
    if h >= 60 and page_name:
        f = _font(14)
        tw = d.textlength(page_name, font=f)
        d.rectangle([STRIP_W - tw - 20, 8, STRIP_W - 6, 30], fill=(30, 33, 40))
        d.text((STRIP_W - tw - 13, 10), page_name, font=f, fill=LABEL)
    return img


# --------------------------------------------------------------------------- deck mock (web UI)

def compose_display(keys, strip, scale=1):
    """Arrange the rendered LCD surfaces in the Plus's physical order."""
    size, gap = KEY_W * scale, 8 * scale
    width = 4 * size + 3 * gap
    strip_height = round(width * STRIP_H / STRIP_W)
    height = 2 * size + strip_height + 3 * gap
    image = Image.new("RGB", (width, height), BG)
    for i, key in enumerate(keys):
        image.paste(key.resize((size, size), Image.Resampling.LANCZOS),
                    ((i % 4) * (size + gap), (i // 4) * (size + gap)))
    image.paste(strip.resize((width, strip_height), Image.Resampling.LANCZOS),
                (0, 2 * (size + gap)))
    return image


def draw_touchscreen(store, page_cfg, navigation=None):
    band = draw_strip(store, page_cfg.get("strip", []), h=24, theme=palette_for(page_cfg))
    pairs = [(item["metric"], themed(item, page_cfg)) for item in page_cfg["dials"]]
    return compose_real_strip(store, band, pairs, navigation)


def compose_deck(store, page_cfg, scale=2, navigation=None):
    if page_cfg.get("view") == "streams":
        keys = stream_keys(store, page_cfg)
    else:
        keys = [draw_key(store, item["metric"], themed(item, page_cfg))
                for item in page_cfg["keys"]]
    strip = draw_touchscreen(store, page_cfg, navigation)
    return compose_display(keys, strip, scale)
