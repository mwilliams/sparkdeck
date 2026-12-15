"""Auto page selection: score every page by how interesting it currently is.

The deck loop asks choose_page() once per tick; it returns the index of the
page that should take the screen, or None to stay put. Hysteresis (FLOOR +
MARGIN) plus the dwell gate in deck_loop keep the screen from flapping.
Pages without a scorer here (e.g. the Engine overview) are manual-only.
"""

FLOOR = 3.0     # a page must be at least this interesting to be shown
MARGIN = 2.0    # candidate must beat the current page by this much
DWELL = 20.0    # minimum seconds between automatic switches


def _hermes(v, t):
    """Gateway story: gateway down, or the Hermes agent is actively decoding."""
    score = 0.0
    if v.get("gw.status") is False:
        score += 12.0
    streams = v.get("eng.streams") or 0
    if v.get("eng.decode") and streams <= 1 and not (v.get("eng.waiting") or 0):
        score += 5.0 + min((v.get("eng.tps") or 0) / 50.0, 1.0) * 2.0
    return score


def _inference(v, t):
    """Serving story: engine offline, or batch-scale request load."""
    if v.get("eng.online") is False:
        return 10.0
    score = 0.0
    streams = v.get("eng.streams") or 0
    if streams >= 2:
        score += min((streams - 1) * 3.0, 9.0)
    if (v.get("eng.waiting") or 0) > 0:
        score += 5.0
    return score


def _spark(v, t):
    score = 0.0
    cpu = v.get("sys.cpu") or 0
    if cpu > 75:
        score += min((cpu - 75) / 8.0, 5.0)
    load = v.get("sys.load") or 0
    if load > 6:
        score += min((load - 6) / 6.0, 4.0)
    mem = v.get("sys.mem") or 0
    if mem > 90:
        score += min((mem - 90) / 4.0, 5.0)
    memavail = v.get("sys.memavail")
    if memavail is not None and memavail < 8:
        score += 4.0
    if (v.get("sys.cputemp") or 0) > 85:
        score += 3.0
    return score


def _gpu(v, t):
    score = 0.0
    throttle = t.get("sys.throttle")
    if throttle and throttle != "No active limits":
        score += 9.0
    temp = v.get("sys.gputemp") or 0
    if temp > 75:
        score += min((temp - 75) / 3.0, 6.0)
    if ((v.get("sys.gpu") or 0) > 80
            and not (v.get("eng.streams") or 0) and not v.get("eng.decode")):
        score += 4.0  # GPU busy without engine load = something else is computing
    return score


def _network(v, t):
    score = 0.0
    rate = max(v.get("sys.netdown") or 0, v.get("sys.netup") or 0)  # Mbit/s
    if rate > 250:
        score += 6.0
    elif rate > 50:
        score += 3.0
    if (v.get("gw.failrate") or 0) > 0 or (v.get("gw.failure") or 0) > 0:
        score += 7.0
    latency = v.get("gw.latency") or 0
    if latency > 800:
        score += 6.0
    elif latency > 200:
        score += 3.0
    if (v.get("gw.jitter") or 0) > 30:
        score += 3.0
    return score


def _disk(v, t):
    score = 0.0
    iowait = v.get("disk.iowait") or 0
    if iowait > 10:
        score += min((iowait - 10) / 8.0, 6.0)
    used = v.get("disk.used") or 0
    if used > 90:
        score += 6.0
    elif used > 80:
        score += 3.0
    hours = v.get("disk.hours")
    if hours is not None:
        if hours < 24:
            score += 6.0
        elif hours < 72:
            score += 3.0
    if max(v.get("disk.read") or 0, v.get("disk.write") or 0) > 200:
        score += 3.0
    return score


_SCORES = {"hermes": _hermes, "inference": _inference, "spark": _spark,
           "gpu": _gpu, "network": _network, "disk": _disk}


def page_scores(pages, store):
    values, texts = store.values, store.texts
    scores = []
    for page in pages:
        identity = (page.get("panel_id") or page.get("name", "")).lower()
        scorer = _SCORES.get(identity)
        scores.append(scorer(values, texts) if scorer else 0.0)
    return scores


def choose_page(pages, store, current):
    """Index of the page that should take the screen, or None to stay."""
    scores = page_scores(pages, store)
    if not scores:
        return None
    best = max(range(len(scores)), key=scores.__getitem__)
    if scores[best] >= FLOOR and scores[best] > scores[min(current, len(scores) - 1)] + MARGIN:
        return best
    return None