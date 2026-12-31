import { AlertCircle } from "lucide-react";
import { useEffect, useId, useState } from "react";
import { Link } from "react-router-dom";
import type { TrustedStoreDTO, UnlinkedOrderItemDTO } from "@/api/api_types";
import { PartnerMonogram } from "@/components/brand/partner_monogram";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ModalDialog } from "@/components/ui/modal_dialog";
import { type DeliveryApp, link_error_ar, use_link_item } from "@/features/catalog/item_links";
import { cn } from "@/lib/cn";
import { count_ar, ORDER_FORMS } from "@/lib/plural_ar";

export interface LinkTarget {
  readonly item: { readonly id: string; readonly name: string; readonly sku: string; readonly hasPrice: boolean };
  readonly app: DeliveryApp;
  /** The app's stores that still miss the dish. */
  readonly stores: readonly TrustedStoreDTO[];
}

export interface LinkItemDialogProps {
  readonly target: LinkTarget | null;
  /** Dishes this app sold without a link, offered so nobody has to look a number up. */
  readonly soldUnlinked: readonly UnlinkedOrderItemDTO[];
  readonly onClose: () => void;
  readonly onLinked: (message: string) => void;
}

const NEW_IN_APP = "new";
const OTHER_NUMBER = "number";

/** Asks one question: is the dish already in the app, or should it be added there? */
export function LinkItemDialog({ target, soldUnlinked, onClose, onLinked }: LinkItemDialogProps) {
  const groupName = useId();
  const link = use_link_item();
  const [choice, setChoice] = useState(NEW_IN_APP);
  const [number, setNumber] = useState("");
  const [error, setError] = useState<string | null>(null);

  const offers = target
    ? soldUnlinked.filter(
        (row) => row.integration_id === target.app.integrationId && row.external_item_id !== null,
      )
    : [];
  const targetKey = target ? `${target.item.id}:${target.app.integrationId}` : null;

  useEffect(() => {
    if (!target) return;
    const same = offers.find((row) => row.suggested_menu_item_id === target.item.id);
    setChoice(same?.external_item_id ?? NEW_IN_APP);
    setNumber("");
    setError(null);
    // Only when another dish or app is opened: a refresh behind the dialog must not undo a choice.
  }, [targetKey]);

  if (!target) return null;
  const { item, app, stores } = target;
  const needsPrice = choice === NEW_IN_APP && !item.hasPrice;

  const submit = async () => {
    const appItemId = choice === NEW_IN_APP ? item.sku : choice === OTHER_NUMBER ? number.trim() : choice;
    if (!appItemId) {
      setError("اكتب رقم الصنف كما يظهر في التطبيق.");
      return;
    }
    setError(null);
    try {
      await link.mutateAsync({
        itemId: item.id,
        stores,
        appItemId,
        appItemName: item.name,
        sendToApp: item.hasPrice,
      });
      onLinked(
        choice === NEW_IN_APP
          ? `أُضيف «${item.name}» إلى ${app.name}، وسعره في الطريق إليه.`
          : `رُبط «${item.name}» في ${app.name}. الطلبات القادمة ستُحسب عليه.`,
      );
      onClose();
    } catch (reason) {
      setError(link_error_ar(reason));
    }
  };

  const options = [
    ...offers.map((row) => ({
      value: row.external_item_id!,
      title: row.item_name,
      note: `بيع في ${count_ar(row.orders_count, ORDER_FORMS)} من ${app.name}، ورقمه فيه ${row.external_item_id}`,
    })),
    { value: NEW_IN_APP, title: `ليس في ${app.name} بعد`, note: "نضيفه إليه بالاسم والسعر المسجّلين هنا." },
    { value: OTHER_NUMBER, title: `موجود في ${app.name} برقم أعرفه`, note: "اكتب الرقم الذي يظهر بجانب الصنف في التطبيق." },
  ];

  return (
    <ModalDialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      title={`ربط «${item.name}» في ${app.name}`}
      description={offers.length ? "أي هذه هو الصنف نفسه في التطبيق؟" : "هل الصنف موجود في التطبيق الآن؟"}
      preventClose={link.isPending}
      footer={
        <>
          <Button type="button" variant="outline" size="sm" disabled={link.isPending} onClick={onClose}>
            إلغاء
          </Button>
          <Button type="button" size="sm" isLoading={link.isPending} disabled={needsPrice} onClick={() => void submit()}>
            {choice === NEW_IN_APP ? `أضفه إلى ${app.name}` : "اربط الصنف"}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="flex items-center gap-2.5">
          <PartnerMonogram code={app.code} size="sm" />
          <p className="m-0 text-sm text-[var(--color-text-secondary)]">
            {stores.length === 1 ? stores[0]!.branch_name : `${stores.length} فروع: ${stores.map((s) => s.branch_name).join("، ")}`}
          </p>
        </div>

        <fieldset className="m-0 space-y-2 border-0 p-0" disabled={link.isPending}>
          <legend className="sr-only">مكان الصنف في التطبيق</legend>
          {options.map((option) => (
            <label
              key={option.value}
              className={cn(
                "flex cursor-pointer items-start gap-3 rounded-[var(--primitive-radius-md)] border p-3 transition-colors",
                choice === option.value
                  ? "border-[var(--color-action-primary)] bg-[var(--color-bg-brand-subtle)]"
                  : "border-[var(--color-border-default)] hover:bg-[var(--color-bg-subtle)]",
              )}
            >
              <input
                type="radio"
                name={groupName}
                checked={choice === option.value}
                onChange={() => {
                  setChoice(option.value);
                  setError(null);
                }}
                className="mt-1 size-4 shrink-0 accent-[var(--color-action-primary)]"
              />
              <span className="min-w-0">
                <span className="block text-sm font-bold text-[var(--color-text-primary)]">{option.title}</span>
                <span className="block text-xs leading-relaxed text-[var(--color-text-secondary)]">{option.note}</span>
              </span>
            </label>
          ))}
        </fieldset>

        {choice === OTHER_NUMBER ? (
          <Input
            aria-label={`رقم الصنف في ${app.name}`}
            dir="ltr"
            autoFocus
            autoComplete="off"
            maxLength={128}
            value={number}
            disabled={link.isPending}
            onChange={(event) => setNumber(event.target.value)}
            className="animate-ordura-panel text-left"
          />
        ) : null}

        {needsPrice ? (
          <p className="m-0 text-sm text-[var(--color-status-warning-fg)]">
            هذا الصنف بلا سعر.{" "}
            <Link to="/catalog/pricing" className="font-semibold underline underline-offset-4">
              حدّد سعره
            </Link>{" "}
            أولًا، ثم أضفه إلى التطبيق.
          </p>
        ) : null}

        {error ? (
          <p role="alert" className="m-0 flex items-start gap-2 text-sm text-[var(--color-status-danger-fg)]">
            <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            {error}
          </p>
        ) : null}
      </div>
    </ModalDialog>
  );
}
