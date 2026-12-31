from fastapi import APIRouter

from backend.app.api.v1.action_feed import router as action_feed_router
from backend.app.api.v1.auth import router as auth_router
from backend.app.api.v1.branches import router as branches_router
from backend.app.api.v1.catalog import router as catalog_router
from backend.app.api.v1.catalog_mapping_health import router as catalog_mapping_health_router
from backend.app.api.v1.catalog_s5 import router as catalog_s5_router
from backend.app.api.v1.health import router as health_router
from backend.app.api.v1.ingest import router as ingest_router
from backend.app.api.v1.integrations import router as integrations_router
from backend.app.api.v1.order_ops import router as order_ops_router
from backend.app.api.v1.orders import router as orders_router
from backend.app.api.v1.outbound_sync import router as outbound_sync_router
from backend.app.api.v1.permissions import router as permissions_router
from backend.app.api.v1.platform_admin import router as platform_admin_router
from backend.app.api.v1.promo_intelligence import router as promo_intelligence_router
from backend.app.api.v1.promotions import router as promotions_router
from backend.app.api.v1.sales_goal import router as sales_goal_router
from backend.app.api.v1.settlements import router as settlements_router
from backend.app.api.v1.unit_economics import router as unit_economics_router
from backend.app.api.v1.users import router as users_router

from backend.app.api.v1.item_insights import router as insights_router

api_router = APIRouter()
api_router.include_router(insights_router, prefix="/insights", tags=["Analytics"])
api_router.include_router(sales_goal_router, prefix="/insights", tags=["Analytics"])

# Include version 1 routers
api_router.include_router(health_router, prefix="", tags=["Health"])
api_router.include_router(auth_router, prefix="/auth", tags=["Authentication"])
api_router.include_router(ingest_router, prefix="/ingest", tags=["Ingestion"])
api_router.include_router(branches_router, prefix="/branches", tags=["Branches"])
api_router.include_router(integrations_router, prefix="/integrations", tags=["Integrations"])
api_router.include_router(orders_router, prefix="/orders", tags=["Orders"])
api_router.include_router(order_ops_router, prefix="/order-ops", tags=["Order Operations"])
api_router.include_router(permissions_router, prefix="/permissions", tags=["Permissions"])
api_router.include_router(settlements_router, prefix="/settlements", tags=["Settlements"])
api_router.include_router(catalog_router, prefix="/catalog", tags=["Catalog"])
api_router.include_router(
    catalog_mapping_health_router, prefix="/catalog", tags=["Catalog Mapping Health"]
)
api_router.include_router(catalog_s5_router, prefix="/catalog", tags=["Catalog Pricing & Categories"])
api_router.include_router(outbound_sync_router, prefix="/catalog", tags=["Outbound Catalog Sync"])
api_router.include_router(promotions_router, prefix="/promotions", tags=["Promotions"])
api_router.include_router(
    promo_intelligence_router, prefix="/promotions", tags=["Promotions Intelligence"]
)
api_router.include_router(action_feed_router, prefix="/actions", tags=["Action Feed"])
api_router.include_router(unit_economics_router, prefix="/unit-economics", tags=["Unit Economics"])
api_router.include_router(users_router, prefix="/users", tags=["Users"])
api_router.include_router(platform_admin_router, prefix="/admin", tags=["Platform Administration"])
