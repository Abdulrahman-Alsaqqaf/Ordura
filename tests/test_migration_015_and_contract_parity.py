"""Offline unit tests for Migration 015 trigger search_path hardening
and canonical partner OpenAPI 3.1 contract parity.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import patch

from alembic.config import Config
from alembic.script import ScriptDirectory

from scripts.check_partner_contract_parity import check_partner_contracts

REPO_ROOT = Path(__file__).resolve().parent.parent
MIG_015_PATH = (
    REPO_ROOT
    / "alembic"
    / "versions"
    / "2026_12_29_0002-e1f23d441515_015_hardening_trigger_search_paths.py"
)


def _load_mig_015():
    spec = importlib.util.spec_from_file_location("mig_015", MIG_015_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_alembic_head_is_linear_at_015():
    sd = ScriptDirectory.from_config(Config(str(REPO_ROOT / "alembic.ini")))
    heads = sd.get_heads()
    assert heads == ["e1f23d441515"]
    rev = sd.get_revision("e1f23d441515")
    assert rev is not None
    assert rev.down_revision == "d0e12c331414"


def test_migration_015_upgrade_and_downgrade_are_symmetric():
    mod = _load_mig_015()
    executed_up: list[str] = []
    executed_down: list[str] = []

    with patch.object(mod.op, "execute", side_effect=executed_up.append):
        mod.upgrade()
    with patch.object(mod.op, "execute", side_effect=executed_down.append):
        mod.downgrade()

    expected_fns = [
        "public.trg_fn_ooe_append_only()",
        "public.trg_fn_sp_append_only()",
        "public.trg_fn_sae_append_only()",
        "public.trg_fn_cae_append_only()",
    ]
    assert executed_up == [
        f"ALTER FUNCTION {fn} SET search_path = pg_catalog, public" for fn in expected_fns
    ]
    assert executed_down == [
        f"ALTER FUNCTION {fn} RESET search_path" for fn in expected_fns
    ]


def test_canonical_partner_contracts_parity():
    assert check_partner_contracts(partner_repo=None) == []
