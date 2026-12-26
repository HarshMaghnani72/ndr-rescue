from __future__ import annotations

import copy
import os

import yaml

DEFAULT = {"tone": "friendly", "languages": ["en", "hi", "hinglish", "ta"],
           "allowed_actions": ["reattempt", "address_update", "prepaid", "rto"],
           "reattempt_slots": ["morning", "afternoon", "evening"], "support_line": "our support team", "llm_rewrite": True}


class BrandConfig:
    def __init__(self, path: str | None = None):
        self.default = copy.deepcopy(DEFAULT)
        self.brands: dict = {}
        if path and os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                raw = yaml.safe_load(f) or {}
            self.default.update(raw.get("default") or {})
            self.brands = raw.get("brands") or {}

    def get(self, brand: str | None) -> dict:
        cfg = copy.deepcopy(self.default)
        cfg.update((self.brands.get(brand or "") or {}))
        return cfg

    def allows(self, brand: str | None, action: str) -> bool:
        return action in self.get(brand)["allowed_actions"]
