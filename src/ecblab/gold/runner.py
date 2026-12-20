"""A minimal SQL model runner: dbt's core idea in ~80 lines.

Each Gold table is one SELECT in `models/<name>.sql`. Models refer to other
tables with {{ ref('layer', 'table') }}. The runner:
1. parses the refs to build a dependency graph,
2. orders the models topologically (and refuses cycles),
3. renders each ref to the platform's table name (a Delta path locally,
   catalog.layer.table on Databricks),
4. runs the SELECT and writes the result as a Delta table.

Why SQL files and not PySpark? Dimensional models are set logic; SQL states
them declaratively, analysts can read and review them, and the same files run
on a Databricks SQL warehouse unchanged.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from importlib import resources

from ecblab.lake.core import Lake

log = logging.getLogger(__name__)

REF_RE = re.compile(r"\{\{\s*ref\(\s*'(\w+)'\s*,\s*'(\w+)'\s*\)\s*\}\}")
LAYER = "gold"


@dataclass(frozen=True)
class Model:
    name: str
    sql: str

    @property
    def refs(self) -> set[tuple[str, str]]:
        return {(m[1], m[2]) for m in REF_RE.finditer(self.sql)}

    @property
    def upstream_models(self) -> set[str]:
        """Refs to other Gold models; Silver refs are inputs, not graph nodes."""
        return {t for layer, t in self.refs if layer == LAYER}


def load_models() -> dict[str, Model]:
    folder = resources.files("ecblab.gold") / "models"
    return {
        f.name.removesuffix(".sql"): Model(f.name.removesuffix(".sql"), f.read_text())
        for f in folder.iterdir()
        if f.name.endswith(".sql")
    }


def order(models: dict[str, Model]) -> list[str]:
    for m in models.values():
        missing = m.upstream_models - models.keys()
        if missing:
            raise ValueError(f"{m.name} refers to unknown gold models {sorted(missing)}")
    graph = {name: m.upstream_models for name, m in models.items()}
    try:
        return list(TopologicalSorter(graph).static_order())
    except CycleError as exc:
        raise ValueError(f"dependency cycle: {exc.args[1]}") from exc


def render(sql: str, lake: Lake) -> str:
    return REF_RE.sub(lambda m: lake.sql_ref(m[1], m[2]), sql)


def build_gold(lake: Lake, models: dict[str, Model] | None = None) -> dict[str, int]:
    models = models or load_models()
    counts: dict[str, int] = {}
    for name in order(models):
        log.info("gold.%s", name)
        df = lake.spark.sql(render(models[name].sql, lake))
        counts[name] = lake.overwrite(df, LAYER, name)
    return counts
