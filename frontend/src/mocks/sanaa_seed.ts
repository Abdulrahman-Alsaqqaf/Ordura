import type { OrderDetailDTO, OrderStatusHistoryEntryDTO } from "@/api/api_types";
import { demo_forecast } from "@/features/forecasting/demo_forecast";
import { orderSample } from "@/features/forecasting/demand_profile";
import { sanaa_demo_catalog } from "@/features/forecasting/sanaa_demo_catalog";
import { MOCK_DEV_PASSWORD } from "./mock_credentials";
import { MOCK_IDS, type MockSeedDataset } from "./seed_fixtures";
import { sanaa_demo_email } from "./sanaa_demo_login";

const CHANNELS = [
  { code: "mock_partner_a", name: "تطبيق وصّلي", id: MOCK_IDS.partnerA, key: "A" },
  { code: "mock_partner_b", name: "تطبيق لقمة", id: MOCK_IDS.partnerB, key: "B" },
];

function id(group: number, index: number): string {
  return `dddddddd-dddd-4ddd-8ddd-${(group * 1000000 + index).toString(16).padStart(12, "0")}`;
}

export function create_sanaa_demo_dataset(): MockSeedDataset {
  const dataset: MockSeedDataset = {
    accounts: [], branches: [], integrations: [], orders: [], menuItems: [], stores: [], mappings: [], pricing: [],
  };
  dataset.accounts.push({ password: MOCK_DEV_PASSWORD, user: {
    id: id(1, 102), email: "dev.superadmin@ordura.example", full_name: "مدير المنصة التجريبية",
    role: "PLATFORM_SUPER_ADMIN", tenant_id: null, tenant_name: null, is_active: true, assigned_branch_ids: [],
  } });
  let sequence = 0;
  const dayZero = Date.parse(demo_forecast.startDate);
  const created = new Date(dayZero).toISOString();

  for (const [index, restaurant] of sanaa_demo_catalog.entries()) {
    const { tenantId, branchId, branchCode, items } = restaurant;
    const branchName = `فرع ${restaurant.branch}`;
    dataset.accounts.push({
      password: MOCK_DEV_PASSWORD,
      user: {
        id: id(1, index), email: sanaa_demo_email(restaurant.slug, index === 0),
        full_name: "مدير العرض", role: "RESTAURANT_ADMIN", tenant_id: tenantId,
        tenant_name: restaurant.name, is_active: true, assigned_branch_ids: [],
      },
    });
    if (index === 0) {
      dataset.accounts.push({
        password: MOCK_DEV_PASSWORD,
        user: {
          id: id(1, 100), email: "dev.supervisor@ordura.example", full_name: "مشرف العرض",
          role: "BRANCH_SUPERVISOR", tenant_id: tenantId, tenant_name: restaurant.name,
          is_active: true, assigned_branch_ids: [branchId],
        },
      });
    }
    if (index === 1) {
      dataset.accounts.push({ password: MOCK_DEV_PASSWORD, user: {
        id: id(1, 101), email: "dev.beta.admin@ordura.example", full_name: "مدير العرض",
        role: "RESTAURANT_ADMIN", tenant_id: tenantId, tenant_name: restaurant.name,
        is_active: true, assigned_branch_ids: [],
      } });
    }
    dataset.branches.push({ tenantId, branch: {
      id: branchId, code: branchCode, name: branchName, city: "صنعاء", district: restaurant.branch, is_active: true,
    } });

    for (const item of items) {
      dataset.menuItems.push({ tenantId, item: {
        id: item.id, internal_sku: item.sku, canonical_name_ar: item.name,
        canonical_name_en: null, category: item.category, is_active: true, created_at: created, updated_at: created,
      } });
      dataset.pricing?.push({ tenantId, item: {
        id: item.id, internal_sku: item.sku, canonical_name_ar: item.name, canonical_name_en: null,
        description_ar: null, description_en: null, category: item.category, category_id: null,
        base_price: item.price_yer.toFixed(3), currency: "YER", is_active: true, is_available: true,
        catalog_version: 1, partner_prices: [], updated_at: created,
      } });
    }

    for (const [channelIndex, channel] of CHANNELS.entries()) {
      const integrationId = id(2, index * CHANNELS.length + channelIndex);
      const itemSource = {
        integration_id: integrationId, source_id: channel.id, source_code: channel.code, source_name: channel.name,
      };
      const store = {
        ...itemSource, branch_id: branchId, branch_code: branchCode, branch_name: branchName,
        external_store_id: `${branchCode}-${channel.key}`, is_active: true,
      };
      dataset.integrations.push({ tenantId, integration: { ...itemSource, is_active: true } });
      dataset.stores.push({ tenantId, store: {
        ...store, id: id(3, index * CHANNELS.length + channelIndex), branch_is_active: true, integration_is_active: true,
      } });
      for (const item of items) {
        dataset.mappings.push({ tenantId, mapping: {
          ...store, id: id(4, dataset.mappings.length), match_method: "EXTERNAL_ID",
          external_item_id: `${channel.key}-${item.sku}`, normalized_name_key: null,
          menu_item_id: item.id, menu_item_sku: item.sku, menu_item_name_ar: item.name, menu_item_is_active: true,
          created_at: created, updated_at: created,
        } });
      }
    }

    const forecast = demo_forecast.branches.find((branch) => branch.tenantId === tenantId);
    if (!forecast) throw new Error(`Missing demand series for ${restaurant.slug}`);
    for (const [day, count] of forecast.history.entries()) {
      const baskets = forecast.baskets[day]!;
      for (let slot = 0; slot < baskets.length / 2; slot += 1) {
        const item = items[Number(baskets[slot * 2])]!;
        const quantity = Number(baskets[slot * 2 + 1]);
        const subtotal = item.price_yer * quantity;
        const sample = orderSample(index, day, slot, restaurant.cuisine === "كافيه وعصائر");
        const channel = CHANNELS[sample.channel]!;
        const ordinal = ++sequence;
        const at = dayZero + day * 86400000 + sample.utcSecond * 1000;
        const placedAt = new Date(at).toISOString();
        const status: OrderDetailDTO["status"] = slot >= count
          ? "CANCELLED"
          : day === forecast.history.length - 1 && slot < 2 ? "NEW" : "DELIVERED";
        const minutes = status === "CANCELLED" ? sample.minutes % 10 + 1 : sample.minutes;
        const statusAt = new Date(at + (status === "NEW" ? 1000 : minutes * 60000)).toISOString();
        const price = item.price_yer.toFixed(3);
        const detail: OrderDetailDTO = {
          id: id(5, ordinal), external_order_id: `SAN-${channel.key}-${ordinal}`,
          source_id: channel.id, source_code: channel.code, source_name: channel.name,
          branch_id: branchId, branch_code: branchCode, branch_name: branchName,
          status, placed_at: placedAt, status_event_time: statusAt, status_received_at: statusAt,
          updated_at: statusAt, currency: "YER", total_amount: (subtotal + 550).toFixed(3), items_count: 1,
          has_quality_warning: false, status_conflict: false, received_at: placedAt, source_status_raw: status,
          status_origin: "SOURCE", subtotal_amount: subtotal.toFixed(3), discount_total: "0.000", delivery_fee: "550.000",
          tax_total: "0.000", source_version: status === "NEW" ? 1 : 2, source_updated_at: statusAt,
          cancelled_at: status === "CANCELLED" ? statusAt : null,
          cancel_reason_raw: status === "CANCELLED" ? "إلغاء تجريبي" : null,
          items: [{ id: id(6, ordinal), line_no: 1, external_item_id: `${channel.key}-${item.sku}`,
            item_name: item.name, item_description: null, unit_price: price, quantity, line_total: subtotal.toFixed(3), options: [] }],
        };
        const initial: OrderStatusHistoryEntryDTO = {
          id: id(7, ordinal), status: "NEW", previous_status: null, origin: "SOURCE", source_status_raw: "NEW",
          mapping_version: 1, event_time: placedAt, received_at: placedAt, clock_skew_ms: 0, applied: true,
          transition_kind: "NORMAL", ignored_reason: null,
        };
        const history: OrderStatusHistoryEntryDTO[] = [initial];
        if (status !== "NEW") history.push({ ...initial,
          id: id(8, ordinal), status, previous_status: "NEW", source_status_raw: status,
          event_time: statusAt, received_at: statusAt,
        });
        dataset.orders.push({ tenantId, detail, history });
      }
    }
  }
  return dataset;
}
