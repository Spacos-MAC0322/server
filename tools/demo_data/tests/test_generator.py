from copy import deepcopy

import pytest
from bson.decimal128 import Decimal128

from tools.demo_data.generator import DemoConfig, plan_curation, plan_place


def place(number=1, **fields):
    return {
        "_id": str(number),
        "name": "Espaco real",
        "source_keys": [f"mapas_saas:space:{number}"],
        **fields,
    }


def test_values_follow_source_identity_not_name_id_order_or_other_records():
    first = place(source_keys=["provider:b", "provider:a"])
    second = dict(first, _id="another-installation", name="Nome atualizado")
    second["source_keys"] = list(reversed(first["source_keys"]))
    config = DemoConfig(fill_percent=100)
    expected = (plan_place(first, config), plan_curation(first, {}, config))
    plan_place(place(999), config)
    assert (plan_place(second, config), plan_curation(second, {}, config)) == expected


def test_source_documents_and_real_values_are_preserved():
    original = place(
        admission={"is_free": False, "price_min": 0, "price_text": ""},
        accessibility={"wheelchair": False, "adapted_restroom": True},
    )
    curation = {
        "pet_friendly": False,
        "lgbtqia_inclusion": True,
        "family_friendly": False,
        "hidden_gem": False,
    }
    before = deepcopy((original, curation))
    assert plan_place(original, DemoConfig(fill_percent=100)) == []
    assert plan_curation(original, curation, DemoConfig(fill_percent=100)) == []
    assert (original, curation) == before


@pytest.mark.parametrize(
    "admission",
    [
        {"is_free": True},
        {"is_free": False},
        {"price_min": 20},
        {"price_max": Decimal128("20.00")},
        {"price_text": "Entrada franca"},
        {"price_text": ""},
        {"currency": "USD"},
        None,
        "invalido",
    ],
)
def test_partial_or_malformed_admission_is_not_completed_with_conflicting_prices(
    admission,
):
    plans = plan_place(place(admission=admission), DemoConfig(fill_percent=100))
    assert not any(key.startswith("admission.") for row in plans for key in row)


def test_population_keeps_unknowns_and_covers_free_paid_and_boolean_cases():
    config = DemoConfig()
    price_groups = []
    flags = []
    for number in range(1000):
        candidate = place(number)
        price_groups.extend(
            row for row in plan_place(candidate, config) if "admission.is_free" in row
        )
        flags.extend(row for row in plan_curation(candidate, {}, config))
    # Fixed deterministic sample; these are coverage bounds, not random tests.
    assert 500 < len(price_groups) < 700
    assert 2000 < len(flags) < 2800
    assert {row["admission.price_min"] for row in price_groups} == {
        0,
        10,
        20,
        40,
        60,
        80,
        150,
        300,
    }
    assert {value for row in flags for value in row.values()} == {False, True}
    for row in price_groups:
        assert row["admission.price_min"] == row["admission.price_max"]
        assert row["admission.is_free"] == (row["admission.price_min"] == 0)
        assert row["admission.currency"] == "BRL"


def test_zero_and_full_fill_and_different_seeds():
    candidate = place()
    assert plan_place(candidate, DemoConfig(fill_percent=0)) == []
    assert plan_curation(candidate, {}, DemoConfig(fill_percent=0)) == []
    assert len(plan_place(candidate, DemoConfig(fill_percent=100))) == 3
    assert len(plan_curation(candidate, {}, DemoConfig(fill_percent=100))) == 4
    assert [plan_place(place(i), DemoConfig("42")) for i in range(20)] != [
        plan_place(place(i), DemoConfig("43")) for i in range(20)
    ]


@pytest.mark.parametrize(
    "options",
    [
        {"seed": ""},
        {"seed": "   "},
        {"seed": 42},
        {"fill_percent": -1},
        {"fill_percent": 101},
        {"fill_percent": True},
        {"fill_percent": 0.6},
    ],
)
def test_invalid_configuration_is_rejected(options):
    with pytest.raises(ValueError):
        DemoConfig(**options)


@pytest.mark.parametrize("keys", [None, [], [""], [1], "provider:1"])
def test_invalid_provider_identities_are_rejected(keys):
    with pytest.raises(ValueError, match="source_keys"):
        plan_place(place(source_keys=keys), DemoConfig())


def test_declared_inaccessible_source_is_not_given_synthetic_accessibility():
    plans = plan_place(
        place(accessibility={"declared": False}), DemoConfig(fill_percent=100)
    )
    assert all(not key.startswith("accessibility.") for row in plans for key in row)
