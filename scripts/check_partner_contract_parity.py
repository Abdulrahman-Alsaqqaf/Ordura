"""Verify SHA-256 and OpenAPI 3.1 parity for ORDURA <-> Ordura-Partners contracts.

Usage:
    python scripts/check_partner_contract_parity.py
    python scripts/check_partner_contract_parity.py --partner-repo ../Ordura-Partners
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
from typing import Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
CANONICAL_DIR = REPO_ROOT / "docs" / "api" / "partner_contracts"
DEFAULT_PARTNER_REPO = REPO_ROOT.parent / "Ordura-Partners"

# Canonical SHA-256 hashes (uppercase hex) pinned for drift detection.
CANONICAL_CONTRACT_HASHES: dict[str, str] = {
    "inbound.openapi.json": "11DAB42DBAA58FDA4F6095BED96A072F3B50E1D11980E0F959AF382F2E7DCF5B",
    "outbound.openapi.json": "A0A8F028FA5F8DC0C9D7FF3F244CE34D3BBDFAD8368F1EA7E78F752FEFDCE4D5",
}


def sha256_upper(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def check_partner_contracts(
    *,
    canonical_dir: Path = CANONICAL_DIR,
    partner_repo: Optional[Path] = None,
) -> list[str]:
    """Validates canonical OpenAPI 3.1 files and optional sibling partner repository copies."""
    errors: list[str] = []

    for filename, expected_hash in CANONICAL_CONTRACT_HASHES.items():
        canonical_path = canonical_dir / filename
        if not canonical_path.is_file():
            errors.append(f"Missing canonical partner contract file: {canonical_path}")
            continue

        try:
            doc = json.loads(canonical_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"Invalid JSON in {canonical_path}: {exc}")
            continue

        openapi_ver = str(doc.get("openapi", ""))
        if not openapi_ver.startswith("3.1"):
            errors.append(f"Expected OpenAPI 3.1.x in {filename}, found {openapi_ver!r}")
        if not isinstance(doc.get("paths"), dict) or not doc["paths"]:
            errors.append(f"Contract {filename} must declare non-empty 'paths'.")

        actual_hash = sha256_upper(canonical_path)
        if actual_hash != expected_hash:
            errors.append(
                f"Canonical hash mismatch for {filename}: expected={expected_hash}, actual={actual_hash}. "
                "Update both repos intentionally before updating pinned hashes."
            )

        if partner_repo is not None:
            partner_path = partner_repo / "contracts" / "ordura" / filename
            if not partner_path.is_file():
                errors.append(f"Missing partner copy: {partner_path}")
                continue
            partner_hash = sha256_upper(partner_path)
            if partner_hash != actual_hash:
                errors.append(
                    f"Partner contract drift for {filename}: "
                    f"ordura={actual_hash}, partner={partner_hash}"
                )

    return errors


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--partner-repo",
        type=Path,
        default=None,
        help="Optional path to Ordura-Partners checkout to verify copy parity.",
    )
    args = parser.parse_args(argv)

    partner_repo = args.partner_repo
    if partner_repo is None and (DEFAULT_PARTNER_REPO / "contracts" / "ordura").is_dir():
        partner_repo = DEFAULT_PARTNER_REPO

    errors = check_partner_contracts(partner_repo=partner_repo)
    if errors:
        print("PARTNER CONTRACT PARITY FAILED:", file=sys.stderr)
        for err in errors:
            print(f" - {err}", file=sys.stderr)
        return 1

    scope = f"canonical + {partner_repo}" if partner_repo is not None else "canonical only"
    print(f"OK: Partner OpenAPI 3.1 contracts verified ({len(CANONICAL_CONTRACT_HASHES)} files, {scope}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
