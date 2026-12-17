"""
ORDURA Canonical API Inventory Extractor & Drift Validator (Pre-Phase 3 Gate — Slice 4).

Uses FastAPI's actual mounted route registry (`app.routes`) and generated OpenAPI 3.1
schema (`app.openapi()`) as the single source of truth to verify that the canonical
documented inventory in `docs/api/phase2_backend_api_contract.md` has zero drift:

- Operational / Health probe routes are separated from Functional Business API routes.
- FastAPI built-in documentation / OpenAPI utility routes (`include_in_schema=False`)
  are tracked separately and never counted as functional business endpoints.
- Any added, removed, renamed, hidden, duplicate, or misclassified route fails closed.
- Opens ZERO database connections (`engine.is_initialized` stays `False`).

Usage:
    python scripts/check_api_inventory.py
    python scripts/check_api_inventory.py --print-registered
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import re
import sys
from typing import Iterable, Optional

from fastapi import FastAPI

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_API_CONTRACT_PATH = REPO_ROOT / "docs" / "api" / "phase2_backend_api_contract.md"

OPERATIONAL_PROBE_PATHS: frozenset[str] = frozenset(
    {
        "/health",
        "/api/v1/health",
        "/ready",
        "/live",
        "/healthz",
        "/readyz",
        "/livez",
    }
)
OPERATIONAL_PROBE_TAGS: frozenset[str] = frozenset({"Health", "Root Health"})
DOCS_UTILITY_PATHS: frozenset[str] = frozenset(
    {
        "/openapi.json",
        "/docs",
        "/docs/oauth2-redirect",
        "/redoc",
    }
)

_HTTP_METHODS: frozenset[str] = frozenset(
    {"GET", "POST", "PUT", "PATCH", "DELETE"}
)

_TABLE_ROW_RE = re.compile(
    r"^\|\s*`?(GET|POST|PUT|PATCH|DELETE)`?\s*\|\s*`([^`]+)`\s*\|",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class RegisteredRouteSnapshot:
    """Actual routes registered on a FastAPI application instance."""

    operational_routes: frozenset[tuple[str, str]]
    functional_routes: frozenset[tuple[str, str]]
    docs_utility_routes: frozenset[tuple[str, str]]
    unclassified_hidden_routes: frozenset[tuple[str, str]]
    openapi_routes: frozenset[tuple[str, str]]

    @property
    def openapi_total(self) -> int:
        return len(self.openapi_routes)


@dataclass(frozen=True)
class DocumentedRouteInventory:
    """Parsed route inventory extracted from the canonical Markdown contract."""

    operational_routes: frozenset[tuple[str, str]]
    functional_routes: frozenset[tuple[str, str]]
    docs_utility_routes: frozenset[tuple[str, str]]
    summary_counts: dict[str, int]
    duplicate_entries: tuple[str, ...]
    missing_sections: tuple[str, ...]


def _walk_fastapi_routes(
    routes: Iterable[object],
    *,
    prefix: str = "",
    parent_in_schema: bool = True,
    parent_tags: tuple[str, ...] = (),
) -> list[tuple[str, str, bool, tuple[str, ...]]]:
    """
    Recursively traverses FastAPI `app.routes`, supporting both direct `Route`/`APIRoute`
    objects and FastAPI's `_IncludedRouter` wrappers.
    """
    collected: list[tuple[str, str, bool, tuple[str, ...]]] = []
    for route in routes:
        if hasattr(route, "original_router") and hasattr(route, "include_context"):
            ctx = getattr(route, "include_context")
            sub_prefix = prefix + (getattr(ctx, "prefix", "") or "")
            sub_in_schema = parent_in_schema and bool(getattr(ctx, "include_in_schema", True))
            ctx_tags = tuple(str(t) for t in (getattr(ctx, "tags", None) or ()))
            orig_router = getattr(route, "original_router")
            collected.extend(
                _walk_fastapi_routes(
                    getattr(orig_router, "routes", ()),
                    prefix=sub_prefix,
                    parent_in_schema=sub_in_schema,
                    parent_tags=parent_tags + ctx_tags,
                )
            )
            continue

        if hasattr(route, "routes"):
            sub_prefix = prefix + (getattr(route, "prefix", "") or "")
            collected.extend(
                _walk_fastapi_routes(
                    getattr(route, "routes"),
                    prefix=sub_prefix,
                    parent_in_schema=parent_in_schema,
                    parent_tags=parent_tags,
                )
            )
            continue

        raw_path = getattr(route, "path", None)
        if not isinstance(raw_path, str):
            continue

        full_path = prefix + raw_path
        if not full_path:
            continue
        raw_methods = getattr(route, "methods", None) or set()
        methods = sorted(
            str(m).upper() for m in raw_methods if str(m).upper() in _HTTP_METHODS
        )
        route_in_schema = parent_in_schema and bool(getattr(route, "include_in_schema", False))
        route_tags = parent_tags + tuple(str(t) for t in (getattr(route, "tags", None) or ()))

        for method in methods:
            collected.append((method, full_path, route_in_schema, route_tags))

    return collected


def extract_registered_routes(fastapi_app: FastAPI) -> RegisteredRouteSnapshot:
    """Extracts and classifies all mounted HTTP routes directly from FastAPI."""
    openapi_schema = fastapi_app.openapi()
    openapi_pairs: set[tuple[str, str]] = set()
    for path, path_item in openapi_schema.get("paths", {}).items():
        if not isinstance(path_item, dict):
            continue
        for method_name in path_item:
            method_upper = str(method_name).upper()
            if method_upper in _HTTP_METHODS:
                openapi_pairs.add((method_upper, str(path)))

    operational: set[tuple[str, str]] = set()
    functional: set[tuple[str, str]] = set()
    docs_utility: set[tuple[str, str]] = set()
    unclassified_hidden: set[tuple[str, str]] = set()

    for method, path, in_schema, tags in _walk_fastapi_routes(fastapi_app.routes):
        pair = (method, path)
        if not in_schema:
            if path in DOCS_UTILITY_PATHS:
                docs_utility.add(pair)
            else:
                unclassified_hidden.add(pair)
            continue

        if path in OPERATIONAL_PROBE_PATHS or any(t in OPERATIONAL_PROBE_TAGS for t in tags):
            operational.add(pair)
        else:
            functional.add(pair)

    return RegisteredRouteSnapshot(
        operational_routes=frozenset(operational),
        functional_routes=frozenset(functional),
        docs_utility_routes=frozenset(docs_utility),
        unclassified_hidden_routes=frozenset(unclassified_hidden),
        openapi_routes=frozenset(openapi_pairs),
    )


def _extract_marked_block(markdown_text: str, marker_key: str) -> Optional[str]:
    start_tag = f"<!-- API_INVENTORY:{marker_key}:START -->"
    end_tag = f"<!-- API_INVENTORY:{marker_key}:END -->"
    start_idx = markdown_text.find(start_tag)
    end_idx = markdown_text.find(end_tag)
    if start_idx == -1 or end_idx == -1 or end_idx < start_idx:
        return None
    return markdown_text[start_idx + len(start_tag) : end_idx]


def _parse_route_table(block_text: str, section_label: str) -> tuple[frozenset[tuple[str, str]], list[str]]:
    seen: set[tuple[str, str]] = set()
    duplicates: list[str] = []
    for raw_line in block_text.splitlines():
        line = raw_line.strip()
        match = _TABLE_ROW_RE.match(line)
        if not match:
            continue
        pair = (match.group(1).upper(), match.group(2).strip())
        if pair in seen:
            duplicates.append(f"{section_label}: duplicate entry {pair[0]} {pair[1]}")
        seen.add(pair)
    return frozenset(seen), duplicates


def _parse_summary_counts(block_text: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    key_re = re.compile(
        r"^\|\s*`?(operational_probe_routes|functional_business_routes|openapi_total_operations|docs_utility_routes)`?\s*\|[^|]*\|\s*`?(\d+)`?\s*\|",
        re.IGNORECASE,
    )
    for raw_line in block_text.splitlines():
        match = key_re.match(raw_line.strip())
        if match:
            counts[match.group(1).lower()] = int(match.group(2))
    return counts


def parse_documented_inventory(markdown_text: str) -> DocumentedRouteInventory:
    """Parses the canonical Markdown API inventory sections and summary counts."""
    missing: list[str] = []
    duplicates: list[str] = []

    op_block = _extract_marked_block(markdown_text, "OPERATIONAL")
    fn_block = _extract_marked_block(markdown_text, "FUNCTIONAL")
    docs_block = _extract_marked_block(markdown_text, "DOCS_UTILITY")
    summary_block = _extract_marked_block(markdown_text, "SUMMARY")

    if op_block is None:
        missing.append("OPERATIONAL")
        op_routes: frozenset[tuple[str, str]] = frozenset()
    else:
        op_routes, op_dups = _parse_route_table(op_block, "OPERATIONAL")
        duplicates.extend(op_dups)

    if fn_block is None:
        missing.append("FUNCTIONAL")
        fn_routes: frozenset[tuple[str, str]] = frozenset()
    else:
        fn_routes, fn_dups = _parse_route_table(fn_block, "FUNCTIONAL")
        duplicates.extend(fn_dups)

    if docs_block is None:
        missing.append("DOCS_UTILITY")
        docs_routes: frozenset[tuple[str, str]] = frozenset()
    else:
        docs_routes, docs_dups = _parse_route_table(docs_block, "DOCS_UTILITY")
        duplicates.extend(docs_dups)

    if summary_block is None:
        missing.append("SUMMARY")
        summary_counts: dict[str, int] = {}
    else:
        summary_counts = _parse_summary_counts(summary_block)

    return DocumentedRouteInventory(
        operational_routes=op_routes,
        functional_routes=fn_routes,
        docs_utility_routes=docs_routes,
        summary_counts=summary_counts,
        duplicate_entries=tuple(duplicates),
        missing_sections=tuple(missing),
    )


def validate_inventory_parity(
    fastapi_app: FastAPI,
    *,
    doc_path: Path = DEFAULT_API_CONTRACT_PATH,
    markdown_text: Optional[str] = None,
) -> list[str]:
    """
    Validates strict bidirectional parity between FastAPI's live registered routes
    and the documented canonical API inventory. Returns a list of drift errors (`[]` = pass).
    """
    errors: list[str] = []
    actual = extract_registered_routes(fastapi_app)

    if markdown_text is None:
        if not doc_path.is_file():
            return [f"Canonical API inventory file not found: {doc_path}"]
        markdown_text = doc_path.read_text(encoding="utf-8")

    documented = parse_documented_inventory(markdown_text)

    if documented.missing_sections:
        errors.append(
            f"Missing canonical inventory marker section(s): {', '.join(documented.missing_sections)}"
        )
        return errors

    errors.extend(documented.duplicate_entries)

    if actual.unclassified_hidden_routes:
        errors.append(
            "Unclassified include_in_schema=False route(s) registered in app: "
            f"{sorted(actual.unclassified_hidden_routes)}"
        )

    if (actual.operational_routes | actual.functional_routes) != actual.openapi_routes:
        errors.append(
            "Mismatch between app.routes schema-included routes and app.openapi()['paths']: "
            f"routes={sorted(actual.operational_routes | actual.functional_routes)} "
            f"openapi={sorted(actual.openapi_routes)}"
        )

    # Disjointness checks across documented tables
    op_fn_overlap = documented.operational_routes & documented.functional_routes
    if op_fn_overlap:
        errors.append(
            f"Operational/health route(s) also listed in Functional table: {sorted(op_fn_overlap)}"
        )
    docs_fn_overlap = documented.docs_utility_routes & documented.functional_routes
    if docs_fn_overlap:
        errors.append(
            f"Docs utility route(s) also listed in Functional table: {sorted(docs_fn_overlap)}"
        )

    # Exact parity per category
    for label, doc_set, act_set in (
        ("Operational / Health", documented.operational_routes, actual.operational_routes),
        ("Functional Business", documented.functional_routes, actual.functional_routes),
        ("Docs / OpenAPI Utility", documented.docs_utility_routes, actual.docs_utility_routes),
    ):
        missing_in_doc = sorted(act_set - doc_set)
        extra_in_doc = sorted(doc_set - act_set)
        if missing_in_doc:
            errors.append(f"{label} route(s) missing from inventory doc: {missing_in_doc}")
        if extra_in_doc:
            errors.append(f"{label} stale/unregistered route(s) in inventory doc: {extra_in_doc}")

    # Summary table count parity
    expected_counts = {
        "operational_probe_routes": len(actual.operational_routes),
        "functional_business_routes": len(actual.functional_routes),
        "openapi_total_operations": actual.openapi_total,
        "docs_utility_routes": len(actual.docs_utility_routes),
    }
    for key, expected_val in expected_counts.items():
        actual_doc_val = documented.summary_counts.get(key)
        if actual_doc_val != expected_val:
            errors.append(
                f"Inventory summary count mismatch for '{key}': "
                f"documented={actual_doc_val!r}, actual={expected_val}"
            )

    return errors


def _format_registered_report(snapshot: RegisteredRouteSnapshot) -> str:
    lines = [
        "=== ORDURA Registered FastAPI Route Snapshot (Zero DB Connections) ===",
        f"operational_probe_routes   : {len(snapshot.operational_routes)}",
        f"functional_business_routes : {len(snapshot.functional_routes)}",
        f"openapi_total_operations   : {snapshot.openapi_total}",
        f"docs_utility_routes        : {len(snapshot.docs_utility_routes)}",
        "",
        "[Operational / Health Probes]",
        *[f"  {m:6s} {p}" for m, p in sorted(snapshot.operational_routes, key=lambda x: (x[1], x[0]))],
        "",
        "[Functional Business APIs]",
        *[f"  {m:6s} {p}" for m, p in sorted(snapshot.functional_routes, key=lambda x: (x[1], x[0]))],
        "",
        "[Documentation / OpenAPI Utilities (include_in_schema=False)]",
        *[f"  {m:6s} {p}" for m, p in sorted(snapshot.docs_utility_routes, key=lambda x: (x[1], x[0]))],
    ]
    return "\n".join(lines)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify or inspect ORDURA's canonical API route inventory against FastAPI."
    )
    parser.add_argument(
        "--doc-path",
        type=Path,
        default=DEFAULT_API_CONTRACT_PATH,
        help="Path to the canonical API inventory Markdown file.",
    )
    parser.add_argument(
        "--print-registered",
        action="store_true",
        help="Print the live FastAPI route breakdown without failing on doc drift.",
    )
    args = parser.parse_args(argv)

    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))

    # Safe offline import environment default when invoked standalone
    os.environ.setdefault("ENVIRONMENT", "testing")
    from backend.app.main import app as fastapi_app

    if args.print_registered:
        snapshot = extract_registered_routes(fastapi_app)
        print(_format_registered_report(snapshot))
        return 0

    errors = validate_inventory_parity(fastapi_app, doc_path=args.doc_path)
    if errors:
        print("API INVENTORY DRIFT DETECTED:", file=sys.stderr)
        for err in errors:
            print(f" - {err}", file=sys.stderr)
        return 1

    snapshot = extract_registered_routes(fastapi_app)
    print(
        "OK: Canonical API inventory matches FastAPI registry "
        f"(operational={len(snapshot.operational_routes)}, "
        f"functional={len(snapshot.functional_routes)}, "
        f"openapi_total={snapshot.openapi_total}, "
        f"docs_utility={len(snapshot.docs_utility_routes)})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
