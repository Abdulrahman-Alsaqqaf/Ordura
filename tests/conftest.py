import os
from pathlib import Path
from typing import Any, Literal, Optional
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.engine.url import make_url

from tests.db_guard import (
    assert_safe_test_db_name,
    assert_safe_test_db_url,
    get_allowed_functional_session_users,
    get_allowed_poc_admin_users,
    get_expected_isolated_port,
)

REPO_ROOT = Path(__file__).resolve().parent.parent

# Set testing environment variables and enforce isolated PostgreSQL instance BEFORE importing app modules
os.environ["ENVIRONMENT"] = "testing"
os.environ["DEBUG"] = "true"

_expected_port = get_expected_isolated_port()
_allowed_test_users = get_allowed_functional_session_users()

if os.environ.get("ORDURA_TEST_DATABASE_URL", "").strip():
    test_db_url = os.environ["ORDURA_TEST_DATABASE_URL"].strip()
    assert_safe_test_db_url(
        test_db_url,
        scope="functional",
        expected_port=_expected_port,
        allowed_users=_allowed_test_users,
    )
    os.environ["DATABASE_URL"] = test_db_url
else:
    target_test_db = assert_safe_test_db_name(
        os.environ.get("ORDURA_TEST_DB", "ordura_test"),
        scope="functional",
    )
    os.environ["POSTGRES_DB"] = target_test_db
    os.environ["POSTGRES_PORT"] = str(_expected_port)
    if os.environ.get("DATABASE_URL", "").strip():
        assert_safe_test_db_url(
            os.environ["DATABASE_URL"],
            scope="functional",
            expected_port=_expected_port,
            allowed_users=_allowed_test_users,
        )

from backend.app.core.config import (
    REQUIRED_APP_DB_ROLE,
    normalize_async_database_url,
    resolve_app_database_url,
    settings,
    validate_app_database_url,
)

# Fail closed before any SQLAlchemy engine or test can touch a non-test database or port 5432
assert_safe_test_db_url(
    settings.async_database_url,
    scope="functional",
    expected_port=_expected_port,
    allowed_users=_allowed_test_users,
)


# =============================================================================
# Central Fail-Closed DSN Validators (Per-Role & PoC Scope — Zero Secrets Leaked)
# =============================================================================

DsnKind = Literal[
    "app",
    "alembic",
    "worker_queue",
    "worker_parse",
    "worker_apply",
    "bootstrap_admin",
    "poc",
]

TestCategory = Literal[
    "structural",
    "poc_db_integration",
    "db_integration",
    "app_db_integration",
]


def _validate_named_role_dsn(
    raw_url: Optional[str],
    *,
    env_var: str,
    guard_label: str,
    allowed_users: set[str] | frozenset[str],
    scope: Literal["functional", "poc"] = "functional",
) -> str:
    """
    Strictly validates a role-scoped PostgreSQL DSN without echoing passwords or raw URLs.
    NEVER falls back to `DATABASE_URL` or `POSTGRES_USER`.
    """
    if raw_url is None or not isinstance(raw_url, str) or not raw_url.strip():
        raise RuntimeError(
            f"FAIL-CLOSED {guard_label} (F-14): '{env_var}' is required and must be non-empty. "
            "Silent skipping and fallback to DATABASE_URL or POSTGRES_USER are strictly forbidden."
        )

    normalized = normalize_async_database_url(raw_url)
    try:
        parsed = make_url(normalized)
    except Exception:
        raise RuntimeError(
            f"FAIL-CLOSED {guard_label} (F-14): '{env_var}' is not a valid PostgreSQL "
            "connection URL (DSN details redacted)."
        ) from None

    driver = (parsed.drivername or "").strip().lower()
    if driver not in {"postgresql", "postgresql+asyncpg"}:
        raise RuntimeError(
            f"FAIL-CLOSED {guard_label} (F-14): '{env_var}' must use a PostgreSQL driver "
            f"('postgresql' or 'postgresql+asyncpg'), got '{driver or '<missing>'}'."
        )

    username = parsed.username
    if not username or username not in allowed_users:
        role_label = username if username else "<missing>"
        raise RuntimeError(
            f"FAIL-CLOSED {guard_label} (F-14): '{env_var}' must authenticate as one of "
            f"{sorted(allowed_users)}, got role '{role_label}'."
        )

    assert_safe_test_db_url(
        normalized,
        scope=scope,
        expected_port=get_expected_isolated_port(),
        allowed_users=allowed_users,
    )
    return normalized


def require_test_app_database_url() -> str:
    """
    Fail-closed resolver for tests requiring direct `ordura_app` access (F-14).

    - Resolves and validates `APP_DATABASE_URL` strictly via `resolve_app_database_url()`.
    - NEVER falls back to `DATABASE_URL` or `POSTGRES_USER` and NEVER silently skips.
    - Verifies isolated host, isolated port (never 5432), `ordura_test`, and `ordura_app`.
    """
    validated_url = resolve_app_database_url()
    assert_safe_test_db_url(
        validated_url,
        scope="functional",
        expected_port=get_expected_isolated_port(),
        allowed_users={REQUIRED_APP_DB_ROLE},
    )
    return validated_url


def require_test_alembic_database_url() -> str:
    """Fail-closed resolver for tests requiring `ALEMBIC_DATABASE_URL` (`ordura_migrator`)."""
    raw = os.environ.get("ALEMBIC_DATABASE_URL")
    return _validate_named_role_dsn(
        raw,
        env_var="ALEMBIC_DATABASE_URL",
        guard_label="ALEMBIC DB GUARD",
        allowed_users={"ordura_migrator"},
        scope="functional",
    )


def require_test_worker_database_url(env_var: str, role_name: str) -> str:
    """Fail-closed resolver for tests requiring a dedicated worker role DSN."""
    raw = os.environ.get(env_var)
    return _validate_named_role_dsn(
        raw,
        env_var=env_var,
        guard_label="WORKER DB GUARD",
        allowed_users={role_name},
        scope="functional",
    )


def require_test_bootstrap_admin_database_url() -> str:
    """Fail-closed resolver for tests requiring `ORDURA_BOOTSTRAP_ADMIN_URL` on isolated port."""
    raw = os.environ.get("ORDURA_BOOTSTRAP_ADMIN_URL")
    return _validate_named_role_dsn(
        raw,
        env_var="ORDURA_BOOTSTRAP_ADMIN_URL",
        guard_label="BOOTSTRAP ADMIN DB GUARD",
        allowed_users=get_allowed_functional_session_users(),
        scope="functional",
    )


def require_test_poc_database_url() -> str:
    """
    Independent fail-closed resolver for PoC tests (`tests/poc/test_phase05_poc_gate.py`).

    - Requires explicit `ORDURA_POC_DATABASE_URL` (NEVER uses `APP_DATABASE_URL`, NEVER falls
      back to `DATABASE_URL`, NEVER touches `ordura_dev`, `ordura_test`, or port 5432).
    - Validates `scope='poc'` (`ordura_poc_test`), isolated port, and `get_allowed_poc_admin_users()`.
    """
    raw = os.environ.get("ORDURA_POC_DATABASE_URL")
    return _validate_named_role_dsn(
        raw,
        env_var="ORDURA_POC_DATABASE_URL",
        guard_label="POC DB GUARD",
        allowed_users=get_allowed_poc_admin_users(),
        scope="poc",
    )


def validate_required_dsn(kind: DsnKind) -> str:
    """Dispatches a typed DSN requirement to its dedicated fail-closed validator."""
    if kind == "app":
        return require_test_app_database_url()
    if kind == "alembic":
        return require_test_alembic_database_url()
    if kind == "worker_queue":
        return require_test_worker_database_url("WORKER_QUEUE_DATABASE_URL", "ordura_worker_queue")
    if kind == "worker_parse":
        return require_test_worker_database_url("WORKER_PARSE_DATABASE_URL", "ordura_worker_parse")
    if kind == "worker_apply":
        return require_test_worker_database_url("WORKER_APPLY_DATABASE_URL", "ordura_worker_apply")
    if kind == "bootstrap_admin":
        return require_test_bootstrap_admin_database_url()
    if kind == "poc":
        return require_test_poc_database_url()
    raise RuntimeError(f"FAIL-CLOSED TEST GUARD (F-14): Unknown DSN requirement '{kind}'.")


# =============================================================================
# Startup Validation (When Role DSNs Are Present in Env/Settings)
# =============================================================================

if "APP_DATABASE_URL" in os.environ or settings.APP_DATABASE_URL is not None:
    _raw_app_url = (
        os.environ.get("APP_DATABASE_URL")
        if "APP_DATABASE_URL" in os.environ
        else settings.APP_DATABASE_URL
    )
    _validated_app_url = validate_app_database_url(_raw_app_url)
    assert_safe_test_db_url(
        _validated_app_url,
        scope="functional",
        expected_port=_expected_port,
        allowed_users={REQUIRED_APP_DB_ROLE},
    )

if "ALEMBIC_DATABASE_URL" in os.environ or settings.ALEMBIC_DATABASE_URL is not None:
    _raw_alembic_url = (
        os.environ.get("ALEMBIC_DATABASE_URL")
        if "ALEMBIC_DATABASE_URL" in os.environ
        else settings.ALEMBIC_DATABASE_URL
    )
    _validate_named_role_dsn(
        _raw_alembic_url,
        env_var="ALEMBIC_DATABASE_URL",
        guard_label="ALEMBIC DB GUARD",
        allowed_users={"ordura_migrator"},
        scope="functional",
    )

for _worker_env, _worker_prop, _worker_role in (
    ("WORKER_QUEUE_DATABASE_URL", settings.worker_queue_async_database_url, "ordura_worker_queue"),
    ("WORKER_PARSE_DATABASE_URL", settings.worker_parse_async_database_url, "ordura_worker_parse"),
    ("WORKER_APPLY_DATABASE_URL", settings.worker_apply_async_database_url, "ordura_worker_apply"),
):
    if _worker_env in os.environ or _worker_prop is not None:
        _raw_w = os.environ.get(_worker_env) if _worker_env in os.environ else _worker_prop
        _validate_named_role_dsn(
            _raw_w,
            env_var=_worker_env,
            guard_label="WORKER DB GUARD",
            allowed_users={_worker_role},
            scope="functional",
        )

if "ORDURA_POC_DATABASE_URL" in os.environ:
    require_test_poc_database_url()

from backend.app.main import app


# =============================================================================
# Fail-Closed Default-Require Classification Registry (Repo-Relative Paths ONLY)
# =============================================================================

# 1. Approved Independent PoC Suite (Uses `ORDURA_POC_DATABASE_URL` on `ordura_poc_test`, NOT `APP_DATABASE_URL`)
POC_DB_INTEGRATION_TEST_PATHS: frozenset[str] = frozenset(
    {
        "tests/poc/test_phase05_poc_gate.py",
    }
)

# 2. Strict Per-Function Explicit Offline Allowlist (Repo-Relative Path -> Exact Base Func Names)
#    ZERO whole-file offline exemptions exist anywhere in `tests/conftest.py`.
#    Every offline test — including tests in `test_models_structure.py` and `test_db_guard.py` —
#    must be explicitly listed by `(repo_relative_path, originalname)`. Any newly added or
#    unregistered test in ANY file falls through to FAIL-CLOSED Default-Require (and adding
#    `@pytest.mark.structural` without explicit registration is rejected fail-closed).
EXPLICIT_OFFLINE_TESTS_BY_PATH: dict[str, frozenset[str]] = {
    "tests/test_models_structure.py": frozenset(
        {
            "test_mapper_configuration_integrity",
            "test_all_eight_models_registered_in_metadata",
            "test_all_eighteen_mvp_models_registered_in_metadata",
            "test_tenants_table_structure",
            "test_branches_composite_constraints",
            "test_users_table_constraints_and_indices",
            "test_user_branch_assignment_composite_foreign_keys",
            "test_branch_partner_mapping_constraints",
            "test_partner_api_credentials_security_constraints",
            "test_security_audit_logs_structure",
        }
    ),
    "tests/test_db_guard.py": frozenset(
        {
            "test_default_isolated_port_is_15432_without_override",
            "test_isolated_port_availability_check_fails_closed_on_conflict_and_5432",
            "test_extract_db_name_from_url",
            "test_explicit_allowlist_rejects_non_allowlisted_including_other_test_suffix",
            "test_functional_and_poc_scopes_are_strictly_separated",
            "test_host_port_and_user_validation",
            "test_allowed_users_is_mandatory_and_cannot_be_omitted_or_empty",
            "test_url_validation_rejects_dev_port_5432_remote_host_wrong_user_and_arbitrary_test_db",
            "test_build_isolated_db_url_enforces_scope_port_and_mandatory_users",
            "test_centralized_user_allowlist_helpers",
            "test_live_db_separates_session_user_and_current_user_and_enforces_mandatory_allowlists",
            "test_verify_gate_effective_credential_check_and_safe_identifier_quoting",
        }
    ),
    "tests/test_health.py": frozenset(
        {
            # Option A: ONLY settings unit check is offline; all 3 /health & DB check tests
            # fall into Fail-Closed Default-Require (`APP_DATABASE_URL` required).
            "test_settings_configuration",
        }
    ),
    "tests/test_security_and_auth.py": frozenset(
        {
            "test_argon2id_password_hashing",
            "test_jwt_access_and_refresh_token_lifecycle",
            "test_partner_api_key_hmac_and_pepper",
        }
    ),
    "tests/test_phase1_slice3_pre003_gate.py": frozenset(
        {
            "test_slice1_mappers_zero_warnings_and_exact_18_tables",
            "test_slice1_decisions_b2_b3_d17_od02_od03_and_orm_passive_deletes",
            "test_slice1_alembic_env_transaction_per_migration_configured",
            "test_f06_signature_classifier_rejects_overloaded_function",
        }
    ),
    "tests/test_phase1_f08_f09_f10_guards.py": frozenset(
        {
            "test_f08_settings_alembic_url_never_falls_back_to_database_url",
            "test_f08_alembic_cli_rejects_missing_or_empty_alembic_database_url_without_fallback",
            "test_f08_alembic_cli_rejects_non_migrator_role_before_connect",
            "test_f08_alembic_env_preserves_transaction_per_migration_and_exports_guards",
            "test_f09_downgrade_first_statement_is_explicit_role_and_schema_guard",
            "test_f10_s1_compare_exact_logical_and_physical_match_for_002_to_001",
            "test_f10_s1_compare_separates_logical_match_from_declared_003_delivery_partner_attnum_shift",
            "test_f10_s1_compare_rejects_arbitrary_delivery_partner_attnum_transitions",
            "test_f10_s1_compare_fails_closed_on_any_undeclared_column_shift",
            "test_f10_s1_compare_rejects_alembic_version_mismatch_or_non_s1_revision",
            "test_f12_compare_s1_snapshots_signature_forbids_expected_revision_override",
            "test_f12_compare_s1_snapshots_rejects_002_and_003_even_if_caller_attempts_override",
            "test_f11_s1_compare_accepts_only_declared_retained_acl_and_search_path_hardenings",
            "test_f11_s1_compare_rejects_public_execute_added_to_unauthorized_function",
            "test_f11_s1_compare_rejects_search_path_change_on_other_function_or_unapproved_value",
            "test_f11_s1_compare_rejects_unauthorized_pg_default_acl_changes",
            "test_f11_s1_compare_rejects_removal_of_existing_pg_default_acl_entry",
        }
    ),
    "tests/test_phase1_slice5_ac_security_and_rls.py": frozenset(
        {
            "test_ac_db_01_pg_default_acl_validator_rejects_missing_roles_extra_grants_and_non_function_acls",
        }
    ),
    "tests/test_phase1_f14_app_db_guard.py": frozenset(
        {
            # Approved F-14 Offline Unit Tests — Group A (Config & DSN Guard)
            "test_f14_a1_missing_app_url_with_postgres_database_url_rejected",
            "test_f14_a2_empty_app_url_with_postgres_user_rejected",
            "test_f14_a3_forbidden_roles_in_app_database_url_rejected",
            "test_f14_a3b_malformed_or_non_postgres_app_url_rejected_without_leaking_secret",
            "test_f14_a4_valid_ordura_app_dsn_accepted_and_never_uses_database_url",
            "test_f14_a5_base_and_models_import_cleanly_without_app_database_url",
            # Approved F-14 Offline Unit Tests — Group D (Fail-Closed Guarantees)
            "test_f14_d1_explicit_delenv_app_url_with_postgres_database_url_fails_closed",
            "test_f14_d2_conftest_helper_fails_closed_without_app_url",
            "test_f14_d3_rls_integration_test_fails_closed_not_skipped_without_app_url",
            "test_f14_d4_rls_source_contains_no_executable_set_role",
            # Approved F-14 Offline Unit Tests — Group G (Test Guard & Classification)
            "test_f14_g1_unclassified_new_test_defaults_to_fail_closed_app_db_guard",
            "test_f14_g2_f08_sync_live_test_cannot_bypass_guard_when_dsn_missing",
            "test_f14_g3_f09_and_f10_live_tests_fail_closed_without_silent_skip",
            "test_f14_g4_structural_marker_with_live_fixture_rejected",
            "test_f14_g5_conflicting_classification_markers_rejected",
            "test_f14_g6_approved_structural_suites_run_without_postgres",
            "test_f14_g7_poc_tests_use_independent_poc_guard_not_app_database_url",
            "test_f14_g8_health_endpoint_tests_require_app_database_url_option_a",
            "test_f14_g9_slice4_gate_skips_when_disabled_and_enforces_dsns_when_enabled",
            "test_f14_g10_unregistered_structural_marker_cannot_bypass_guard",
            "test_f14_g10b_parametrized_allowlisted_structural_classification",
            "test_f14_g11_unregistered_test_in_models_or_db_guard_cannot_bypass",
        }
    ),
    "tests/test_phase2_slice1_contracts_and_worker_guards.py": frozenset(
        {
            "test_slice1_domain_exceptions_http_independent_and_structured",
            "test_slice1_contract_separation_and_immutability",
            "test_slice1_timestamp_normalization_explicit_offset_and_local_equivalence",
            "test_slice1_timestamp_missing_timezone_and_dst_invalid_ambiguous_rejected",
            "test_slice1_ordering_key_construction_and_validation",
            "test_slice1_canonical_item_field_types_and_item_description_preservation",
            "test_slice1_source_config_snapshot_completeness_and_immutability",
            "test_slice1_apply_result_dual_path_and_migration_002_compatibility",
            "test_slice1_environment_whitelist_and_production_fail_closed",
            "test_slice1_lk8_worker_timing_invariants_and_rate_limit_config",
            "test_slice1_worker_dsn_validation_and_role_guards_offline",
            "test_slice1_runtime_modules_contain_no_set_role_or_set_local_role",
            "test_slice1_lk8_wired_into_worker_startup_and_no_bypass",
            "test_slice1_source_extras_deep_immutability_and_json_serialization",
            "test_slice1_source_timestamp_preserves_raw_value_verbatim",
            "test_slice1_aud_s1_05_direct_worker_engine_attaches_guards_without_duplicates",
            "test_slice1_aud_s1_07_apply_result_cross_field_matrix",
        }
    ),
    "tests/test_phase2_slice1_migration_004.py": frozenset(
        {
            "test_slice1_models_order_content_revisions_physical_schema_and_zero_warnings",
            "test_slice1_migration_004_static_structure_permissions_and_guards",
            "test_slice1_migration_004_static_eight_step_downgrade_structure",
            "test_slice1_migration_004_static_archive_replace_monotonic_freshness_guards",
            "test_slice1_disposable_live_db_harness_fail_closed_guards_offline",
            "test_slice1_gateway_responsibility_boundary_and_no_source_configs_privileges",
            "test_slice1_disposable_db_lock_key_and_timeout_guards_offline",
            "test_slice1_disposable_db_lock_held_for_entire_critical_section_offline",
            "test_slice1_disposable_db_lock_acquisition_failure_fails_closed_without_drop_offline",
            "test_slice1_disposable_db_recreate_runs_drop_create_inside_lock_offline",
            "test_slice1_f15_disposable_db_rejects_non_postgres_maintenance_db_offline",
            "test_slice1_f16_disposable_db_replaces_asserts_and_rejects_all_unsafe_identities_offline",
            "test_slice1_aud_s1_01_and_06_rev004_function_inventory_validator_offline",
            "test_slice1_aud_s1_08_disposable_lock_and_fixture_cleanup_offline",
        }
    ),
    "tests/test_phase2_slice2_adapters.py": frozenset(
        {
            "test_slice2_context_and_registry_fail_closed_and_versions",
            "test_slice2_partner_a_single_order_upsert_and_status_change",
            "test_slice2_partner_a_batch_ordering_and_a2_all_or_nothing",
            "test_slice2_partner_b_flat_format_and_missing_external_event_id",
            "test_slice2_partner_b_calculated_line_total_and_quality_warning",
            "test_slice2_decimal_precision_and_invalid_numeric_rejection",
            "test_slice2_timestamps_explicit_and_local_neutrality_decision_1",
            "test_slice2_pii_allowlist_recursive_stripping_partner_a_and_b",
            "test_slice2_all_three_parse_error_classifications",
            "test_slice2_determinism_identical_bytes_identical_canonical_events",
            "test_slice2_no_content_hash_no_fingerprint_no_canonical_status_mapping",
            "test_slice2_mp1_t37_static_ast_purity_all_adapter_modules",
        }
    ),
    "tests/test_phase2_slice3_intake.py": frozenset(
        {
            "test_slice3_hmac_canonicalization_length_prefix_and_signature_verification",
            "test_slice3_idm5_fingerprint_separation_from_hmac_and_timestamp",
            "test_slice3_dev_auth_production_fail_closed_and_disabled_guard",
            "test_slice3_header_allowlist_filtering_and_duplicate_security_headers",
            "test_slice3_payload_size_content_type_utf8_json_and_depth_64_vs_65",
            "test_slice3_process_local_rate_limiter_sliding_window_and_retry_after",
            "test_slice3_pre_auth_readonly_closure_and_source_config_readiness_gate",
            "test_slice3_t1_and_t1r_service_transactions_and_rejected_counter_once",
            "test_slice3_idm5_duplicate_outcome_handling_t1_and_t1r",
            "test_slice3_receipt_response_field_filtering_and_scoped_query_predicates",
            "test_slice3_fastapi_http_endpoints_status_codes_and_fake_service_offline",
            "test_slice3_exact_api_route_registration_and_no_forbidden_subroutes",
            "test_slice3_ast_architecture_boundaries_no_adapters_workers_or_set_role",
            "test_slice3_sender_scripts_hmac_compatibility_with_server",
            "test_slice3_seed_script_destructive_guards_and_t53_hygiene_offline",
        }
    ),
    "tests/test_phase2_slice4_worker_and_parse.py": frozenset(
        {
            "test_slice4_derive_raw_event_state_t26_and_s4_d1_complete_matrix",
            "test_slice4_backoff_guard_s4_d4_and_forever_loop_protection",
            "test_slice4_lk8_startup_validation_t15_and_f14_worker_runtime_guards",
            "test_slice4_tc_claim_s4_d2_parse_raw_only_and_explicit_projection",
            "test_slice4_heartbeat_lk3_lk4_extension_lease_lost_and_clean_stop",
            "test_slice4_tf_transient_failure_backoff_exhaustion_and_lease_lost",
            "test_slice4_parse_raw_in2_integrity_s4_d3_no_adapter_no_apply_no_tf",
            "test_slice4_parse_raw_tp_partner_a_and_b_local_timestamp_and_tpr",
            "test_slice4_parse_raw_adapter_drift_t32_zero_apply_mutations",
            "test_slice4_maintenance_reaper_releaser_sweeper_and_invariants_offline",
            "test_slice4_attempt_close_failure_forces_full_rollback_all_paths",
            "test_slice4_dispatcher_and_runtime_deadline_lease_lost_and_s4_d2_scope",
            "test_slice4_ast_security_isolation_and_no_forbidden_patterns",
        }
    ),
    "tests/test_phase2_slice5_apply_and_order_core.py": frozenset(
        {
            "test_slice5_ast_purity_and_security_isolation_t37_t45_f16",
            "test_slice5_content_hash_v1_seven_mandatory_rules_item_description_and_options",
            "test_slice5_fallback_fingerprint_s5_d3_determinism_and_contract",
            "test_slice5_contract_validator_branch_resolver_status_mapper_and_7_status_rules",
            "test_slice5_freshness_decision_tree_14_cases_and_6_gateway_boundary_spy_tests",
            "test_slice5_status_machine_6_checks_arithmetic_warnings_and_late_arrival",
            "test_slice5_dual_path_atomic_savepoint_11_cases_and_zero_pre_savepoint_writes",
            "test_slice5_t2_au5_waiting_wr5_wr7_cas_0_i2_and_missing_raw_received_at",
            "test_slice5_claim_update_from_raw_received_at_unmatched_raw_event_and_dispatcher_modes",
        }
    ),
    "tests/test_phase2_slice6_orders_api_and_e2e_gate.py": frozenset(
        {
            "test_slice6_dto_schemas_exact_fields_3dp_money_and_exclusions_offline",
            "test_slice6_require_tenant_dashboard_user_s6_d5_auth_rls_and_consistency_offline",
            "test_slice6_order_query_service_branch_scope_filters_sorting_and_rls_offline",
            "test_slice6_http_endpoints_rbac_validation_errors_and_serialization_offline",
            "test_slice6_openapi_contract_and_docs_parity_offline",
            "test_slice6_ast_boundaries_no_set_role_and_f14_zero_pg_offline",
        }
    ),
    "tests/test_pre_phase3_slice1_catalog_and_def09.py": frozenset(
        {
            "test_def09_raw_event_orm_has_ix_raw_events_source_id_matching_migration_004",
            "test_slice1_catalog_models_schema_uniqueness_and_zero_sawarnings",
            "test_slice1_catalog_and_order_items_composite_fks_and_nullable_menu_item_id",
            "test_slice1_frozen_migrations_001_to_004_and_content_hash_v1_unchanged",
            "test_slice1_migration_005_static_ddl_rls_least_privilege_and_t45_parity",
            "test_slice1_migration_005_static_fail_closed_downgrade_symmetry",
            "test_slice1_remediation_a_option_a_unique_indexes_no_is_active_and_parity",
            "test_slice1_remediation_b_pmim_integration_store_index_orm_and_migration_parity",
            "test_slice1_remediation_c_t45_four_layer_table_and_column_privilege_assertions",
            "test_slice1_remediation_d_ordura_app_column_level_grants_and_identity_protection",
            "test_slice1_t45_postgresql18_maintain_privilege_and_upgrade_downgrade_symmetry",
        }
    ),
    "tests/test_pre_phase3_slice2_auth_security.py": frozenset(
        {
            "test_slice2_a_production_config_secrets_jwt_alg_and_cors_fail_closed",
            "test_slice2_b_login_argon2id_nonblocking_enumeration_ratelimit_and_sanitization",
            "test_slice2_c_jwt_and_get_current_user_drift_null_and_malformed_claims_no_500",
            "test_slice2_d_refresh_rotation_replay_revocation_concurrency_cookie_and_no_raw_storage",
            "test_slice2_e_platform_super_admin_login_refresh_before_tenant_context_and_rls_t45",
            "test_slice2_f_origin_csrf_and_logout_idempotency",
            "test_slice2_g_migration_006_static_orm_parity_and_frozen_001_to_005_untouched",
        }
    ),
    "tests/test_pre_phase3_slice3_worker_and_dev_runtime.py": frozenset(
        {
            "test_slice3_def04_worker_cli_help_import_safety_and_startup_errors",
            "test_slice3_def04_worker_exception_isolation_backoff_signals_drain_and_engine_disposal",
            "test_slice3_def05_releaser_fairness_beyond_200_and_401_keys_no_starvation_no_duplicates",
            "test_slice3_def06_synthetic_email_t53_idempotent_seed_and_real_http_login_e2e",
            "test_slice3_def07_dev_bootstrap_guards_dry_run_multistage_and_frozen_integrity",
        }
    ),
    "tests/test_pre_phase3_slice4_api_and_docs_readiness.py": frozenset(
        {
            "test_slice4_a_auth_me_tenant_name_rls_and_superadmin_null_offline",
            "test_slice4_b_active_integrations_rls_isolation_allowlist_and_zero_secrets_offline",
            "test_slice4_c_canonical_api_inventory_openapi_and_drift_detection_offline",
            "test_slice4_d_docs_metadata_alignment_ast_purity_and_frozen_baselines_offline",
        }
    ),
    "tests/test_phase3_bp1_catalog_normalization_and_items.py": frozenset(
        {
            "test_bp1_a_catalog_name_normalization_oad01_arabic_unicode_whitespace_and_cf_matrix",
            "test_bp1_b_external_item_id_normalization_oad01_preserves_semantics_and_inbound_unchanged",
            "test_bp1_c_catalog_schemas_validation_extra_forbid_and_nullable_clear_semantics",
            "test_bp1_d_catalog_service_sql_column_grants_rls_filtering_and_conflict_handling_offline",
            "test_bp1_e_catalog_http_rbac_oad02_and_gap06_app_state_settings_offline",
            "test_bp1_f_openapi_inventory_parity_ast_purity_and_frozen_assets_unchanged_offline",
            "test_bp1_g_catalog_http_422_status_backward_compat_offline",
        }
    ),
    "tests/test_phase3_bp2_stores_and_mappings.py": frozenset(
        {
            "test_bp2_a_schemas_option_a_oad01_coupling_and_patch_openapi_nullability",
            "test_bp2_b_trusted_stores_and_mappings_rls_branch_isolation_and_anti_oracle_offline",
            "test_bp2_c_option_a_lifecycle_parent_eligibility_sql_grants_and_unique_classification_offline",
            "test_bp2_d_http_asgi_rbac_branch_oracle_option_a_and_zero_secrets_offline",
            "test_bp2_e_openapi_inventory_parity_no_unmapped_items_ast_purity_and_frozen_assets_offline",
        }
    ),
    "tests/test_phase3_bp3_apply_event_catalog_resolution.py": frozenset(
        {
            "test_bp3_a_resolve_branch_trusted_store_propagation_and_resolved_event_compat_offline",
            "test_bp3_b_catalog_resolution_semantics_oad01_exclusivity_and_separation_offline",
            "test_bp3_c_option_1a_ordering_branch_failure_safe_skip_and_status_change_offline",
            "test_bp3_d_content_hash_invariance_replace_and_duplicate_no_rewrite_offline",
            "test_bp3_e_parse_raw_ast_zero_catalog_reads_order_item_dto_and_inbound_unchanged_offline",
        }
    ),
}

# 4. Exact Per-Test & Per-Module DSN Requirements (Matches Actual Connections Used —
#    Never Imposes Unneeded DSNs and Never Allows Silent Skips on Missing DSNs)
PER_MODULE_REQUIRED_DSNS: dict[str, tuple[DsnKind, ...]] = {
    # All 5 Slice 4 migration tests (when explicitly enabled via ORDURA_ALLOW_SLICE4_003_TESTS=1)
    # connect via ordura_migrator, ordura_app, and isolated bootstrap admin.
    "tests/test_phase1_slice4_migration_003.py": ("alembic", "app", "bootstrap_admin"),
}

PER_TEST_REQUIRED_DSNS: dict[tuple[str, str], tuple[DsnKind, ...]] = {
    # test_tenant_isolation_rls.py: test_09 uses ONLY ORDURA_BOOTSTRAP_ADMIN_URL (superuser triggers check)
    (
        "tests/test_tenant_isolation_rls.py",
        "test_09_security_audit_logs_immutability_triggers",
    ): ("bootstrap_admin",),
    # test_phase1_f08_f09_f10_guards.py: exact DSNs per live test (including SYNC test_f08_live)
    (
        "tests/test_phase1_f08_f09_f10_guards.py",
        "test_f08_live_alembic_role_guard_on_isolated_pg_15432",
    ): ("alembic", "app", "bootstrap_admin"),
    (
        "tests/test_phase1_f08_f09_f10_guards.py",
        "test_f09_live_002_and_003_downgrade_reject_wrong_role_and_wrong_schema_owner",
    ): ("alembic", "app", "bootstrap_admin"),
    (
        "tests/test_phase1_f08_f09_f10_guards.py",
        "test_f10_live_capture_s1_catalog_snapshot_includes_attnum_and_ordinal_position",
    ): ("alembic",),
    # test_phase1_slice3_pre003_gate.py: exact DSNs per live test
    (
        "tests/test_phase1_slice3_pre003_gate.py",
        "test_live_ac_db_01_at_002_ownership_signatures_and_separated_acl",
    ): ("alembic",),
    (
        "tests/test_phase1_slice3_pre003_gate.py",
        "test_live_partner_api_credentials_quarantine_and_direct_roles_at_002",
    ): ("alembic", "app", "worker_queue", "worker_parse", "worker_apply"),
    (
        "tests/test_phase1_slice3_pre003_gate.py",
        "test_live_f02_dual_fk_overrides_and_pre003_inspect_all_match_counts",
    ): ("alembic", "app", "bootstrap_admin"),
    # test_phase1_slice5_ac_security_and_rls.py: exact DSNs per live test
    (
        "tests/test_phase1_slice5_ac_security_and_rls.py",
        "test_ac_db_01_post003_ownership_full_signatures_separated_acl_and_replace",
    ): ("alembic",),
    (
        "tests/test_phase1_slice5_ac_security_and_rls.py",
        "test_ac_db_02_role_create_restrictions_and_bidirectional_set_role_isolation",
    ): ("alembic", "app", "worker_queue", "worker_parse", "worker_apply"),
    (
        "tests/test_phase1_slice5_ac_security_and_rls.py",
        "test_ac_db_03_pg_temp_hijacking_resistance_definer_functions_and_triggers",
    ): ("app", "worker_queue", "worker_apply"),
    (
        "tests/test_phase1_slice5_ac_security_and_rls.py",
        "test_ac_db_04_t45_full_matrix_workers_denied_and_app_read_only_rls",
    ): ("app", "worker_queue", "worker_parse", "worker_apply"),
    (
        "tests/test_phase1_slice5_ac_security_and_rls.py",
        "test_ac_db_10_partner_api_credentials_quarantine_across_all_roles",
    ): ("alembic", "app", "worker_queue", "worker_parse", "worker_apply"),
    # test_phase1_slice5_ac_pipeline_and_t2.py: exact DSNs per live test
    (
        "tests/test_phase1_slice5_ac_pipeline_and_t2.py",
        "test_ac_db_05_definer_force_rls_independent_of_if_and_idm_1_2_3",
    ): ("app", "alembic", "worker_apply"),
    (
        "tests/test_phase1_slice5_ac_pipeline_and_t2.py",
        "test_ac_db_06_releaser_4_key_dynamic_column_scan_and_waiting_lifecycle",
    ): ("app", "alembic", "worker_queue", "worker_parse", "worker_apply"),
    (
        "tests/test_phase1_slice5_ac_pipeline_and_t2.py",
        "test_ac_db_07_t2_db_transaction_contract_au5_halt_cas_rollback_and_l1_l4_concurrency",
    ): ("app", "worker_queue", "worker_parse", "worker_apply"),
    (
        "tests/test_phase1_slice5_ac_pipeline_and_t2.py",
        "test_ac_db_08_column_isolation_check_constraints_and_all_triggers",
    ): ("app", "worker_queue", "worker_parse", "worker_apply", "bootstrap_admin"),
    (
        "tests/test_phase1_slice5_ac_pipeline_and_t2.py",
        "test_ac_db_09_t1_t1r_rls_contracts_and_10_concurrent_idm5_dedup",
    ): ("app", "bootstrap_admin"),
    # test_phase1_f14_app_db_guard.py: exact DSNs per live F-14 test
    (
        "tests/test_phase1_f14_app_db_guard.py",
        "test_f14_b1_live_rejects_postgres_even_after_set_local_role_ordura_app",
    ): ("bootstrap_admin",),
    (
        "tests/test_phase1_f14_app_db_guard.py",
        "test_f14_b2_live_rejects_non_app_worker_role",
    ): ("worker_queue",),
    (
        "tests/test_phase1_f14_app_db_guard.py",
        "test_f14_b3_live_pool_connect_guard_rejects_postgres_connection",
    ): ("bootstrap_admin",),
    (
        "tests/test_phase1_f14_app_db_guard.py",
        "test_f14_b4_live_accepts_direct_ordura_app_identity",
    ): ("app",),
    (
        "tests/test_phase1_f14_app_db_guard.py",
        "test_f14_c1_live_queuepool_and_nullpool_both_enforce_role_guard",
    ): ("app",),
    (
        "tests/test_phase1_f14_app_db_guard.py",
        "test_f14_c2_live_health_endpoints_fail_closed_and_succeed_only_for_ordura_app",
    ): ("app", "bootstrap_admin", "worker_queue"),
    (
        "tests/test_phase1_f14_app_db_guard.py",
        "test_f14_c3_live_auth_endpoints_cannot_bypass_guard",
    ): ("app", "bootstrap_admin"),
    # Phase 2 Slice 1 Live DB tests (strictly per-test exact DSNs; never run offline)
    (
        "tests/test_phase2_slice1_contracts_and_worker_guards.py",
        "test_live_slice1_worker_connection_role_guards_on_isolated_pg_15432",
    ): ("worker_queue", "worker_parse", "worker_apply", "bootstrap_admin"),
    (
        "tests/test_phase2_slice1_migration_004.py",
        "test_live_slice1_migration_004_safety_checklist_15_points_and_t45_i10",
    ): ("alembic", "app", "worker_queue", "worker_parse", "worker_apply", "bootstrap_admin"),
    (
        "tests/test_phase2_slice1_migration_004.py",
        "test_live_slice1_archive_replace_monotonic_freshness_guard",
    ): ("alembic", "app", "worker_apply", "bootstrap_admin"),
    (
        "tests/test_phase2_slice1_migration_004.py",
        "test_live_slice1_savepoint_rollback_preserves_i10_and_order_core",
    ): ("alembic", "app", "worker_apply", "bootstrap_admin"),
    (
        "tests/test_phase2_slice1_migration_004.py",
        "test_live_slice1_migration_004_pg_temp_shadowing_resistance",
    ): ("alembic", "app", "worker_apply", "bootstrap_admin"),
    (
        "tests/test_phase2_slice1_migration_004.py",
        "test_live_slice1_migration_002_triggers_compatibility_with_004",
    ): ("alembic", "app", "worker_apply", "bootstrap_admin"),
    (
        "tests/test_phase2_slice1_migration_004.py",
        "test_live_slice1_source_configs_timezone_guard_9_scenarios",
    ): ("alembic", "app", "bootstrap_admin"),
    (
        "tests/test_phase2_slice1_migration_004.py",
        "test_live_slice1_migration_004_downgrade_both_tables_empty",
    ): ("alembic", "bootstrap_admin"),
    (
        "tests/test_phase2_slice1_migration_004.py",
        "test_live_slice1_migration_004_downgrade_null_raw_initial_osh_rejected",
    ): ("alembic", "app", "worker_apply", "bootstrap_admin"),
    (
        "tests/test_phase2_slice1_migration_004.py",
        "test_live_slice1_migration_004_downgrade_revisions_populated_items_empty",
    ): ("alembic", "app", "worker_apply", "bootstrap_admin"),
    (
        "tests/test_phase2_slice1_migration_004.py",
        "test_live_slice1_migration_004_downgrade_both_tables_populated_and_append_only",
    ): ("alembic", "app", "worker_apply", "bootstrap_admin"),
    # Phase 2 Slice 3 Live Integration tests (strictly Stage 3-B; NEVER executed in Stage 3-A)
    (
        "tests/test_phase2_slice3_intake.py",
        "test_live_slice3_t1_ingest_both_partners_and_timezone_lock_ud_p2_05",
    ): ("app",),
    (
        "tests/test_phase2_slice3_intake.py",
        "test_live_slice3_source_config_readiness_gate_503_zero_rows_then_202",
    ): ("app",),
    (
        "tests/test_phase2_slice3_intake.py",
        "test_live_slice3_t1r_malformed_json_utf8_and_depth_65_400_and_counter_once",
    ): ("app",),
    (
        "tests/test_phase2_slice3_intake.py",
        "test_live_slice3_auth_401_size_413_media_415_ratelimit_429_zero_rows",
    ): ("app",),
    (
        "tests/test_phase2_slice3_intake.py",
        "test_live_slice3_idm5_sequential_and_10x_concurrent_dedup_t03",
    ): ("app",),
    (
        "tests/test_phase2_slice3_intake.py",
        "test_live_slice3_t01_db_failure_rollback_503_and_i1_zero",
    ): ("app",),
    (
        "tests/test_phase2_slice3_intake.py",
        "test_live_slice3_receipt_auth_401_and_cross_tenant_cross_integration_404",
    ): ("app",),
    # Phase 2 Slice 4 Live DB tests (strictly Stage 4-B; NEVER executed in Stage 4-A)
    (
        "tests/test_phase2_slice4_worker_and_parse.py",
        "test_live_slice4_role_privilege_denials_parse_and_queue_t45",
    ): ("app", "worker_queue", "worker_parse"),
    (
        "tests/test_phase2_slice4_worker_and_parse.py",
        "test_live_slice4_parse_raw_e2e_partners_a_b_tpr_in2_and_adapter_drift_t32",
    ): ("app", "worker_queue", "worker_parse", "bootstrap_admin"),
    (
        "tests/test_phase2_slice4_worker_and_parse.py",
        "test_live_slice4_concurrent_claim_50_jobs_4_workers_t05_and_l4_concurrency_t27",
    ): ("app", "worker_queue", "worker_parse"),
    (
        "tests/test_phase2_slice4_worker_and_parse.py",
        "test_live_slice4_mid_parse_rollback_t06_t07_and_tf_5_attempts_exhaustion_t17",
    ): ("app", "worker_queue", "worker_parse"),
    (
        "tests/test_phase2_slice4_worker_and_parse.py",
        "test_live_slice4_heartbeat_reaper_expired_lease_and_late_worker_cas_rollback_t10_t12",
    ): ("app", "worker_queue", "worker_parse"),
    (
        "tests/test_phase2_slice4_worker_and_parse.py",
        "test_live_slice4_releaser_sweeper_i5_repair_and_invariants_zero",
    ): ("app", "worker_queue", "worker_parse", "worker_apply", "bootstrap_admin"),
    # Phase 2 Slice 5 Live DB tests (strictly Stage 5-B; NEVER executed in Stage 5-A)
    (
        "tests/test_phase2_slice5_apply_and_order_core.py",
        "test_live_slice5_t45_apply_role_denials_and_au5_early_halt",
    ): ("app", "worker_queue", "worker_parse", "worker_apply"),
    (
        "tests/test_phase2_slice5_apply_and_order_core.py",
        "test_live_slice5_e2e_partners_a_b_content_hash_source_status_and_archive_i10",
    ): ("app", "worker_queue", "worker_parse", "worker_apply"),
    (
        "tests/test_phase2_slice5_apply_and_order_core.py",
        "test_live_slice5_freshness_decision_tree_and_savepoint_option_b_rollbacks",
    ): ("app", "worker_queue", "worker_parse", "worker_apply"),
    (
        "tests/test_phase2_slice5_apply_and_order_core.py",
        "test_live_slice5_concurrency_l1_l2_waiting_for_order_wr5_wr7_releaser_and_invariants",
    ): ("app", "worker_queue", "worker_parse", "worker_apply"),
    # Phase 2 Slice 6 Live Exit Gate tests (strictly Stage 6-B; NEVER executed in Stage 6-A)
    (
        "tests/test_phase2_slice6_orders_api_and_e2e_gate.py",
        "test_live_slice6_exit_gate_scenarios_01_to_06_intake_parse_t2_and_tz_guard",
    ): ("app", "worker_queue", "worker_parse", "worker_apply"),
    (
        "tests/test_phase2_slice6_orders_api_and_e2e_gate.py",
        "test_live_slice6_exit_gate_scenarios_07_to_12_revisions_fsm_read_apis_rbac_and_idm",
    ): ("app", "worker_queue", "worker_parse", "worker_apply"),
    (
        "tests/test_phase2_slice6_orders_api_and_e2e_gate.py",
        "test_live_slice6_exit_gate_scenarios_13_14abc_15_16_t45_dual_path_freshness_and_invariants",
    ): ("app", "worker_queue", "worker_parse", "worker_apply"),
    # Isolated Scenario 14(d) requiring `ALEMBIC_DATABASE_URL` (`ordura_migrator`) per S6-D6
    (
        "tests/test_phase2_slice6_orders_api_and_e2e_gate.py",
        "test_live_slice6_exit_gate_scenario_14d_fail_closed_downgrade_004_under_migrator",
    ): ("alembic", "app", "worker_queue", "worker_parse", "worker_apply"),
    # Pre-Phase 3 Gate Slice 2 Live / Deferred PostgreSQL tests (NEVER executed offline)
    (
        "tests/test_pre_phase3_slice2_auth_security.py",
        "test_live_slice2_migration_006_rls_gateway_t45_and_downgrade_on_isolated_pg_15432",
    ): ("alembic", "app", "worker_queue", "worker_parse", "worker_apply"),
    (
        "tests/test_pre_phase3_slice2_auth_security.py",
        "test_live_slice2_platform_super_admin_and_tenant_rotation_reuse_logout_e2e",
    ): ("app", "alembic"),
    # Phase 3 Backend Prep Live PostgreSQL 18.4 Verification Gate (strictly Stage B1; NEVER executed offline)
    (
        "tests/test_phase3_live_catalog_and_apply_event_gate.py",
        "test_live_p3_s0_preflight_rev006_8_roles_datacl_and_force_rls",
    ): ("alembic", "app", "worker_queue", "worker_parse", "worker_apply"),
    (
        "tests/test_phase3_live_catalog_and_apply_event_gate.py",
        "test_live_p3_l1_01_ordura_app_column_grants_and_catalog_services_crud",
    ): ("alembic", "app"),
    (
        "tests/test_phase3_live_catalog_and_apply_event_gate.py",
        "test_live_p3_l1_02_force_rls_alpha_beta_isolation_and_8_catalog_routes_rbac",
    ): ("app",),
    (
        "tests/test_phase3_live_catalog_and_apply_event_gate.py",
        "test_live_p3_l1_03_deny_delete_and_protected_columns_sqlstate_42501",
    ): ("app",),
    (
        "tests/test_phase3_live_catalog_and_apply_event_gate.py",
        "test_live_p3_l1_04_option_a_partial_unique_indexes_and_check_constraints",
    ): ("app",),
    (
        "tests/test_phase3_live_catalog_and_apply_event_gate.py",
        "test_live_p3_l1_05_composite_fks_and_rls_aware_on_delete_restrict",
    ): ("alembic", "app", "worker_apply"),
    (
        "tests/test_phase3_live_catalog_and_apply_event_gate.py",
        "test_live_p3_l1_06_worker_apply_select_only_rls_and_parse_queue_42501",
    ): ("app", "worker_queue", "worker_parse", "worker_apply"),
    (
        "tests/test_phase3_live_catalog_and_apply_event_gate.py",
        "test_live_p3_l2_01_apply_event_catalog_resolution_semantics_oad01_and_unmapped_store",
    ): ("app", "worker_queue", "worker_parse", "worker_apply"),
    (
        "tests/test_phase3_live_catalog_and_apply_event_gate.py",
        "test_live_p3_l2_02_created_archive_replace_and_rls_aware_append_only_triggers",
    ): ("alembic", "app", "worker_queue", "worker_parse", "worker_apply"),
    (
        "tests/test_phase3_live_catalog_and_apply_event_gate.py",
        "test_live_p3_l2_03_duplicate_ignored_and_safe_bump_preserve_menu_item_id_and_hash",
    ): ("app", "worker_queue", "worker_parse", "worker_apply"),
    (
        "tests/test_phase3_live_catalog_and_apply_event_gate.py",
        "test_live_p3_l2_04_idempotency_savepoint_and_deterministic_l3_cas0_rollback",
    ): ("app", "worker_queue", "worker_parse", "worker_apply"),
    (
        "tests/test_phase3_live_catalog_and_apply_event_gate.py",
        "test_live_p3_l2_05_l1_l2_concurrency_exact_pg_locks_proof_and_zero_deadlocks",
    ): ("alembic", "app", "worker_queue", "worker_parse", "worker_apply"),
    (
        "tests/test_phase3_live_catalog_and_apply_event_gate.py",
        "test_live_p3_l2_06_t45_four_layers_60_live_denials_and_parse_raw_zero_catalog",
    ): ("alembic", "app", "worker_queue", "worker_parse", "worker_apply"),
}

# Fixtures that imply live DB/app-stack interaction (FORBIDDEN on `@pytest.mark.structural` tests)
LIVE_DB_FIXTURE_NAMES: frozenset[str] = frozenset(
    {
        "app_db_url",
        "rls_session",
        "seed_data",
        "auth_test_context",
        "poc_env",
        "client",
        "disposable_clean_rev004_db",
    }
)


def _item_repo_relative_path(item: Any) -> str:
    """Computes normalized POSIX repository-relative path for a pytest Item (never basename)."""
    raw_path = Path(str(item.path))
    if raw_path.is_absolute():
        try:
            return raw_path.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
        except ValueError:
            return raw_path.as_posix()
    return raw_path.as_posix().lstrip("./")


def _item_base_test_name(item: Any) -> str:
    """Extracts the unparametrized base function name (handles `@pytest.mark.parametrize`)."""
    orig = getattr(item, "originalname", None)
    if isinstance(orig, str) and orig:
        return orig
    name = str(getattr(item, "name", ""))
    return name.split("[", 1)[0]


def classify_test_item(item: Any) -> tuple[TestCategory, tuple[DsnKind, ...]]:
    """
    Fail-Closed Default-Require classifier for EVERY test item in ORDURA (F-14).

    Rules:
    1. Anti-Mislabeling Guard: rejects conflicting markers (`structural` + `db_integration`,
       `structural` + `poc_db_integration`, `db_integration` + `poc_db_integration`), rejects
       `structural` combined with any live DB fixture (`LIVE_DB_FIXTURE_NAMES`), and rejects
       `structural` applied to a registered live DB / PoC test.
    2. Explicit PoC scope (`@pytest.mark.poc_db_integration` or `POC_DB_INTEGRATION_TEST_PATHS`)
       enforces independent `("poc",)` guard (never uses `APP_DATABASE_URL`).
    3. Strict Per-Function Explicit Offline Allowlist ONLY: a test receives `("structural", ())`
       IF AND ONLY IF its exact `(rel_path, base_name)` is listed in
       `EXPLICIT_OFFLINE_TESTS_BY_PATH`. Both whole-file offline exemptions AND blanket
       `@pytest.mark.structural` exemptions are strictly forbidden: any unallowlisted test
       carrying `@pytest.mark.structural` (even inside `test_models_structure.py` or
       `test_db_guard.py` and even with zero live fixtures) fails closed with `RuntimeError`.
    4. Exact per-test entry in `PER_TEST_REQUIRED_DSNS` or per-module entry in
       `PER_MODULE_REQUIRED_DSNS` -> enforces the exact DSNs used by that test.
    5. FAIL-CLOSED DEFAULT for ALL other tests (including any new/unclassified test file
       anywhere in `tests/`): `("app_db_integration", ("app",))`.
       NEVER defaults to False and NEVER relies on `asyncio_mode=auto`.
    """
    rel_path = _item_repo_relative_path(item)
    base_name = _item_base_test_name(item)
    fixturenames = frozenset(getattr(item, "fixturenames", ()) or ())

    has_structural = item.get_closest_marker("structural") is not None
    has_db_integration = item.get_closest_marker("db_integration") is not None
    has_poc_marker = item.get_closest_marker("poc_db_integration") is not None

    # 1. Anti-Mislabeling Guard: Conflicting markers
    active_markers = [
        name
        for name, flag in (
            ("structural", has_structural),
            ("db_integration", has_db_integration),
            ("poc_db_integration", has_poc_marker),
        )
        if flag
    ]
    if len(active_markers) > 1:
        raise RuntimeError(
            f"FAIL-CLOSED TEST CLASSIFICATION CONFLICT (F-14): Test '{rel_path}::{base_name}' "
            f"declares mutually exclusive markers {active_markers}."
        )

    # 2. Anti-Mislabeling Guard: `structural` combined with live DB fixtures or registered live/PoC tests
    if has_structural:
        bad_fixtures = sorted(fixturenames & LIVE_DB_FIXTURE_NAMES)
        if bad_fixtures:
            raise RuntimeError(
                f"FAIL-CLOSED TEST CLASSIFICATION CONFLICT (F-14): Test '{rel_path}::{base_name}' "
                f"is marked 'structural' but requests live DB/app fixture(s) {bad_fixtures}."
            )
        if (
            (rel_path, base_name) in PER_TEST_REQUIRED_DSNS
            or rel_path in PER_MODULE_REQUIRED_DSNS
            or rel_path in POC_DB_INTEGRATION_TEST_PATHS
        ):
            raise RuntimeError(
                f"FAIL-CLOSED TEST CLASSIFICATION CONFLICT (F-14): Test '{rel_path}::{base_name}' "
                "is registered as a live DB/PoC test and cannot be marked 'structural'."
            )

    # 3. Independent PoC Scope (Does NOT require APP_DATABASE_URL)
    if has_poc_marker or rel_path in POC_DB_INTEGRATION_TEST_PATHS:
        return ("poc_db_integration", ("poc",))

    # 4. Strict Per-Function Explicit Offline Allowlist ONLY (ZERO whole-file or blanket marker bypass)
    is_explicit_offline_allowlisted = (
        base_name in EXPLICIT_OFFLINE_TESTS_BY_PATH.get(rel_path, frozenset())
    )
    if has_structural and not is_explicit_offline_allowlisted:
        raise RuntimeError(
            f"FAIL-CLOSED UNAPPROVED STRUCTURAL MARKER (F-14): Test '{rel_path}::{base_name}' "
            "carries '@pytest.mark.structural' but is NOT explicitly registered in "
            "EXPLICIT_OFFLINE_TESTS_BY_PATH. Whole-file and blanket marker bypasses are forbidden."
        )
    if is_explicit_offline_allowlisted and not has_db_integration:
        return ("structural", ())

    # 5. Registered Exact Per-Test or Per-Module DSN Requirements
    if (rel_path, base_name) in PER_TEST_REQUIRED_DSNS:
        return ("db_integration", PER_TEST_REQUIRED_DSNS[(rel_path, base_name)])
    if rel_path in PER_MODULE_REQUIRED_DSNS:
        return ("db_integration", PER_MODULE_REQUIRED_DSNS[rel_path])

    # 6. FAIL-CLOSED DEFAULT-REQUIRE (Any unclassified or newly added test requires `ordura_app`)
    return ("app_db_integration", ("app",))


def enforce_test_dsn_requirements(item: Any) -> tuple[TestCategory, tuple[DsnKind, ...]]:
    """Classifies `item` and validates every required DSN fail-closed before execution."""
    category, required_dsns = classify_test_item(item)
    for dsn_kind in required_dsns:
        validate_required_dsn(dsn_kind)
    return category, required_dsns


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "structural: offline structural/unit tests requiring no PostgreSQL connection",
    )
    config.addinivalue_line(
        "markers",
        "db_integration: live DB integration tests requiring validated least-privilege DSNs on isolated port 15432",
    )
    config.addinivalue_line(
        "markers",
        "poc_db_integration: isolated PoC DB integration tests requiring ORDURA_POC_DATABASE_URL on ordura_poc_test",
    )


def pytest_runtest_setup(item: pytest.Item) -> None:
    """
    Fail-Closed Default-Require test guard.

    Runs after pytest's `tryfirst` skipping plugin (so explicit `@pytest.mark.skipif` gates
    such as disabled Slice 4 tests skip cleanly) and BEFORE fixture setup (`rls_session`,
    `auth_test_context`, `poc_env`), guaranteeing zero silent skips and zero fallback to
    `DATABASE_URL` or `POSTGRES_USER`.
    """
    enforce_test_dsn_requirements(item)


@pytest.fixture
def app_db_url() -> str:
    """Validated direct `ordura_app` DSN fixture for DB integration tests (fail-closed)."""
    return require_test_app_database_url()


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client():
    """Async HTTP client fixture configured with the FastAPI ASGI transport."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
