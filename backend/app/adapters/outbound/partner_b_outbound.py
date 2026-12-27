"""Partner B (`mock_partner_b` / Sufrah Aden Demo) outbound catalog & promo sync adapter."""

from backend.app.adapters.outbound.base import OutboundCapabilityMatrix, OutboundSyncAdapter


class PartnerBOutboundAdapter(OutboundSyncAdapter):
    @property
    def source_code(self) -> str:
        return "mock_partner_b"

    @property
    def brand_key(self) -> str:
        return "partner_b"

    @property
    def capabilities(self) -> OutboundCapabilityMatrix:
        return OutboundCapabilityMatrix(
            catalog_sync_mode="FULL_MENU_PUSH",
            supports_price_update=True,
            supports_availability_toggle=True,
            promotions_mode="PRICE_OVERRIDE_FALLBACK",
            supports_scheduled_promos=False,
            supports_reconciliation_pull=True,
        )
