"""Spark session and table access that work the same locally and on Databricks.

Locally: Delta tables live under a folder (data/lake/<layer>/<table>).
Databricks: tables live in Unity Catalog as <catalog>.<layer>.<table>.
Pipeline code only ever calls Lake.read / Lake.merge_insert / Lake.overwrite,
so it never knows which one it runs on.
"""
from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from pyspark.sql import DataFrame, SparkSession

log = logging.getLogger(__name__)


def on_databricks() -> bool:
    return "DATABRICKS_RUNTIME_VERSION" in os.environ


def get_spark(app: str = "ecblab") -> SparkSession:
    if on_databricks():
        return SparkSession.builder.getOrCreate()  # the platform owns the session

    from delta import configure_spark_with_delta_pip

    # Python workers must run the same interpreter as the driver, or PySpark
    # refuses ("Python in worker has different version"). Default is `python3`
    # on PATH, which is not necessarily this virtualenv.
    os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
    os.environ.setdefault("PYSPARK_DRIVER_PYTHON", sys.executable)

    builder = (
        SparkSession.builder.master("local[*]")
        .appName(app)
        # Bind to loopback: on some laptops the hostname does not resolve to a
        # local address and the driver cannot open its port.
        .config("spark.driver.bindAddress", "127.0.0.1")
        .config("spark.driver.host", "127.0.0.1")
        .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
        .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.shuffle.partitions", "4")  # small data: 200 default partitions is pure overhead
        .config("spark.ui.enabled", "false")
    )
    spark = configure_spark_with_delta_pip(builder).getOrCreate()
    spark.sparkContext.setLogLevel("WARN")
    return spark


@dataclass(frozen=True)
class Lake:
    spark: SparkSession
    landing_root: str
    base_path: str | None = None  # local mode
    catalog: str | None = None  # Unity Catalog mode

    def __post_init__(self) -> None:
        if (self.base_path is None) == (self.catalog is None):
            raise ValueError("set exactly one of base_path (local) or catalog (Unity Catalog)")

    def landing(self, *parts: str) -> str:
        return "/".join([self.landing_root.rstrip("/"), *parts])

    def _ref(self, layer: str, table: str) -> str:
        if self.catalog:
            return f"{self.catalog}.{layer}.{table}"
        assert self.base_path is not None
        return str(Path(self.base_path, layer, table))

    def sql_ref(self, layer: str, table: str) -> str:
        """How SQL refers to a table: catalog.layer.table, or delta.`/path` locally."""
        if self.catalog:
            return f"`{self.catalog}`.`{layer}`.`{table}`"
        return f"delta.`{self._ref(layer, table)}`"

    def exists(self, layer: str, table: str) -> bool:
        from delta.tables import DeltaTable

        ref = self._ref(layer, table)
        if self.catalog:
            return self.spark.catalog.tableExists(ref)
        return DeltaTable.isDeltaTable(self.spark, ref)

    def read(self, layer: str, table: str) -> DataFrame:
        ref = self._ref(layer, table)
        return self.spark.read.table(ref) if self.catalog else self.spark.read.format("delta").load(ref)

    def overwrite(self, df: DataFrame, layer: str, table: str) -> int:
        """Full rebuild. overwriteSchema lets a deliberate schema change go through."""
        ref = self._ref(layer, table)
        writer = df.write.format("delta").mode("overwrite").option("overwriteSchema", "true")
        writer.saveAsTable(ref) if self.catalog else writer.save(ref)
        n = self.read(layer, table).count()
        log.info("%s.%s rebuilt: %d rows", layer, table, n)
        return n

    def append(self, df: DataFrame, layer: str, table: str) -> None:
        """Append-only log tables (data quality results)."""
        ref = self._ref(layer, table)
        writer = df.write.format("delta").mode("append")
        writer.saveAsTable(ref) if self.catalog else writer.save(ref)

    def merge_insert(self, df: DataFrame, layer: str, table: str, keys: list[str]) -> int:
        """Insert rows whose key is not in the table yet; never update or delete.

        This is what makes Bronze append-only *and* idempotent: re-running the
        load over the same landing files inserts nothing.
        """
        from delta.tables import DeltaTable

        ref = self._ref(layer, table)
        if not self.exists(layer, table):
            writer = df.write.format("delta")
            writer.saveAsTable(ref) if self.catalog else writer.save(ref)
            n = self.read(layer, table).count()
            log.info("%s.%s created: %d rows", layer, table, n)
            return n

        target = DeltaTable.forName(self.spark, ref) if self.catalog else DeltaTable.forPath(self.spark, ref)
        cond = " AND ".join(f"t.`{k}` = s.`{k}`" for k in keys)
        target.alias("t").merge(df.alias("s"), cond).whenNotMatchedInsertAll().execute()
        metrics = target.history(1).select("operationMetrics").first()[0]
        inserted = int(metrics.get("numTargetRowsInserted", 0))
        log.info("%s.%s merged: %d new rows", layer, table, inserted)
        return inserted
