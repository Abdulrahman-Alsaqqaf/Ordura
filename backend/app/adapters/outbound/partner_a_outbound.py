"""Partner A (`mock_partner_a` / Wasli Demo) outbound catalog & promo sync adapter."""

from backend.app.adapters.outbound.base import OutboundCapabilityMatrix, OutboundSyncAdapter


class PartnerAOutboundAdapter(OutboundSyncAdapter):
    @property
    def source_code(self) -> str:
        return "mock_partner_a"

    @property
    def brand_key(self) -> str:
        return "partner_a"

    @property
    def capabilities(self) -> OutboundCapabilityMatrix:
        return OutboundCapabilityMatrix(
            catalog_sync_mode="ITEM_DELTA",
            supports_price_update=True,
            supports_availability_toggle=True,
            promotions_mode="NATIVE_PROMO_API",
            supports_scheduled_promos=True,
            supports_reconciliation_pull=True,
        )
