"""Pure generation rules: no database, environment, network or app imports."""

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

RULE_VERSION = "1"
DEMO_DATABASE = "spacos_demo"
CURATION_FLAGS = ("pet_friendly", "family_friendly", "lgbtqia_inclusion", "hidden_gem")
PRICES = (0, 0, 10, 20, 40, 60, 80, 150, 300)


class DemoDataError(ValueError):
    """A safe diagnostic that can be displayed without connection details."""


@dataclass(frozen=True)
class DemoConfig:
    seed: str = "42"
    fill_percent: int = 60

    def __post_init__(self) -> None:
        if not isinstance(self.seed, str) or not self.seed.strip():
            raise ValueError("A seed deve ser um texto nao vazio")
        if type(self.fill_percent) is not int or not 0 <= self.fill_percent <= 100:
            raise ValueError("O percentual deve ser um inteiro entre 0 e 100")


def stable_identity(place: Mapping[str, Any]) -> str:
    """Use provider identities, never names or installation-specific Mongo IDs."""
    keys = place.get("source_keys")
    if (
        not isinstance(keys, list)
        or not keys
        or any(not isinstance(key, str) or not key.strip() for key in keys)
    ):
        raise DemoDataError("Local sem source_keys estaveis; geracao cancelada")
    return min(keys)


def decision(config: DemoConfig, identity: str, field: str, purpose: str) -> int:
    """JSON avoids ambiguous concatenations; SHA-256 is stable across processes."""
    payload = json.dumps(
        [RULE_VERSION, config.seed, identity, field, purpose],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return int.from_bytes(hashlib.sha256(payload).digest(), "big")


def eligible(config: DemoConfig, identity: str, field: str) -> bool:
    return decision(config, identity, field, "presence") % 100 < config.fill_percent


def choose(
    config: DemoConfig, identity: str, field: str, options: Sequence[Any]
) -> Any:
    return options[decision(config, identity, field, "value") % len(options)]


def _object(document: Mapping, name: str) -> Mapping | None:
    # An absent object may be created. Malformed/null parent objects are not fixed.
    value = document.get(name, {})
    return value if isinstance(value, Mapping) else None


def plan_place(place: Mapping[str, Any], config: DemoConfig) -> list[dict]:
    """Each dictionary is an atomic group of missing fields to complement.

    Prices form one group to avoid partial or contradictory prices. An existing
    amount, free-entry flag or source text makes that whole group ineligible.
    Empty strings are preserved: only absent fields and None are considered missing.
    Geography, names, source data, publication and verified status are never mocked.
    """
    identity = stable_identity(place)
    groups = []
    admission = _object(place, "admission")
    if (
        admission is not None
        and all(
            admission.get(key) is None
            for key in ("is_free", "price_min", "price_max", "price_text")
        )
        and admission.get("currency") in (None, "BRL")
        and eligible(config, identity, "admission")
    ):
        price = choose(config, identity, "admission", PRICES)
        values = {
            "admission.is_free": price == 0,
            "admission.price_min": price,
            "admission.price_max": price,
            "admission.price_text": (
                "Entrada gratuita (demonstracao)"
                if price == 0
                else f"R$ {price},00 (demonstracao)"
            ),
        }
        if admission.get("currency") is None:
            values["admission.currency"] = "BRL"
        groups.append(values)

    accessibility = _object(place, "accessibility")
    if accessibility is not None and accessibility.get("declared") is not False:
        for name in ("wheelchair", "adapted_restroom"):
            field = f"accessibility.{name}"
            if accessibility.get(name) is None and eligible(config, identity, field):
                groups.append({field: choose(config, identity, field, (False, True))})
    return groups


def plan_curation(
    place: Mapping[str, Any], curation: Mapping[str, Any], config: DemoConfig
) -> list[dict]:
    identity = stable_identity(place)
    return [
        {field: choose(config, identity, f"curation.{field}", (False, True))}
        for field in CURATION_FLAGS
        if curation.get(field) is None
        and eligible(config, identity, f"curation.{field}")
    ]


def evidence(config: DemoConfig, identity: str, field: str, value: Any) -> dict:
    return {
        "provider": "demo_data",
        "rule_version": RULE_VERSION,
        "seed": config.seed,
        "fill_percent": config.fill_percent,
        "source_key": identity,
        "field": field,
        "value": value,
    }
