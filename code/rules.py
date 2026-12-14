"""Read config/sample_rules.yaml and config/pipeline.yaml.

    from rules import RULES, PIPELINE
    RULES["cropland_cell_min_pct"]   # -> 25

RULES maps each rule name to its current value. Loading checks that every rule has a history whose entries carry a
date and a reason, and that the last history value equals the current value, so a rule can't change without a
recorded date and reason.
"""
import datetime as dt
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_RULES_PATH = ROOT / "config/sample_rules.yaml"
PIPELINE_PATH = ROOT / "config/pipeline.yaml"


def load_rules(path=SAMPLE_RULES_PATH):
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    out = {}
    for name, rule in raw.items():
        hist = rule.get("history") or []
        if "value" not in rule or not hist:
            raise ValueError(f"{path}: rule '{name}' needs a value and at least one history entry")
        for h in hist:
            if not isinstance(h.get("date"), dt.date) or not str(h.get("reason", "")).strip() or "value" not in h:
                raise ValueError(f"{path}: rule '{name}' has a history entry without a date, value or reason: {h}")
        if hist[-1]["value"] != rule["value"]:
            raise ValueError(f"{path}: rule '{name}' value {rule['value']!r} differs from its last history entry "
                             f"{hist[-1]['value']!r}; add a dated history entry with a reason")
        out[name] = rule["value"]
    return out


def load_pipeline(path=PIPELINE_PATH):
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


RULES = load_rules()
PIPELINE = load_pipeline()
