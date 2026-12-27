import { LayoutGrid, List } from "lucide-react";
import { SegmentedControl } from "@/components/ui/segmented_control";

interface ViewSwitchProps {
  cards: boolean;
  onChange: (value: boolean) => void;
  className?: string;
}

export function ViewSwitch({ cards, onChange, className }: ViewSwitchProps) {
  return (
    <SegmentedControl
      ariaLabel="طريقة العرض"
      value={cards ? "cards" : "table"}
      options={[
        { value: "table", label: "جدول", icon: <List /> },
        { value: "cards", label: "بطاقات", icon: <LayoutGrid /> },
      ]}
      onChange={(mode) => onChange(mode === "cards")}
      className={className}
    />
  );
}
