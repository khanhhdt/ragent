import { useQuery } from "@tanstack/react-query";
import { source } from "@/lib/api";
import { cn, getInitials } from "@/lib/utils";

type AvatarSize = "xs" | "sm" | "md" | "lg" | "xl";

const SIZE_CLASSES: Record<AvatarSize, string> = {
  xs: "h-6 w-6 text-xs",
  sm: "h-8 w-8 text-xs",
  md: "h-9 w-9 text-xs",
  lg: "h-11 w-11 text-sm",
  xl: "h-20 w-20 text-xl",
};

function blobToDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onloadend = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error("Không đọc được ảnh đại diện."));
    reader.readAsDataURL(blob);
  });
}

export function UserAvatar({
  memberId,
  name,
  hasAvatar = false,
  avatarVersion = null,
  previewUrl = null,
  size = "sm",
  className,
}: {
  memberId?: string;
  name: string;
  hasAvatar?: boolean;
  avatarVersion?: string | null;
  previewUrl?: string | null;
  size?: AvatarSize;
  className?: string;
}) {
  const { data: fetchedUrl } = useQuery({
    queryKey: ["member-avatar", memberId, avatarVersion],
    queryFn: async () => {
      const blob = await source(`/v1/members/${memberId}/avatar`);
      return blobToDataUrl(blob);
    },
    enabled: Boolean(memberId && hasAvatar && !previewUrl),
    staleTime: 10 * 60_000,
    gcTime: 30 * 60_000,
    retry: false,
  });

  const imgSrc = previewUrl || fetchedUrl || null;
  const initials = getInitials(name);

  return (
    <span
      className={cn(
        "relative inline-flex shrink-0 items-center justify-center overflow-hidden rounded-full bg-primary-soft font-semibold text-primary-soft-foreground ring-1 ring-primary/20 select-none",
        SIZE_CLASSES[size],
        className,
      )}
    >
      {imgSrc ? (
        <img
          src={imgSrc}
          alt={name}
          className="h-full w-full object-cover"
          draggable={false}
        />
      ) : (
        <span>{initials}</span>
      )}
    </span>
  );
}
