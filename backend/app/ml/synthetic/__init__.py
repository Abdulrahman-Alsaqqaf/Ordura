"""
ORDURA Deterministic 180-Day Synthetic Dataset Generator (`WS-4A`, CSV-First, `REV_006` Parity).

Built strictly with Python's standard library so offline CSV generation and audit
work on any machine without PostgreSQL or external packages, while preserving 100%
schema, hash, normalization, and `T53` hygiene parity for future `ordura_dev` loading.
"""

from __future__ import annotations

from backend.app.ml.synthetic.csv_exporter import (
    CSV_FILE_SPECS,
    ExportedDatasetSummary,
    export_synthetic_dataset_to_csv,
)
from backend.app.ml.synthetic.domain_generator import (
    SyntheticDataset,
    generate_synthetic_dataset,
)
from backend.app.ml.synthetic.generator_config import (
    ADEN_FIXED_TIMEZONE,
    DEFAULT_ANCHOR_END_LOCAL_DATE,
    DEFAULT_DAYS,
    DEFAULT_SEED,
    YEMEN_CURRENCY,
    YEMEN_TIMEZONE_NAME,
    SyntheticGeneratorConfig,
    format_utc_ms_iso,
    local_aden_to_utc_ms,
)

__all__ = [
    "ADEN_FIXED_TIMEZONE",
    "CSV_FILE_SPECS",
    "DEFAULT_ANCHOR_END_LOCAL_DATE",
    "DEFAULT_DAYS",
    "DEFAULT_SEED",
    "ExportedDatasetSummary",
    "SyntheticDataset",
    "SyntheticGeneratorConfig",
    "YEMEN_CURRENCY",
    "YEMEN_TIMEZONE_NAME",
    "export_synthetic_dataset_to_csv",
    "format_utc_ms_iso",
    "generate_synthetic_dataset",
    "local_aden_to_utc_ms",
]
