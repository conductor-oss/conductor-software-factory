"""The pipeline's settings, from the environment (every variable is listed in .env.example)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    source_dir: Path
    data_dir: Path
    max_reject_ratio: float
    status_host: str = "127.0.0.1"
    status_port: int = 18140

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        e = os.environ if env is None else env
        ratio = float(e.get("PIPELINE_MAX_REJECT_RATIO", "0.05"))
        if not 0.0 <= ratio <= 1.0:
            raise ValueError(f"PIPELINE_MAX_REJECT_RATIO must be between 0 and 1, not {ratio}")
        return cls(
            # The bundled sample (sample/orders_YYYY-MM-DD.csv) until a deployment names its own source folder.
            source_dir=Path(e.get("PIPELINE_SOURCE_DIR", "sample")),
            # DATA_DIR: the launch contract's data folder (.run/data locally, a volume in a container).
            data_dir=Path(e.get("DATA_DIR", ".run/data")),
            max_reject_ratio=ratio,
            status_host=e.get("STATUS_HOST", "127.0.0.1"),
            status_port=int(e.get("STATUS_PORT", "18140")),
        )
