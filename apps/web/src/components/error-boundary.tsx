import { Component, type ErrorInfo, type ReactNode } from "react";
import { AlertTriangle, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";

interface State {
  hasError: boolean;
  message: string;
}

export class ErrorBoundary extends Component<{ children: ReactNode; resetKey?: string }, State> {
  state: State = { hasError: false, message: "" };

  static getDerivedStateFromError(error: Error): State {
    return {
      hasError: true,
      message: error?.message || "Đã xảy ra lỗi không mong muốn khi hiển thị màn hình này.",
    };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("[Ragent UI ErrorBoundary]", error, info.componentStack);
  }

  componentDidUpdate(prevProps: { resetKey?: string }) {
    if (this.state.hasError && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ hasError: false, message: "" });
    }
  }

  render() {
    if (!this.state.hasError) return this.props.children;
    return (
      <div className="flex min-h-[320px] items-center justify-center p-6">
        <Card className="w-full max-w-md space-y-4 p-6 text-center">
          <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-danger/12 text-danger">
            <AlertTriangle className="h-5 w-5" />
          </div>
          <div className="space-y-1">
            <h2 className="text-base font-semibold text-foreground">
              Không thể hiển thị màn hình này
            </h2>
            <p className="text-xs leading-relaxed text-muted-foreground">{this.state.message}</p>
          </div>
          <div className="flex justify-center gap-2">
            <Button
              variant="outline"
              onClick={() => this.setState({ hasError: false, message: "" })}
            >
              Thử lại
            </Button>
            <Button onClick={() => window.location.reload()}>
              <RotateCcw className="h-4 w-4" /> Tải lại trang
            </Button>
          </div>
        </Card>
      </div>
    );
  }
}
