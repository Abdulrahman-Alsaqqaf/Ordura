"""Harden search_path on append-only audit/ledger trigger functions (Supabase lint 0011).

Pins `search_path = pg_catalog, public` on the 4 append-only trigger functions introduced
in Migrations 008-010 without altering any frozen assets (Migrations 001-006) or runtime
table semantics. Fully reversible via `RESET search_path`.
"""

from alembic import op

revision = "e1f23d441515"
down_revision = "d0e12c331414"
branch_labels = None
depends_on = None

HARDENED_TRIGGER_FUNCTIONS: tuple[str, ...] = (
    "public.trg_fn_ooe_append_only()",
    "public.trg_fn_sp_append_only()",
    "public.trg_fn_sae_append_only()",
    "public.trg_fn_cae_append_only()",
)


def upgrade() -> None:
    for fn_sig in HARDENED_TRIGGER_FUNCTIONS:
        op.execute(f"ALTER FUNCTION {fn_sig} SET search_path = pg_catalog, public")


def downgrade() -> None:
    for fn_sig in HARDENED_TRIGGER_FUNCTIONS:
        op.execute(f"ALTER FUNCTION {fn_sig} RESET search_path")
