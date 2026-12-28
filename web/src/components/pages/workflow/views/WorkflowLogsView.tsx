/**
 * 工作流「日志」视图（从原 WorkflowRunsPage 拆出，嵌入 Dify 风格左侧导航工作台）：
 * - 顶部：标题 + 时间范围（今日 / 近 7 日 / 近 30 日）+ 状态筛选 + 刷新；
 * - 左栏：游标分页运行记录列表（不查大 JSONB，按需“加载更多”）；
 * - 右栏：选中记录的汇总信息、满意度反馈（点赞/点踩）以及按需拉取的脱敏节点 Trace 时间线。
 */
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { workflowApi } from "@/services/workflowApi";
import type { WorkflowRunListItem, WorkflowTraceResult } from "@/types/workflow";
import { Clock, RefreshCw, ThumbsDown, ThumbsUp } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

interface WorkflowLogsViewProps {
  workflowId: string;
}

export function WorkflowLogsView({ workflowId }: WorkflowLogsViewProps) {
  const [runs, setRuns] = useState<WorkflowRunListItem[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [timeRange, setTimeRange] = useState<"today" | "7d" | "30d">("7d");
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [selectedRun, setSelectedRun] = useState<WorkflowRunListItem | null>(null);
  const [trace, setTrace] = useState<WorkflowTraceResult | null>(null);
  const [traceLoading, setTraceLoading] = useState(false);

  // cursor 为 null 时拉取第一页（替换列表）；传 cursor 时拉取下一页（追加到末尾）
  const fetchRuns = useCallback(
    async (cursor: string | null = null) => {
      setLoading(true);
      setError(null);
      try {
        const res = await workflowApi.listRuns(workflowId, {
          cursor,
          limit: 10,
          range: timeRange,
          status: statusFilter || undefined,
        });
        setRuns((prev) => (cursor ? [...prev, ...res.items] : res.items));
        setNextCursor(res.next_cursor);
        setHasMore(res.has_more);
      } catch (err) {
        setError(err instanceof Error ? err.message : "加载运行日志失败");
      } finally {
        setLoading(false);
      }
    },
    [workflowId, timeRange, statusFilter],
  );

  useEffect(() => {
    void fetchRuns(null);
  }, [fetchRuns]);

  const handleFeedback = async (runId: string, fb: "like" | "dislike") => {
    try {
      await workflowApi.submitFeedback(workflowId, runId, fb);
      setRuns((prev) => prev.map((r) => (r.id === runId ? { ...r, feedback: fb } : r)));
      setSelectedRun((prev) => (prev && prev.id === runId ? { ...prev, feedback: fb } : prev));
    } catch (err) {
      setError(err instanceof Error ? err.message : "提交反馈失败");
    }
  };

  // 点击左侧记录：按需请求 /trace 接口，避免列表页一次性拉回大量明细导致 OOM
  const handleSelectRun = async (run: WorkflowRunListItem) => {
    setSelectedRun(run);
    setTrace(null);
    setTraceLoading(true);
    try {
      const data = await workflowApi.getRunTrace(workflowId, run.id);
      setTrace(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载节点轨迹失败");
    } finally {
      setTraceLoading(false);
    }
  };

  return (
    <div className="flex flex-1 flex-col overflow-hidden">
      {/* 顶部筛选栏 */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b bg-background px-6 py-3">
        <div>
          <h1 className="text-base font-semibold text-foreground">日志</h1>
          <p className="text-xs text-muted-foreground">
            查看工作流的运行历史、节点执行明细（Trace）与人工反馈标注
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            className="rounded-md border bg-background px-2.5 py-1.5 text-xs"
            value={timeRange}
            onChange={(e) => setTimeRange(e.target.value as "today" | "7d" | "30d")}
          >
            <option value="today">今日</option>
            <option value="7d">近 7 日</option>
            <option value="30d">近 30 日</option>
          </select>
          <select
            className="rounded-md border bg-background px-2.5 py-1.5 text-xs"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
          >
            <option value="">全部状态</option>
            <option value="succeeded">succeeded</option>
            <option value="failed">failed</option>
            <option value="waiting_human">waiting_human</option>
            <option value="cancelled">cancelled</option>
          </select>
          <Button variant="outline" size="sm" onClick={() => void fetchRuns(null)}>
            <RefreshCw className="mr-1 h-3.5 w-3.5" />
            刷新
          </Button>
        </div>
      </div>

      {error && (
        <div className="border-b bg-red-50 px-6 py-2 text-xs text-red-700">{error}</div>
      )}

      {/* 主体：左栏运行记录列表 + 右栏 Trace 明细 */}
      <div className="flex flex-1 overflow-hidden">
        <aside className="w-80 shrink-0 space-y-2 overflow-y-auto border-r bg-muted/10 p-3">
          {runs.length === 0 && !loading ? (
            <div className="py-12 text-center text-xs text-muted-foreground">暂无运行日志</div>
          ) : (
            runs.map((run) => (
              <button
                key={run.id}
                type="button"
                onClick={() => void handleSelectRun(run)}
                className={`w-full rounded-lg border bg-card p-3 text-left text-xs transition-colors hover:bg-muted/50 ${
                  selectedRun?.id === run.id ? "border-primary ring-1 ring-primary/30" : ""
                }`}
              >
                <div className="flex items-center justify-between">
                  <Badge variant={run.status === "failed" ? "destructive" : "secondary"}>
                    {run.status}
                  </Badge>
                  <span className="flex items-center gap-1 text-muted-foreground">
                    <Clock className="h-3 w-3" />
                    {run.duration_ms ?? 0}ms
                  </span>
                </div>
                <div className="mt-1.5 truncate font-mono text-[11px] text-muted-foreground">
                  {run.id}
                </div>
                <div className="mt-1 flex justify-between text-muted-foreground">
                  <span>
                    {run.total_steps} 步 · {run.total_tokens_in + run.total_tokens_out} tokens
                  </span>
                  <span>
                    {run.created_at ? new Date(run.created_at).toLocaleTimeString() : ""}
                  </span>
                </div>
              </button>
            ))
          )}

          {hasMore && (
            <Button
              variant="outline"
              size="sm"
              className="w-full"
              disabled={loading}
              onClick={() => void fetchRuns(nextCursor)}
            >
              {loading ? "加载中..." : "加载更多"}
            </Button>
          )}
        </aside>

        <section className="flex-1 overflow-y-auto p-6">
          {!selectedRun ? (
            <div className="py-20 text-center text-sm text-muted-foreground">
              点击左侧任意一次运行记录，查看脱敏后的节点执行明细
            </div>
          ) : (
            <div className="mx-auto max-w-3xl space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border bg-muted/20 p-4">
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <Badge variant={selectedRun.status === "failed" ? "destructive" : "secondary"}>
                      {selectedRun.status}
                    </Badge>
                    <span className="font-mono text-xs text-muted-foreground">
                      {selectedRun.id}
                    </span>
                  </div>
                  <div className="text-xs text-muted-foreground">
                    触发方式：{selectedRun.trigger_type} · 总步数：{selectedRun.total_steps} ·
                    Token：{selectedRun.total_tokens_in} in / {selectedRun.total_tokens_out} out ·
                    总耗时：{selectedRun.duration_ms ?? 0}ms
                  </div>
                </div>
                <div className="flex items-center gap-1.5">
                  <Button
                    size="sm"
                    variant={selectedRun.feedback === "like" ? "default" : "outline"}
                    onClick={() => void handleFeedback(selectedRun.id, "like")}
                  >
                    <ThumbsUp className="mr-1 h-3.5 w-3.5" />
                    满意
                  </Button>
                  <Button
                    size="sm"
                    variant={selectedRun.feedback === "dislike" ? "destructive" : "outline"}
                    onClick={() => void handleFeedback(selectedRun.id, "dislike")}
                  >
                    <ThumbsDown className="mr-1 h-3.5 w-3.5" />
                    不满意
                  </Button>
                </div>
              </div>

              {selectedRun.error_message && (
                <div className="rounded-md border border-red-200 bg-red-50 p-3 text-xs text-red-700">
                  {selectedRun.error_message}
                </div>
              )}

              {traceLoading ? (
                <div className="py-12 text-center text-sm text-muted-foreground">
                  加载节点轨迹中...
                </div>
              ) : !trace || trace.events.length === 0 ? (
                <div className="py-12 text-center text-sm text-muted-foreground">
                  该次运行暂无节点轨迹记录
                </div>
              ) : (
                <div className="space-y-3">
                  {trace.events.map((ev, idx) => (
                    <div key={idx} className="space-y-2 rounded-lg border bg-card p-3">
                      <div className="flex items-center justify-between text-xs">
                        <div className="flex items-center gap-2">
                          <Badge variant={ev.event === "node_failed" ? "destructive" : "outline"}>
                            {ev.event}
                          </Badge>
                          {typeof ev.data.node_id === "string" && (
                            <span className="font-mono font-medium">{ev.data.node_id}</span>
                          )}
                        </div>
                        <span className="text-muted-foreground">
                          {new Date(ev.ts * 1000).toLocaleTimeString()}
                        </span>
                      </div>
                      <pre className="max-h-64 overflow-auto rounded bg-muted/50 p-2.5 text-xs">
                        {JSON.stringify(ev.data, null, 2)}
                      </pre>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
