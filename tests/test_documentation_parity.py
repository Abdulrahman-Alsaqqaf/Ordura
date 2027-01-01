"""Offline checks that the active documents state the same facts as the code they describe."""

from __future__ import annotations

import os
from pathlib import Path
import re

os.environ.setdefault("ENVIRONMENT", "testing")

from backend.app.core.config import API_CONTRACT_VERSION
from backend.app.main import app as fastapi_app
from scripts.check_api_inventory import extract_registered_routes

REPO_ROOT = Path(__file__).resolve().parent.parent
STATUS = REPO_ROOT / "docs" / "project" / "PROJECT_STATUS.md"
EVIDENCE = REPO_ROOT / "docs" / "project" / "final_evidence.md"
CONTRACT = REPO_ROOT / "docs" / "api" / "phase2_backend_api_contract.md"
ACTIVE_DOCS = (
    STATUS,
    EVIDENCE,
    REPO_ROOT / "README.md",
    REPO_ROOT / "AGENTS.md",
    REPO_ROOT / "docs" / "README.md",
    REPO_ROOT / "docs" / "project" / "TEAM_WORKFLOW.md",
)


def test_active_documents_state_the_live_api_counts() -> None:
    registered = extract_registered_routes(fastapi_app)
    expected = {
        "operational": len(registered.operational_routes),
        "functional": len(registered.functional_routes),
        "openapi_total": registered.openapi_total,
    }
    for path in ACTIVE_DOCS:
        found = re.findall(r"\b(operational|functional|openapi_total)=(\d+)", path.read_text(encoding="utf-8"))
        assert {name for name, _ in found} == set(expected), f"{path.name} does not state all three counts"
        wrong = [(name, count) for name, count in found if int(count) != expected[name]]
        assert not wrong, f"{path.name} states {wrong}, the API has {expected}"


def test_active_documents_name_the_latest_migration() -> None:
    latest = max((REPO_ROOT / "alembic" / "versions").glob("*.py"), key=lambda path: path.name)
    revision, number = re.search(r"-([0-9a-f]{12})_(\d{3})_", latest.name).groups()
    for path in (STATUS, EVIDENCE, REPO_ROOT / "README.md", REPO_ROOT / "AGENTS.md"):
        text = path.read_text(encoding="utf-8")
        assert revision in text and number in text, f"{path.name} does not name migration {number} ({revision})"


def test_contract_version_is_the_same_everywhere() -> None:
    assert fastapi_app.version == API_CONTRACT_VERSION
    assert f"**Contract Version:** `{API_CONTRACT_VERSION}`" in CONTRACT.read_text(encoding="utf-8")
    assert (REPO_ROOT / "frontend" / "openapi" / f"ordura_api_v{API_CONTRACT_VERSION}.json").is_file()
