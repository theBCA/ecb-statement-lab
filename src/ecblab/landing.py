"""Landing zone: raw bytes exactly as the source served them, plus a manifest.

This is the layer *below* Bronze. Nothing here is parsed or cleaned; if a parser
has a bug next month, we re-parse from these files instead of re-downloading.
In phase 2 Databricks Auto Loader reads this folder into Bronze Delta tables.

Layout:
    <root>/<source>/<key><suffix>       raw file
    <root>/<source>/manifest.jsonl      one JSON line per write (append-only)

Guarantees:
- Atomic writes: a file is written to a temp name and renamed, so a crash never
  leaves a half-written file that looks complete.
- Idempotency: `has()` lets callers skip work already done, so re-running the
  pipeline is safe and cheap.
- Lineage: every file has url, sha256, size and fetch time in the manifest.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

# No leading "_" or ".": Hadoop and Spark treat such files as hidden and skip them.
MANIFEST = "manifest.jsonl"


@dataclass(frozen=True)
class Record:
    source: str
    key: str
    url: str
    path: str  # relative to the landing root
    sha256: str
    size: int
    fetched_at: str  # ISO 8601, UTC


class LandingZone:
    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)

    def write(self, source: str, key: str, url: str, content: bytes, suffix: str) -> Record:
        rel = Path(source) / f"{key}{suffix}"
        target = self.root / rel
        target.parent.mkdir(parents=True, exist_ok=True)

        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(content)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, target)  # atomic on POSIX and Windows
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

        record = Record(
            source=source,
            key=key,
            url=url,
            path=rel.as_posix(),
            sha256=hashlib.sha256(content).hexdigest(),
            size=len(content),
            fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        with (self.root / source / MANIFEST).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(asdict(record)) + "\n")
        return record

    def manifest(self, source: str) -> dict[str, Record]:
        """Latest record per key (later lines win: a re-fetch supersedes)."""
        path = self.root / source / MANIFEST
        if not path.exists():
            return {}
        latest: dict[str, Record] = {}
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    rec = Record(**json.loads(line))
                    latest[rec.key] = rec
        return latest

    def has(self, source: str, key: str) -> bool:
        """True only if the manifest knows the key AND the file is intact."""
        rec = self.manifest(source).get(key)
        if rec is None:
            return False
        file = self.root / rec.path
        return file.exists() and file.stat().st_size == rec.size
