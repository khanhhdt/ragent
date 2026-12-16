import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Code2, Download, FlaskConical, Play, RefreshCw, Route, Star, ThumbsDown, ThumbsUp } from "lucide-react";
import { api, json } from "@/lib/api";
import { queryKeys } from "@/lib/query";
import type { Evaluation, EvaluationDatasetInfo, FeedbackReport } from "@/lib/types";
import { cn, errorMessage } from "@/lib/utils";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState, ErrorAlert, Spinner } from "@/components/ui/empty";
import { Select } from "@/components/ui/input";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { SimpleTooltip } from "@/components/ui/tooltip";

const metricLabels: Record<string, string> = {
  recall_at_10: "Recall@10",
  mrr_at_10: "MRR@10",
  ndcg_at_10: "nDCG@10",
  evidence_recall_at_10: "Evidence@10",
  followup_recall_at_10: "Follow-up@10",
  filter_precision: "Chính xác lọc",
  answer_coverage: "Độ phủ trả lời",
  reference_match: "Khớp đáp án",
  citation_accuracy: "Chính xác trích dẫn",
  abstention_accuracy: "Từ chối đúng",
  ragas_faithfulness: "RAGAS Faithfulness",
  ragas_response_relevancy: "RAGAS Relevancy",
  ragas_context_recall: "RAGAS Context Recall",
  ragas_factual_correctness: "RAGAS Factual",
};

const routerMetricLabels: Record<string, string> = {
  chitchat_precision: "Precision",
  chitchat_recall: "Recall",
  false_positive_rate: "Tỷ lệ bắt nhầm (FPR)",
  intent_accuracy: "Đúng ý định",
};

const categoryLabels: Record<string, string> = {
  single_hop: "Tra cứu đơn giản",
  multi_evidence: "Tổng hợp nhiều đoạn",
  table: "Bảng biểu & số liệu",
  cross_lingual: "Hỏi tiếng Việt / Tài liệu Anh",
  followup: "Hỏi nối tiếp (Multi-turn)",
  filtered: "Lọc metadata",
  unanswerable: "Ngoài phạm vi (Từ chối)",
  general: "Chung",
};

const feedbackReasonLabels: Record<string, string> = {
  wrong_answer: "Sai thông tin",
  missing_info: "Không tìm thấy / Thiếu ý",
  bad_citation: "Trích dẫn chưa khớp",
  incomplete: "Trả lời chưa đầy đủ",
  other: "Khác",
};

const methodLabels: Record<string, string> = {
  hybrid_rerank: "Hybrid + Rerank",
  hybrid: "Hybrid (Vector + BM25)",
  dense: "Vector (Dense)",
  vector: "Vector",
  bm25: "Từ khóa (BM25)",
};

export function EvalPage() {
  const queryClient = useQueryClient();
  const [selectedDataset, setSelectedDataset] = useState("golden-bizdocbench-v1");
  const [evaluation, setEvaluation] = useState<Evaluation | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [showRawJson, setShowRawJson] = useState(false);
  const [feedbackFilter, setFeedbackFilter] = useState<"all" | "down" | "up">("all");
  const toast = useToast();

  const { data: datasets = [] } = useQuery({
    queryKey: queryKeys.evalDatasets,
    queryFn: () => api<EvaluationDatasetInfo[]>("/v1/evaluations/datasets"),
    staleTime: 60_000,
  });

  useEffect(() => {
    if (datasets.length > 0 && !datasets.some((item) => item.id === selectedDataset)) {
      setSelectedDataset(datasets[0].id);
    }
  }, [datasets, selectedDataset]);

  const {
    data: feedbackReport = null,
    isFetching: loadingFeedback,
  } = useQuery({
    queryKey: queryKeys.evalFeedback(feedbackFilter),
    queryFn: async () => {
      const qs = feedbackFilter === "all" ? "?limit=50" : `?rating=${feedbackFilter}&limit=50`;
      return api<FeedbackReport>(`/v1/evaluations/feedback${qs}`).catch(() => null);
    },
  });

  async function refreshFeedback() {
    await queryClient.invalidateQueries({ queryKey: queryKeys.evalFeedback(feedbackFilter) });
    toast.info("Đã làm mới log phản hồi người dùng.");
  }

  function exportNegativeCases() {
    const items = (feedbackReport?.items || []).filter((item) => item.rating === "down" && item.readable);
    if (items.length === 0) {
      toast.info("Chưa có phản hồi tiêu cực nào để xuất mẫu Golden Dataset.");
      return;
    }
    const payload = {
      version: "golden-feedback-draft",
      description: "Các câu hỏi xuất từ phản hồi chưa tốt của người dùng để rà soát và bổ sung vào Golden Dataset.",
      cases: items.map((item, idx) => ({
        id: `fb-${idx + 1}-${item.message_id.slice(0, 8)}`,
        language: /[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]/i.test(item.question)
          ? "vi"
          : "en",
        split: "tune",
        category: item.reason || "single_hop",
        question: item.question,
        expected: "",
        relevant_titles: item.cited_titles,
        feedback_comment: item.comment || "",
      })),
    };
    const blob = new Blob([JSON.stringify(payload, null, 2) + "\n"], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `ragent-feedback-cases-${new Date().toISOString().slice(0, 10)}.json`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
    toast.success(`Đã xuất ${items.length} câu hỏi mẫu sang JSON.`);
  }

  useEffect(() => {
    if (!evaluation || (evaluation.status !== "queued" && evaluation.status !== "running")) return;
    const timer = setInterval(() => {
      void api<Evaluation>(`/v1/evaluations/${evaluation.id}`)
        .then(setEvaluation)
        .catch((e) => setError(errorMessage(e)));
    }, 2200);
    return () => clearInterval(timer);
  }, [evaluation?.id, evaluation?.status]);

  async function startEvaluation() {
    setBusy(true);
    setError("");
    try {
      const started = await api<Evaluation>("/v1/evaluations", json("POST", { dataset: selectedDataset }));
      setEvaluation(started);
      toast.info(`Đã khởi chạy phiên đánh giá ${selectedDataset}.`);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  }

  const activeDataset = datasets.find((item) => item.id === selectedDataset);
  const variants = evaluation?.result?.variants ? Object.entries(evaluation.result.variants) : [];
  const allMetricKeys = Array.from(
    new Set(variants.flatMap(([, variant]) => Object.keys(variant.metrics || {}))),
  );
  const bestByMetric: Record<string, number> = {};
  for (const key of allMetricKeys) {
    const scores = variants
      .map(([, v]) => v.metrics?.[key])
      .filter((val): val is number => typeof val === "number");
    if (scores.length > 1) {
      bestByMetric[key] = Math.max(...scores);
    }
  }
  const primaryVariant =
    evaluation?.result?.variants?.hybrid_rerank ||
    evaluation?.result?.variants?.hybrid ||
    variants[0]?.[1];
  const categoryRows = primaryVariant?.by_category ? Object.entries(primaryVariant.by_category) : [];
  const routerResult = evaluation?.result?.router;

  return (
    <div className="space-y-5">
      <Card className="flex flex-col justify-between gap-4 p-5 sm:flex-row sm:items-center">
        <div className="min-w-0 flex-1 space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-base font-semibold">Đánh giá chất lượng RAG</h2>
            <Badge variant="outline">Việt – Anh</Badge>
            {activeDataset && (
              <Badge variant="secondary">
                {activeDataset.cases} câu hỏi ({activeDataset.test_cases} test)
              </Badge>
            )}
          </div>
          <p className="text-sm text-muted-foreground">
            {activeDataset?.description ||
              "Đo lường Recall@10, MRR@10, nDCG@10, Evidence@10, Follow-up, Filter Precision, Chitchat Router và tỷ lệ từ chối đúng."}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2.5">
          {datasets.length > 0 && (
            <Select
              aria-label="Chọn bộ dữ liệu đánh giá"
              value={selectedDataset}
              onChange={(e) => setSelectedDataset(e.target.value)}
              className="h-10 w-56 text-xs"
            >
              {datasets.map((ds) => (
                <option key={ds.id} value={ds.id}>
                  {ds.version} ({ds.cases} câu)
                </option>
              ))}
            </Select>
          )}
          <Button
            size="lg"
            disabled={busy || evaluation?.status === "queued" || evaluation?.status === "running"}
            onClick={() => void startEvaluation()}
          >
            {busy || evaluation?.status === "queued" || evaluation?.status === "running" ? (
              <Spinner />
            ) : (
              <Play className="h-4 w-4" />
            )}
            Chạy đánh giá
          </Button>
        </div>
      </Card>

      <ErrorAlert error={error} />

      {!evaluation ? (
        <EmptyState
          icon={<FlaskConical className="h-5 w-5" />}
          title="Chưa có phiên đánh giá trong phiên này"
          description="Kiểm chứng truy xuất, trích dẫn, bộ lọc metadata, hội thoại nối tiếp."
        />
      ) : (
        <div className="space-y-4">
          {routerResult?.enabled && (
            <Card className="p-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Route className="h-4 w-4 text-primary" />
                  <h3 className="text-sm font-semibold">Semantic Chitchat Router</h3>
                  <Badge variant="outline">{routerResult.cases} câu kiểm thử</Badge>
                  {typeof routerResult.threshold === "number" && (
                    <Badge variant="secondary">Ngưỡng: {routerResult.threshold}</Badge>
                  )}
                </div>
                <Badge variant={routerResult.failures?.length ? "warning" : "success"}>
                  {routerResult.failures?.length ? `${routerResult.failures.length} lỗi` : "0 lỗi"}
                </Badge>
              </div>
              <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                {Object.entries(routerResult.metrics || {}).map(([key, value]) => (
                  <div key={key} className="rounded-lg border border-border bg-muted/35 p-3">
                    <p className="text-xs text-muted-foreground">{routerMetricLabels[key] || key}</p>
                    <p className="mt-1 font-mono text-lg font-semibold">{Math.round(value * 100)}%</p>
                  </div>
                ))}
              </div>
            </Card>
          )}

          <Card className="p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-2.5">
                <StatusBadge value={evaluation.status} />
                {evaluation.result?.dataset_version && (
                  <Badge variant="secondary">Bộ dữ liệu: {evaluation.result.dataset_version}</Badge>
                )}
                {typeof evaluation.result?.cases === "number" && (
                  <Badge variant="outline">{evaluation.result.cases} câu hỏi</Badge>
                )}
                {evaluation.result?.configuration?.embedder && (
                  <Badge variant="outline">
                    Embedder: {String(evaluation.result.configuration.embedder)}
                  </Badge>
                )}
              </div>
              {evaluation.result && (
                <Button variant="ghost" size="sm" onClick={() => setShowRawJson((v) => !v)}>
                  <Code2 className="h-4 w-4" /> {showRawJson ? "Ẩn JSON" : "Xem JSON gốc"}
                </Button>
              )}
            </div>

            {variants.length > 0 && (
              <div className="mt-5 overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-border bg-muted/40 text-xs font-medium text-muted-foreground">
                    <tr>
                      <th className="px-3.5 py-2.5">Phương pháp</th>
                      {allMetricKeys.map((key) => (
                        <th key={key} className="px-3.5 py-2.5">
                          {metricLabels[key] || key}
                        </th>
                      ))}
                      <th className="px-3.5 py-2.5 text-right">Lỗi</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {variants.map(([mode, variant]) => (
                      <tr key={mode} className="hover:bg-muted/25">
                        <td className="px-3.5 py-3 font-medium">
                          <SimpleTooltip label={`Mã phương pháp: ${mode}`}>
                            <span>
                              <Badge variant={mode.startsWith("hybrid") ? "default" : "secondary"}>
                                {methodLabels[mode] || mode}
                              </Badge>
                            </span>
                          </SimpleTooltip>
                        </td>
                        {allMetricKeys.map((key) => {
                          const score = variant.metrics?.[key];
                          if (typeof score !== "number") {
                            return (
                              <td key={key} className="px-3.5 py-3 text-muted-foreground">
                                —
                              </td>
                            );
                          }
                          const pct = Math.round(score * 100);
                          const isBest =
                            typeof bestByMetric[key] === "number" && score === bestByMetric[key];
                          const bandBg =
                            pct >= 85
                              ? "bg-success/8"
                              : pct >= 65
                                ? "bg-info/6"
                                : "bg-warning/10";
                          const barFill =
                            pct >= 85
                              ? "bg-success"
                              : pct >= 65
                                ? "bg-primary"
                                : "bg-warning";

                          return (
                            <td key={key} className={cn("px-3.5 py-3", bandBg)}>
                              <div className="flex items-center gap-2">
                                <span
                                  className={cn(
                                    "inline-flex w-14 items-center gap-1 font-mono text-xs",
                                    isBest
                                      ? "font-bold text-primary"
                                      : "font-semibold text-foreground",
                                  )}
                                >
                                  {pct}%
                                  {isBest && (
                                    <Star
                                      className="h-3 w-3 shrink-0 fill-primary text-primary"
                                      aria-label="Tốt nhất cột"
                                    />
                                  )}
                                </span>
                                <div className="h-1.5 w-16 overflow-hidden rounded-full bg-background/80">
                                  <div
                                    className={cn("h-full rounded-full transition-[width]", barFill)}
                                    style={{ width: `${Math.min(100, Math.max(0, pct))}%` }}
                                  />
                                </div>
                              </div>
                            </td>
                          );
                        })}
                        <td className="px-3.5 py-3 text-right">
                          <Badge variant={variant.failures?.length ? "warning" : "success"}>
                            {variant.failures?.length || 0}
                          </Badge>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {categoryRows.length > 1 && (
              <div className="mt-6 border-t border-border pt-5">
                <h3 className="text-xs font-semibold text-muted-foreground">
                  Phân tích theo nhóm câu hỏi (chế độ tối ưu nhất)
                </h3>
                <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                  {categoryRows.map(([cat, metrics]) => (
                    <div key={cat} className="rounded-lg border border-border bg-muted/25 p-3.5">
                      <p className="text-xs font-semibold text-foreground">{categoryLabels[cat] || cat}</p>
                      <div className="mt-2 space-y-1 text-xs">
                        {Object.entries(metrics).map(([metricKey, val]) => (
                          <div key={metricKey} className="flex items-center justify-between text-muted-foreground">
                            <span>{metricLabels[metricKey] || metricKey}</span>
                            <span className="font-mono font-semibold text-foreground">
                              {Math.round(val * 100)}%
                            </span>
                          </div>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {showRawJson && evaluation.result && (
              <pre className="mt-4 max-h-[420px] overflow-auto rounded-lg border border-border bg-muted/40 p-4 text-xs">
                {JSON.stringify(evaluation.result, null, 2)}
              </pre>
            )}
          </Card>
        </div>
      )}

      {/* User feedback log & Evaluation Flywheel */}
      <Card className="p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <h3 className="text-sm font-semibold">Phản hồi người dùng</h3>
              {feedbackReport && (
                <Badge variant="outline">{feedbackReport.summary.total} phản hồi</Badge>
              )}
            </div>
            <p className="mt-0.5 text-xs text-muted-foreground">
              Theo dõi mức độ hài lòng thực tế và xuất các ca cần xem lại sang mẫu Golden Dataset để cải thiện RAG liên tục.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Tabs value={feedbackFilter} onValueChange={(v) => setFeedbackFilter(v as "all" | "down" | "up")}>
              <TabsList aria-label="Lọc phản hồi người dùng">
                <TabsTrigger value="all">Tất cả</TabsTrigger>
                <TabsTrigger value="down">
                  <ThumbsDown className="h-3 w-3" /> Cần xem lại
                </TabsTrigger>
                <TabsTrigger value="up">
                  <ThumbsUp className="h-3 w-3" /> Hữu ích
                </TabsTrigger>
              </TabsList>
            </Tabs>
            <Button
              variant="outline"
              size="sm"
              className="h-8 text-xs"
              disabled={loadingFeedback}
              onClick={() => void refreshFeedback()}
            >
              <RefreshCw className={cn("h-3.5 w-3.5", loadingFeedback && "animate-spin")} />
              Làm mới
            </Button>
            <Button
              variant="secondary"
              size="sm"
              className="h-8 text-xs"
              disabled={!feedbackReport?.items.some((i) => i.rating === "down" && i.readable)}
              onClick={exportNegativeCases}
            >
              <Download className="h-3.5 w-3.5" />
              Xuất JSON (Golden)
            </Button>
          </div>
        </div>

        {feedbackReport && (
          <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-lg border border-border bg-muted/30 p-3">
              <p className="text-xs text-muted-foreground">Tổng phản hồi</p>
              <p className="mt-1 font-mono text-lg font-semibold">{feedbackReport.summary.total}</p>
            </div>
            <div className="rounded-lg border border-border bg-muted/30 p-3">
              <p className="text-xs text-muted-foreground">Tỷ lệ hài lòng</p>
              <p className="mt-1 font-mono text-lg font-semibold">
                {feedbackReport.summary.satisfaction_rate !== null
                  ? `${Math.round(feedbackReport.summary.satisfaction_rate * 100)}%`
                  : "—"}
              </p>
            </div>
            <div className="rounded-lg border border-border bg-muted/30 p-3">
              <p className="inline-flex items-center gap-1 text-xs text-muted-foreground">
                <ThumbsUp className="h-3.5 w-3.5 text-success" /> Hữu ích
              </p>
              <p className="mt-1 font-mono text-lg font-semibold">{feedbackReport.summary.up}</p>
            </div>
            <div className="rounded-lg border border-border bg-muted/30 p-3">
              <p className="inline-flex items-center gap-1 text-xs text-muted-foreground">
                <ThumbsDown className="h-3.5 w-3.5 text-warning" /> Cần xem lại
              </p>
              <p className="mt-1 font-mono text-lg font-semibold">{feedbackReport.summary.down}</p>
            </div>
          </div>
        )}

        {feedbackReport && Object.keys(feedbackReport.summary.by_reason).length > 0 && (
          <div className="mt-3 flex flex-wrap items-center gap-1.5 text-xs">
            <span className="text-muted-foreground">Phân loại lý do chưa tốt:</span>
            {Object.entries(feedbackReport.summary.by_reason).map(([reason, count]) => (
              <Badge key={reason} variant="warning">
                {feedbackReasonLabels[reason] || reason}: {count}
              </Badge>
            ))}
          </div>
        )}

        <div className="mt-4">
          {!feedbackReport || feedbackReport.items.length === 0 ? (
            <EmptyState
              icon={<ThumbsUp className="h-5 w-5" />}
              title="Chưa có phản hồi nào"
              description="Khi người dùng đánh giá hữu ích hoặc chưa tốt dưới câu trả lời ở tab Hỏi đáp, log sẽ hiển thị tại đây."
            />
          ) : (
            <div className="divide-y divide-border rounded-lg border border-border">
              {feedbackReport.items.map((item) => (
                <div key={item.message_id} className="space-y-1.5 p-3.5 text-sm">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Badge variant={item.rating === "up" ? "success" : "warning"}>
                        {item.rating === "up" ? (
                          <ThumbsUp className="h-3 w-3" />
                        ) : (
                          <ThumbsDown className="h-3 w-3" />
                        )}
                        {item.rating === "up" ? "Hữu ích" : "Chưa tốt"}
                      </Badge>
                      {item.reason && (
                        <Badge variant="outline">
                          {feedbackReasonLabels[item.reason] || item.reason}
                        </Badge>
                      )}
                      {item.status === "insufficient_evidence" && (
                        <Badge variant="secondary">Thiếu bằng chứng</Badge>
                      )}
                      <span className="text-xs text-muted-foreground">{item.member_name}</span>
                    </div>
                    <span className="text-xs text-muted-foreground">
                      {new Date(item.updated_at).toLocaleString("vi-VN")}
                    </span>
                  </div>
                  <p className="font-medium text-foreground">{item.question}</p>
                  {item.answer && (
                    <p className="line-clamp-2 text-xs text-muted-foreground">{item.answer}</p>
                  )}
                  {item.comment && (
                    <p className="rounded-md bg-muted/50 px-2.5 py-1.5 text-xs text-foreground">
                      Góp ý: “{item.comment}”
                    </p>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      </Card>
    </div>
  );
}
