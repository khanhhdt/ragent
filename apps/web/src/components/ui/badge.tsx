import type { HTMLAttributes } from "react";
import { cn, statusLabels } from "@/lib/utils";

type BadgeVariant = "default" | "secondary" | "outline" | "success" | "info" | "warning" | "destructive";

const badgeVariants: Record<BadgeVariant, string> = {
  default: "bg-primary-soft text-primary-soft-foreground border-primary/25",
  secondary: "bg-muted text-muted-foreground border-transparent",
  outline: "bg-transparent text-foreground border-border",
  success: "bg-success/12 text-success border-success/20",
  info: "bg-info/12 text-info border-info/20",
  warning: "bg-warning/14 text-warning border-warning/25",
  destructive: "bg-danger/12 text-danger border-danger/25",
};

export function Badge({
  className,
  variant = "secondary",
  ...props
}: HTMLAttributes<HTMLSpanElement> & { variant?: BadgeVariant }) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium whitespace-nowrap",
        badgeVariants[variant],
        className,
      )}
      {...props}
    />
  );
}

const statusToVariant: Record<string, BadgeVariant> = {
  ready: "success",
  succeeded: "success",
  approved: "success",
  running: "info",
  processing: "info",
  queued: "warning",
  pending_approval: "warning",
  changes_requested: "warning",
  needs_reconciliation: "warning",
  archived: "secondary",
  superseded: "secondary",
  expired: "secondary",
  cancelled: "secondary",
  failed: "destructive",
  denied: "destructive",
  rejected: "destructive",
  rejected_pending: "destructive",
};

export function StatusBadge({ value }: { value: string }) {
  const variant = statusToVariant[value] || "secondary";
  return (
    <Badge variant={variant}>
      <span
        className={cn(
          "h-1.5 w-1.5 rounded-full",
          variant === "success" && "bg-success",
          variant === "info" && "bg-info animate-pulse",
          variant === "warning" && "bg-warning",
          variant === "destructive" && "bg-danger",
          variant === "secondary" && "bg-muted-foreground/60",
        )}
      />
      {statusLabels[value] || value}
    </Badge>
  );
}
