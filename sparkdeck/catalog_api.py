"""Catalog JSON for the config UI (metric definitions + current values)."""
from .config import key_style_choices
from .store import METRICS


def catalog_payload(key_styles):
    return {
        "metrics": [{**metric, "styles": key_style_choices(metric["id"], metric["kind"],
                                                           metric.get("vtype"))}
                    for metric in METRICS],
        "key_styles": key_styles,
    }
