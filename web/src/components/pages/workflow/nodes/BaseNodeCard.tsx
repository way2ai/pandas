// 把 5 种节点共通的“外框、图标、选中高亮、
// 运行态颜色（蓝=运行中 / 绿=成功+耗时 / 红=失败）、
// 校验报错红框”抽成一个统一外壳（DRY 原则）
import { useWorkflowEditorStore } from "@/stores/workflowEditorStore";
import { useWorkflowRunStore } from "@/stores/workflowRunStore";
import { CheckCircle2, Clock, Loader2, XCircle } from "lucide-react";
import type { ReactNode } from "react";

interface BaseNodeCardProps {
  nodeId: string;
  title: string;
  accentClass: string; // 顶部图标配色，如 "bg-emerald-500"
  icon: ReactNode;
  selected?: boolean;
  children?: ReactNode;
}

export function BaseNodeCard({
  nodeId,
  title,
  accentClass,
  icon,
  selected,
  children,
}: BaseNodeCardProps) {
  // 精准订阅当前节点的运行态：只有本节点状态变化时才重渲染！
  const runState = useWorkflowRunStore((s) => s.nodeStates[nodeId]);
  // 检查当前节点有没有静态校验报错
  const hasValidationError = useWorkflowEditorStore((s) =>
    s.validationErrors.some((e) => e.node_id === nodeId),
  );

  // 根据运行态 / 校验态 / 选中态决定边框颜色（优先级：失败/报错 > 运行中 > 成功 > 选中 > 默认）
  let borderClass = "border-border";
  if (runState?.status === "failed" || hasValidationError) {
    borderClass = "border-red-500 ring-2 ring-red-200";
  } else if (runState?.status === "waiting_human") {
    borderClass = "border-amber-500 ring-2 ring-amber-200";
  } else if (runState?.status === "running") {
    borderClass = "border-blue-500 ring-2 ring-blue-200";
  } else if (runState?.status === "succeeded") {
    borderClass = "border-emerald-500 ring-2 ring-emerald-200";
  } else if (selected) {
    borderClass = "border-primary ring-2 ring-primary/20";
  }

  return (
    <div className={`w-56 rounded-xl border bg-card shadow-sm transition-all ${borderClass}`}>
      {/* 头部：图标 + 节点名称 + 右上角运行态徽章 */}
      <div className="flex items-center justify-between gap-2 border-b px-3 py-2">
        <div className="flex items-center gap-2 min-w-0">
          <span
            className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-white ${accentClass}`}
          >
            {icon}
          </span>
          <span className="truncate text-sm font-medium">{title}</span>
        </div>

        {/* 运行态指示器（Step 8 接通 SSE 后会自动点亮！） */}
        {runState?.status === "waiting_human" && (
          <span className="flex items-center gap-1 text-xs text-amber-600">
            <Clock className="h-3.5 w-3.5" />
            待审批
          </span>
        )}
        {runState?.status === "running" && (
          <Loader2 className="h-4 w-4 shrink-0 animate-spin text-blue-500" />
        )}
        {runState?.status === "succeeded" && (
          <span className="flex items-center gap-1 text-xs text-emerald-600">
            <CheckCircle2 className="h-3.5 w-3.5" />
            {runState.durationMs ?? 0}ms
          </span>
        )}
        {runState?.status === "failed" && <XCircle className="h-4 w-4 shrink-0 text-red-500" />}
      </div>

      {/* 卡片主体：显示节点 ID 与各自简要预览 */}
      <div className="px-3 py-2 text-xs text-muted-foreground">
        <div className="font-mono text-[11px] opacity-70">{nodeId}</div>
        {children}
      </div>
    </div>
  );
}
