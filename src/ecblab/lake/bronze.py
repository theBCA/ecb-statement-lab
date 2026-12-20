"""Bronze: landing files -> Delta tables, as close to the source as possible.

Rules for this layer:
- Every column is kept as delivered (strings for CSV, the full HTML for pages).
- Lineage columns from the landing manifest travel with every row:
  source_sha256, source_url, fetched_at.
- Append-only and idempotent: rows are inserted by a natural key with MERGE,
  so loading the same landing files twice changes nothing.
"""
from __future__ import annotations

import io
from datetime import datetime
from functools import reduce
from pathlib import Path

import openpyxl
from pyspark.sql import DataFrame
from pyspark.sql import functions as F
from pyspark.sql import types as T

from ecblab.ingest.eampd import WINDOW_SHEETS
from ecblab.lake.core import Lake

MANIFEST_SCHEMA = T.StructType(
    [T.StructField(n, T.LongType() if n == "size" else T.StringType())
     for n in ("source", "key", "url", "path", "sha256", "size", "fetched_at")]
)


def _manifest(lake: Lake, source: str) -> DataFrame:
    """Landing manifest as a DataFrame: one row per landed file version.

    Explicit schema: inference would scan the file and guess types, and a
    changed manifest would silently change the table.
    """
    return (
        lake.spark.read.schema(MANIFEST_SCHEMA).json(lake.landing(source, "manifest.jsonl"))
        .select(
            F.col("path").alias("landing_path"),
            F.col("url").alias("source_url"),
            F.col("sha256").alias("source_sha256"),
            F.to_timestamp("fetched_at").alias("fetched_at"),
        )
        # A path can be re-written (open-year refresh). The file on disk is the
        # latest version, so only the latest manifest line describes it.
        .withColumn("_rn", F.row_number().over(_latest_by("landing_path")))
        .filter("_rn = 1")
        .drop("_rn")
    )


def _latest_by(*keys: str):
    from pyspark.sql import Window

    return Window.partitionBy(*keys).orderBy(F.col("fetched_at").desc())


def _relative(col: str, source: str) -> F.Column:
    """Absolute file URI -> path relative to the landing root ('<source>/...')."""
    return F.regexp_extract(F.col(col), rf"({source}/.+)$", 1)


def load_statements(lake: Lake) -> int:
    source = "ecb_statements"
    files = (
        lake.spark.read.format("binaryFile")
        .option("pathGlobFilter", "*.html")
        .load(lake.landing(source))
        .select(_relative("path", source).alias("landing_path"), F.col("content").cast("string").alias("html"))
    )
    df = (
        files.join(_manifest(lake, source), "landing_path", "inner")
        .withColumn("meeting_date", F.to_date(F.regexp_extract("landing_path", r"(\d{4}-\d{2}-\d{2})", 1)))
        .withColumn("_ingested_at", F.current_timestamp())
    )
    return lake.merge_insert(df, "bronze", "statements_raw", keys=["source_sha256"])


def load_market(lake: Lake) -> int:
    source = "ecb_market"
    # One read per series, then union *by name*. Spark's CSV reader applies the
    # FIRST file's header to every file by position, and the YC and EXR files
    # order their columns differently: a single glob read silently shifted
    # OBS_STATUS into TIME_PERIOD for the EXR rows.
    series_dirs = sorted({r.landing_path.split("/")[1] for r in _manifest(lake, source).select("landing_path").collect()})
    parts = [
        lake.spark.read.option("header", True)
        .option("inferSchema", False)  # Bronze keeps strings; typing happens in Silver
        .option("enforceSchema", False)  # validate each file's header against the schema
        .csv(lake.landing(source, name, "*.csv"))
        .select("KEY", "TIME_PERIOD", "OBS_VALUE", "OBS_STATUS", F.col("_metadata.file_path").alias("_file"))
        for name in series_dirs
    ]
    raw = reduce(lambda a, b: a.unionByName(b), parts)
    df = (
        raw.select(
            _relative("_file", source).alias("landing_path"),
            F.regexp_extract("_file", rf"{source}/([^/]+)/", 1).alias("series"),
            F.col("KEY").alias("sdmx_key"),
            F.col("TIME_PERIOD").alias("time_period"),
            F.col("OBS_VALUE").alias("obs_value"),
            F.col("OBS_STATUS").alias("obs_status"),
        )
        .join(_manifest(lake, source), "landing_path", "inner")
        .withColumn("_ingested_at", F.current_timestamp())
    )
    return lake.merge_insert(df, "bronze", "market_raw", keys=["source_sha256", "sdmx_key", "time_period"])


EAMPD_SCHEMA = T.StructType(
    [
        T.StructField("landing_path", T.StringType()),
        T.StructField("sheet", T.StringType()),
        T.StructField("row_num", T.IntegerType()),
        T.StructField("date_raw", T.StringType()),
        T.StructField("instrument", T.StringType()),
        T.StructField("value_raw", T.StringType()),
    ]
)


def read_eampd_rows(path: Path, landing_path: str) -> list[tuple]:
    """Melt the three window sheets into long rows. Pure Python: Spark has no xlsx reader.

    The date column mixes Excel dates and 'dd/mm/yyyy' strings (seen in the
    2025 rows), so dates are kept as text here and parsed in Silver.
    """
    wb = openpyxl.load_workbook(io.BytesIO(path.read_bytes()), read_only=True, data_only=True)
    rows: list[tuple] = []
    for sheet in WINDOW_SHEETS:
        it = wb[sheet].iter_rows(values_only=True)
        header = [h for h in next(it) if h is not None]
        for row_num, row in enumerate(it, start=2):
            if row[0] is None:
                continue
            d = row[0]
            date_raw = d.date().isoformat() if isinstance(d, datetime) else str(d).strip()
            for instrument, value in zip(header[1:], row[1 : len(header)], strict=False):
                rows.append((landing_path, sheet, row_num, date_raw, instrument, None if value is None else str(value)))
    return rows


def load_eampd(lake: Lake) -> int:
    source = "ecb_eampd"
    manifest = _manifest(lake, source)
    rows: list[tuple] = []
    for r in manifest.select("landing_path").collect():
        rows.extend(read_eampd_rows(Path(lake.landing(r.landing_path)), r.landing_path))
    df = (
        lake.spark.createDataFrame(rows, EAMPD_SCHEMA)
        .join(manifest, "landing_path", "inner")
        .withColumn("_ingested_at", F.current_timestamp())
    )
    return lake.merge_insert(df, "bronze", "eampd_raw", keys=["source_sha256", "sheet", "row_num", "instrument"])


def build_bronze(lake: Lake) -> dict[str, int]:
    return {
        "statements_raw": load_statements(lake),
        "market_raw": load_market(lake),
        "eampd_raw": load_eampd(lake),
    }
