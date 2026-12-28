/**
 * 工作流「监测」视图（参考 Dify 监测大盘）：
 * 展示后端 SQL 聚合的 5 大核心可观测指标：
 * 1. 会话数 / 总运行次数
 * 2. 活跃用户数
 * 3. 会话平均轮次 / 平均耗时
 * 4. 用户满意度占比（赞 / 踩）
 * 5. Token 消耗（输入 / 输出）与费用统计
 */
import { Button } from "@/components/ui/button";
import { workflowApi } from "@/services/workflowApi";
import type { WorkflowMetricsResult } from "@/types/workflow";
import {
  Activity,
  Clock,
  Coins,
  MessageSquare,
  RefreshCw,
  ThumbsUp,
  Users,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";

interface WorkflowMonitoringViewProps {
  workflowId: string;
}

export function WorkflowMonitoringView({ workflowId }: WorkflowMonitoringViewProps) {
  const [timeRange, setTimeRange] = useState<"today" | "7d" | "30d">("7d");
  const [metrics, setMetrics] = useState<WorkflowMetricsResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fetchMetrics = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await workflowApi.getMetrics(workflowId, timeRange);
      setMetrics(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载监控指标失败");
    } finally {
      setLoading(false);
    }
  }, [workflowId, timeRange]);

  useEffect(() => {
    void fetchMetrics();
  }, [fetchMetrics]);

  const totalFeedback = (metrics?.like_count ?? 0) + (metrics?.dislike_count ?? 0);
  const totalTokens = (metrics?.total_tokens_in ?? 0) + (metrics?.total_tokens_out ?? 0);

  return (
    <div className="flex-1 overflow-y-auto bg-muted/20 p-6">
      <div className="mx-auto max-w-6xl space-y-6">
        {/* 顶部栏：标题 + 时间周期切换 */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-lg font-semibold text-foreground">监测</h1>
            <p className="mt-1 text-xs text-muted-foreground">
              实时追踪工作流的会话规模、活跃用户、响应耗时、用户满意度与 Token 花费
            </p>
          </div>
          <div className="flex items-center gap-2">
            <select
              className="rounded-md border bg-background px-3 py-1.5 text-xs"
              value={timeRange}
              onChange={(e) => setTimeRange(e.target.value as "today" | "7d" | "30d")}
            >
              <option value="today">今日</option>
              <option value="7d">近 7 日</option>
              <option value="30d">近 30 日</option>
            </select>
            <Button
              variant="outline"
              size="sm"
              disabled={loading}
              onClick={() => void fetchMetrics()}
            >
              <RefreshCw className={`mr-1 h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              刷新
            </Button>
          </div>
        </div>

        {error && (
          <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-2.5 text-xs text-red-700">
            {error}
          </div>
        )}

        {/* 5 大核心指标卡片大盘 */}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {/* 1. 会话数与运行次数 */}
          <div className="rounded-xl border bg-card p-5 shadow-xs">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-muted-foreground">会话数 / 运行次数</span>
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-blue-50 text-blue-600">
                <MessageSquare className="h-4 w-4" />
              </span>
            </div>
            <div className="mt-3 flex items-baseline gap-2">
              <span className="text-2xl font-bold">{metrics?.total_sessions ?? 0}</span>
              <span className="text-xs text-muted-foreground">
                会话 · 共 {metrics?.total_runs ?? 0} 次运行
              </span>
            </div>
          </div>

          {/* 2. 活跃用户数 */}
          <div className="rounded-xl border bg-card p-5 shadow-xs">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-muted-foreground">活跃用户数</span>
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-emerald-50 text-emerald-600">
                <Users className="h-4 w-4" />
              </span>
            </div>
            <div className="mt-3 flex items-baseline gap-2">
              <span className="text-2xl font-bold">{metrics?.active_users ?? 0}</span>
              <span className="text-xs text-muted-foreground">去重触发用户</span>
            </div>
          </div>

          {/* 3. 平均轮次 / 平均耗时 */}
          <div className="rounded-xl border bg-card p-5 shadow-xs">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-muted-foreground">
                会话平均轮次 / 平均耗时
              </span>
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-amber-50 text-amber-600">
                <Clock className="h-4 w-4" />
              </span>
            </div>
            <div className="mt-3 flex items-baseline gap-2">
              <span className="text-2xl font-bold">{metrics?.avg_turns_per_session ?? 0}</span>
              <span className="text-xs text-muted-foreground">
                轮/会话 · 平均 {metrics?.avg_duration_ms ?? 0} ms
              </span>
            </div>
          </div>

          {/* 4. 用户满意度 */}
          <div className="rounded-xl border bg-card p-5 shadow-xs">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-muted-foreground">用户满意度</span>
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-purple-50 text-purple-600">
                <ThumbsUp className="h-4 w-4" />
              </span>
            </div>
            <div className="mt-3 flex items-baseline gap-2">
              <span className="text-2xl font-bold">{metrics?.like_rate ?? 0}%</span>
              <span className="text-xs text-muted-foreground">
                满意 {metrics?.like_count ?? 0} / 不满意 {metrics?.dislike_count ?? 0}
              </span>
            </div>
            {/* 满意度占比可视化进度条 */}
            <div className="mt-3 h-2 w-full overflow-hidden rounded-full bg-muted">
              <div
                className="h-full bg-emerald-500 transition-all"
                style={{
                  width: `${totalFeedback > 0 ? metrics?.like_rate ?? 0 : 0}%`,
                }}
              />
            </div>
          </div>

          {/* 5. Token 消耗与花费 */}
          <div className="rounded-xl border bg-card p-5 shadow-xs sm:col-span-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-muted-foreground">
                Token 消耗与估算花费
              </span>
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-rose-50 text-rose-600">
                <Coins className="h-4 w-4" />
              </span>
            </div>
            <div className="mt-3 flex flex-wrap items-baseline gap-4">
              <div className="flex items-baseline gap-1.5">
                <span className="text-2xl font-bold">{totalTokens.toLocaleString()}</span>
                <span className="text-xs text-muted-foreground">总 Tokens</span>
              </div>
              <div className="flex items-center gap-3 text-xs text-muted-foreground">
                <span>输入：{(metrics?.total_tokens_in ?? 0).toLocaleString()}</span>
                <span>输出：{(metrics?.total_tokens_out ?? 0).toLocaleString()}</span>
                <span className="inline-flex items-center gap-1 rounded bg-muted px-2 py-0.5 font-mono text-foreground">
                  <Activity className="h-3 w-3 text-emerald-600" />${metrics?.total_cost_usd ?? "0"}
                </span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
