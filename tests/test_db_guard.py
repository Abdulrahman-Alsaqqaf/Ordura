"""Unit tests proving fail-closed enforcement of tests/db_guard.py and scripts/verify_gate_readonly.py."""

import socket
import pytest

from scripts.verify_gate_readonly import _quote_ident, _validate_effective_credentials
from tests.db_guard import (
    DEFAULT_ISOLATED_PG_PORT,
    assert_destructive_ops_allowed,
    assert_isolated_port_available,
    assert_safe_live_db,
    assert_safe_test_db_name,
    assert_safe_test_db_url,
    assert_safe_test_host,
    assert_safe_test_port,
    assert_safe_test_user,
    build_isolated_db_url,
    extract_db_name_from_url,
    get_allowed_functional_effective_users,
    get_allowed_functional_session_users,
    get_allowed_poc_admin_users,
    get_expected_isolated_port,
)


class _FakeConn:
    def __init__(
        self,
        db_name: str,
        session_user_name: str,
        current_user_name: str,
        configured_port: int,
        server_port: int | None,
    ):
        self._row = {
            "db_name": db_name,
            "session_user_name": session_user_name,
            "current_user_name": current_user_name,
            "configured_port": configured_port,
            "server_port": server_port,
        }

    async def fetchrow(self, _query: str):
        return self._row


def test_default_isolated_port_is_15432_without_override(monkeypatch):
    monkeypatch.delenv("ORDURA_ISOLATED_PG_PORT", raising=False)
    assert DEFAULT_ISOLATED_PG_PORT == 15432
    assert get_expected_isolated_port() == 15432

    # Guard accepts default 15432 URL without any ORDURA_ISOLATED_PG_PORT override
    assert (
        assert_safe_test_db_url(
            "postgresql+asyncpg://postgres:pw@127.0.0.1:15432/ordura_test",
            scope="functional",
            allowed_users={"postgres"},
        )
        == "ordura_test"
    )
    # Rejects host 5432 and non-default ports when no override is configured
    for bad_port in (5432, 55432, 15433):
        with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
            assert_safe_test_db_url(
                f"postgresql+asyncpg://postgres:pw@127.0.0.1:{bad_port}/ordura_test",
                scope="functional",
                allowed_users={"postgres"},
            )

    # Explicit override works for valid non-5432 ports and still unconditionally rejects 5432
    monkeypatch.setenv("ORDURA_ISOLATED_PG_PORT", "16432")
    assert get_expected_isolated_port() == 16432
    monkeypatch.setenv("ORDURA_ISOLATED_PG_PORT", "5432")
    with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
        get_expected_isolated_port()


def test_isolated_port_availability_check_fails_closed_on_conflict_and_5432():
    # Port 5432 is rejected unconditionally even before probing
    with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
        assert_isolated_port_available(5432, host="127.0.0.1")

    # Bind an ephemeral free port on 127.0.0.1 to simulate a conflict and verify strict refusal (no auto-switch)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            occupied.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        occupied.bind(("127.0.0.1", 0))
        occupied.listen(1)
        busy_port = occupied.getsockname()[1]

        with pytest.raises(RuntimeError, match="Refusing to start or auto-switch ports"):
            assert_isolated_port_available(busy_port, host="127.0.0.1")

    # After releasing the port, availability check passes and returns exact port
    assert assert_isolated_port_available(busy_port, host="127.0.0.1") == busy_port


def test_extract_db_name_from_url():
    assert extract_db_name_from_url("postgresql+asyncpg://postgres:pw@localhost:15432/ordura_test") == "ordura_test"
    assert extract_db_name_from_url("postgresql://user:pw@localhost:15432/ordura_poc_test?ssl=disable") == "ordura_poc_test"
    assert extract_db_name_from_url("") == ""


@pytest.mark.parametrize(
    "unsafe_name",
    [
        "ordura_dev",
        "ORDURA_DEV",
        "postgres",
        "template0",
        "template1",
        "",
        "   ",
        "ordura_staging",
        "prod_db",
        # Must reject ANY arbitrary *_test database outside the explicit allowlist!
        "ordura_dev_test",
        "random_test",
        "other_test",
        "my_app_test",
    ],
)
def test_explicit_allowlist_rejects_non_allowlisted_including_other_test_suffix(unsafe_name: str):
    with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
        assert_safe_test_db_name(unsafe_name, scope="functional")
    with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
        assert_safe_test_db_name(unsafe_name, scope="poc")


def test_functional_and_poc_scopes_are_strictly_separated():
    assert assert_safe_test_db_name("ordura_test", scope="functional") == "ordura_test"
    assert assert_safe_test_db_name("ordura_poc_test", scope="poc") == "ordura_poc_test"

    with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
        assert_safe_test_db_name("ordura_poc_test", scope="functional")
    with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
        assert_safe_test_db_name("ordura_test", scope="poc")


def test_host_port_and_user_validation():
    assert assert_safe_test_host("localhost") == "localhost"
    assert assert_safe_test_host("127.0.0.1") == "127.0.0.1"
    with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
        assert_safe_test_host("db.production.internal")

    assert assert_safe_test_port(15432, expected_port=15432) == 15432
    with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
        assert_safe_test_port(5432, expected_port=15432)
    with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
        assert_safe_test_port(5432, expected_port=5432)
    with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
        assert_safe_test_port(15433, expected_port=15432)
    with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
        assert_safe_test_port(None, expected_port=15432)

    assert assert_safe_test_user("postgres", allowed_users={"postgres"}) == "postgres"
    with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
        assert_safe_test_user("wrong_user", allowed_users={"postgres"})
    with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
        assert_safe_test_user("postgres", allowed_users=set())


def test_allowed_users_is_mandatory_and_cannot_be_omitted_or_empty():
    valid_url = "postgresql+asyncpg://postgres:pw@localhost:15432/ordura_test"
    # Omitting allowed_users must fail immediately (mandatory keyword argument)
    with pytest.raises(TypeError):
        assert_safe_test_db_url(valid_url, scope="functional", expected_port=15432)  # type: ignore[call-arg]
    # Passing None, empty set, or raw string must fail closed
    for bad_allowlist in (None, set(), {"", "   "}, "postgres"):
        with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
            assert_safe_test_db_url(
                valid_url,
                scope="functional",
                expected_port=15432,
                allowed_users=bad_allowlist,  # type: ignore[arg-type]
            )


def test_url_validation_rejects_dev_port_5432_remote_host_wrong_user_and_arbitrary_test_db():
    # Rejects port 5432 even if DB is ordura_test
    with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
        assert_safe_test_db_url(
            "postgresql+asyncpg://postgres:pw@localhost:5432/ordura_test",
            scope="functional",
            expected_port=15432,
            allowed_users={"postgres"},
        )
    # Rejects remote host
    with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
        assert_safe_test_db_url(
            "postgresql+asyncpg://postgres:pw@10.0.0.5:15432/ordura_test",
            scope="functional",
            expected_port=15432,
            allowed_users={"postgres"},
        )
    # Rejects wrong user
    with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
        assert_safe_test_db_url(
            "postgresql+asyncpg://intruder:pw@localhost:15432/ordura_test",
            scope="functional",
            expected_port=15432,
            allowed_users={"postgres"},
        )
    # Rejects arbitrary *_test database
    with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
        assert_safe_test_db_url(
            "postgresql+asyncpg://postgres:pw@localhost:15432/sneaky_test",
            scope="functional",
            expected_port=15432,
            allowed_users={"postgres"},
        )
    # Accepts valid isolated functional URL
    assert (
        assert_safe_test_db_url(
            "postgresql+asyncpg://postgres:pw@localhost:15432/ordura_test",
            scope="functional",
            expected_port=15432,
            allowed_users={"postgres"},
        )
        == "ordura_test"
    )


def test_build_isolated_db_url_enforces_scope_port_and_mandatory_users():
    base = "postgresql+asyncpg://postgres:pw@localhost:15432/ordura_test"
    isolated = build_isolated_db_url(
        base, "ordura_poc_test", scope="poc", expected_port=15432, allowed_users={"postgres"}
    )
    assert isolated == "postgresql+asyncpg://postgres:pw@localhost:15432/ordura_poc_test"

    with pytest.raises(TypeError):
        build_isolated_db_url(base, "ordura_poc_test", scope="poc", expected_port=15432)  # type: ignore[call-arg]

    with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
        build_isolated_db_url(
            "postgresql+asyncpg://postgres:pw@localhost:5432/ordura_dev",
            "ordura_poc_test",
            scope="poc",
            expected_port=15432,
            allowed_users={"postgres"},
        )


def test_centralized_user_allowlist_helpers(monkeypatch):
    monkeypatch.setenv("ORDURA_TEST_PG_USER", "ordura_test_user")
    monkeypatch.delenv("ORDURA_TEST_EFFECTIVE_USERS", raising=False)
    assert get_allowed_functional_session_users() == frozenset({"ordura_test_user"})
    assert get_allowed_functional_effective_users() == frozenset({"ordura_test_user"})

    monkeypatch.setenv("ORDURA_TEST_EFFECTIVE_USERS", "ordura_app, ordura_test_user")
    assert get_allowed_functional_effective_users() == frozenset({"ordura_app", "ordura_test_user"})

    monkeypatch.setenv("ORDURA_POC_ADMIN_USER", "poc_admin")
    assert get_allowed_poc_admin_users() == frozenset({"poc_admin"})

    monkeypatch.setenv("ORDURA_TEST_PG_USER", "   ")
    with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
        get_allowed_functional_session_users()


async def test_live_db_separates_session_user_and_current_user_and_enforces_mandatory_allowlists(monkeypatch):
    monkeypatch.delenv("ORDURA_ISOLATED_PG_PORT", raising=False)
    direct_conn = _FakeConn("ordura_test", "postgres", "postgres", 15432, 15432)
    switched_conn = _FakeConn("ordura_test", "postgres", "ordura_app", 15432, 15432)
    wrong_opener_conn = _FakeConn("ordura_test", "rogue_opener", "ordura_app", 15432, 15432)
    wrong_executor_conn = _FakeConn("ordura_test", "postgres", "rogue_role", 15432, 15432)
    wrong_port_conn = _FakeConn("ordura_test", "postgres", "postgres", 5432, 5432)
    null_server_port_conn = _FakeConn("ordura_test", "postgres", "postgres", 15432, None)
    wrong_db_conn = _FakeConn("arbitrary_test", "postgres", "postgres", 15432, 15432)

    # Mandatory parameters cannot be omitted
    with pytest.raises(TypeError):
        await assert_safe_live_db(direct_conn, scope="functional")  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        await assert_safe_live_db(
            direct_conn, scope="functional", allowed_users={"postgres"}  # type: ignore[call-arg]
        )

    # Direct connection passes with DEFAULT port 15432 (no expected_port/override needed)
    ident = await assert_safe_live_db(
        direct_conn,
        scope="functional",
        allowed_users={"postgres"},
        allowed_current_users={"postgres"},
    )
    assert ident.database == "ordura_test"
    assert ident.session_user == "postgres"
    assert ident.current_user == "postgres"
    assert ident.configured_port == 15432
    assert ident.server_port == 15432

    # Switched role (SET LOCAL ROLE ordura_app) passes ONLY when both allowlists match separately
    switched_ident = await assert_safe_live_db(
        switched_conn,
        scope="functional",
        allowed_users={"postgres"},
        allowed_current_users={"ordura_app"},
    )
    assert switched_ident.session_user == "postgres"
    assert switched_ident.current_user == "ordura_app"

    # Rejects mismatch on EITHER session_user OR current_user independently
    with pytest.raises(RuntimeError, match="current_user"):
        await assert_safe_live_db(
            switched_conn,
            scope="functional",
            allowed_users={"postgres"},
            allowed_current_users={"postgres"},
        )
    with pytest.raises(RuntimeError, match="session_user"):
        await assert_safe_live_db(
            wrong_opener_conn,
            scope="functional",
            allowed_users={"postgres"},
            allowed_current_users={"ordura_app"},
        )
    with pytest.raises(RuntimeError, match="current_user"):
        await assert_safe_live_db(
            wrong_executor_conn,
            scope="functional",
            allowed_users={"postgres"},
            allowed_current_users={"ordura_app"},
        )

    for bad_conn in (wrong_port_conn, null_server_port_conn, wrong_db_conn):
        with pytest.raises(RuntimeError, match="FAIL-CLOSED DB GUARD"):
            await assert_safe_live_db(
                bad_conn,
                scope="functional",
                allowed_users={"postgres"},
                allowed_current_users={"postgres"},
            )

    # Destructive ops MUST fail closed when ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS is unset or false
    monkeypatch.setenv("ENVIRONMENT", "testing")
    monkeypatch.delenv("ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS", raising=False)
    with pytest.raises(RuntimeError, match="DISABLED by default"):
        await assert_destructive_ops_allowed(
            direct_conn,
            scope="functional",
            allowed_users={"postgres"},
            allowed_current_users={"postgres"},
            operation="TRUNCATE",
        )

    # Succeeds ONLY when explicitly enabled AND all live isolation guards pass
    monkeypatch.setenv("ORDURA_ALLOW_DESTRUCTIVE_TEST_OPS", "true")
    ident2 = await assert_destructive_ops_allowed(
        direct_conn,
        scope="functional",
        allowed_users={"postgres"},
        allowed_current_users={"postgres"},
        operation="TRUNCATE",
    )
    assert ident2.database == "ordura_test"


def test_verify_gate_effective_credential_check_and_safe_identifier_quoting():
    assert _quote_ident("orders") == '"orders"'
    assert _quote_ident('weird"tbl') == '"weird""tbl"'
    with pytest.raises(ValueError):
        _quote_ident("")
    with pytest.raises(ValueError):
        _quote_ident("bad\x00name")

    assert _validate_effective_credentials(
        "postgresql+asyncpg://postgres:REPLACE_WITH_LOCAL_POSTGRES_PASSWORD@localhost:5432/ordura_dev"
    ) is not None
    assert _validate_effective_credentials(
        "postgresql+asyncpg://postgres:@localhost:5432/ordura_dev"
    ) is not None
    assert _validate_effective_credentials(
        "postgresql+asyncpg://postgres:actual_pw@localhost:15432/ordura_test"
    ) is None
