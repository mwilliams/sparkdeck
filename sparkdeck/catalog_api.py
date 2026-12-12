"""Catalog JSON for the config UI (metric definitions + current values)."""
from .store import METRICS


def catalog_payload(key_styles):
    return {
        "metrics": [{k: v for k, v in m.items()} for m in METRICS],
        "key_styles": key_styles,
    }
