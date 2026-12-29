"""Tenant-specific commission and settlement cursors."""
from alembic import op

revision = "d0e12c331414"
down_revision = "c9d01b221313"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE public.settlement_agreements (
          tenant_id uuid NOT NULL, integration_id uuid NOT NULL, editor_id uuid NOT NULL,
          rate numeric(5,2) NOT NULL, day integer NOT NULL, enabled boolean NOT NULL,
          version integer NOT NULL, period_start timestamptz NOT NULL, period_end timestamptz NOT NULL,
          PRIMARY KEY (tenant_id, integration_id),
          FOREIGN KEY (tenant_id, integration_id) REFERENCES public.integrations(tenant_id,id),
          FOREIGN KEY (tenant_id, editor_id) REFERENCES public.users(tenant_id,id),
          CHECK (rate >= 0 AND rate < 100 AND day BETWEEN 0 AND 31),
          CHECK (version > 0 AND period_start < period_end)
        )
    """)
    op.execute("REVOKE ALL ON public.settlement_agreements FROM PUBLIC, ordura_app")
    op.execute("ALTER TABLE public.settlement_agreements ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE public.settlement_agreements FORCE ROW LEVEL SECURITY")
    op.execute("""
        CREATE POLICY agreement_tenant ON public.settlement_agreements TO ordura_app
        USING (tenant_id = nullif(current_setting('ordura.current_tenant_id', true), '')::uuid)
        WITH CHECK (tenant_id = nullif(current_setting('ordura.current_tenant_id', true), '')::uuid)
    """)
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.settlement_agreements TO ordura_app")


def downgrade():
    op.execute("DROP TABLE public.settlement_agreements")
