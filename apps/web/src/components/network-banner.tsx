import { useEffect, useState } from "react";
import { WifiOff } from "lucide-react";
import { useToast } from "@/components/ui/toast";

export function NetworkStatusBanner() {
  const toast = useToast();
  const [offline, setOffline] = useState(() =>
    typeof navigator !== "undefined" ? !navigator.onLine : false,
  );

  useEffect(() => {
    const onOffline = () => setOffline(true);
    const onOnline = () => {
      setOffline(false);
      toast.success("Đã khôi phục kết nối mạng.");
    };
    window.addEventListener("offline", onOffline);
    window.addEventListener("online", onOnline);
    return () => {
      window.removeEventListener("offline", onOffline);
      window.removeEventListener("online", onOnline);
    };
  }, [toast]);

  if (!offline) return null;

  return (
    <div
      role="status"
      aria-live="assertive"
      className="flex items-center justify-center gap-2 border-b border-warning/30 bg-warning/15 px-4 py-2 text-xs font-medium text-warning"
    >
      <WifiOff className="h-3.5 w-3.5 shrink-0" />
      <span>
        Mất kết nối mạng — các bản nháp bạn đang nhập vẫn được tự động lưu cục bộ và sẽ sẵn sàng
        khi có mạng trở lại.
      </span>
    </div>
  );
}
