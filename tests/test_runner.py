"""SQL model runner: refs, ordering, rendering. No Spark needed."""
import pytest

from ecblab.gold.runner import Model, load_models, order, render


class FakeLake:
    def sql_ref(self, layer, table):
        return f"{layer}__{table}"


def test_refs_are_parsed_and_only_gold_refs_are_graph_edges():
    m = Model("x", "SELECT * FROM {{ ref('silver', 'a') }} JOIN {{ref('gold','b')}} USING (k)")
    assert m.refs == {("silver", "a"), ("gold", "b")}
    assert m.upstream_models == {"b"}


def test_order_puts_dependencies_first():
    models = {
        "fact": Model("fact", "{{ ref('gold', 'dim') }} {{ ref('gold', 'calendar') }}"),
        "dim": Model("dim", "{{ ref('gold', 'calendar') }}"),
        "calendar": Model("calendar", "SELECT 1"),
    }
    assert order(models) == ["calendar", "dim", "fact"]


def test_order_rejects_cycles_and_unknown_models():
    with pytest.raises(ValueError, match="cycle"):
        order({"a": Model("a", "{{ ref('gold', 'b') }}"), "b": Model("b", "{{ ref('gold', 'a') }}")})
    with pytest.raises(ValueError, match="unknown gold models"):
        order({"a": Model("a", "{{ ref('gold', 'missing') }}")})


def test_render_replaces_every_ref():
    sql = "SELECT * FROM {{ ref('silver', 'a') }} JOIN {{ ref('gold', 'b') }}"
    assert render(sql, FakeLake()) == "SELECT * FROM silver__a JOIN gold__b"


def test_packaged_models_form_a_valid_graph():
    models = load_models()
    assert {"dim_meeting", "fact_market_reaction", "meeting_reaction"} <= models.keys()
    ordered = order(models)
    assert ordered.index("dim_president") < ordered.index("dim_meeting") < ordered.index("meeting_reaction")
