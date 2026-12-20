"""Contract parsing and the pure parts of the engine. No Spark needed."""
import pytest

from ecblab.quality.engine import Contract, check_volume, load_contracts


def test_every_packaged_contract_parses_and_covers_every_table():
    contracts = load_contracts()
    assert len(contracts) == 21
    assert {c.layer for c in contracts.values()} == {"bronze", "silver", "gold"}
    for c in contracts.values():
        assert c.columns, f"{c.table} declares no schema"


@pytest.mark.parametrize("bad, message", [
    ('[[checks]]\nname = "x"\n', "exactly one of"),
    ('[[checks]]\nname = "x"\nunique = ["a"]\nfail_when = "a"\n', "exactly one of"),
    ('[[checks]]\nunique = ["a"]\n', "needs a name"),
    ('[[checks]]\nname = "x"\nunique = ["a"]\nseverity = "fatal"\n', "unknown severity"),
    ('[[checks]]\nname = "x"\nfail_when = "a"\nallow = "b"\n', "allow_reason"),
])
def test_malformed_contracts_fail_at_load_time(bad, message):
    with pytest.raises(ValueError, match=message):
        Contract.parse('table = "silver.t"\n' + bad)


def test_volume_check_thresholds():
    c = Contract.parse('table = "silver.t"\n[volume]\nmax_drop_pct = 5\n')
    assert check_volume(c, 96, 100).passed
    r = check_volume(c, 90, 100)
    assert not r.passed and r.severity == "warn" and "-10.0%" in r.detail
    assert check_volume(c, 500, 100).passed          # growth unlimited unless stated
    assert check_volume(c, 90, None) is None         # first run: nothing to compare


def test_bronze_volume_is_strict():
    c = load_contracts()["bronze.market_raw"]
    r = check_volume(c, 999, 1000)
    assert not r.passed and r.blocking
