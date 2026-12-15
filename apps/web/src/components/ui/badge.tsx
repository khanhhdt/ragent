import type { HTMLAttributes } from "react";
import { cn, statusLabels } from "@/lib/utils";

type BadgeVariant = "default" | "secondary" | "outline" | "success" | "info" | "warning" | "destructive";

const badgeVariants: Record<BadgeVariant, string> = {
  default: "bg-primary/12 text-primary border-primary/20",
  secondary: "bg-muted text-muted-foreground border-transparent",
  outline: "bg-transparent text-foreground border-border",
  success: "bg-emerald-500/12 text-emerald-700 dark:text-emerald-300 border-emerald-500/20",
  info: "bg-sky-500/12 text-sky-700 dark:text-sky-300 border-sky-500/20",
  warning: "bg-amber-500/14 text-amber-800 dark:text-amber-300 border-amber-500/25",
  destructive: "bg-red-500/12 text-red-700 dark:text-red-300 border-red-500/25",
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
          variant === "success" && "bg-emerald-500",
          variant === "info" && "bg-sky-500 animate-pulse",
          variant === "warning" && "bg-amber-500",
          variant === "destructive" && "bg-red-500",
          variant === "secondary" && "bg-muted-foreground/60",
        )}
      />
      {statusLabels[value] || value}
    </Badge>
  );
}
