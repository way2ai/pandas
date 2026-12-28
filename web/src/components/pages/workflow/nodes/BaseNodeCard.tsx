// 把 6 种节点共通的“外框、图标、功能说明问号、选中高亮、
// 运行态颜色（蓝=运行中 / 绿=成功+耗时 / 红=失败）、
// 校验报错红框、输出字段 output 展示”抽成一个统一外壳（DRY 原则）
import { useWorkflowEditorStore } from "@/stores/workflowEditorStore";
import { useWorkflowRunStore } from "@/stores/workflowRunStore";
import type { WorkflowNodeType } from "@/types/workflow";
import { CheckCircle2, Clock, Loader2, XCircle } from "lucide-react";
import type { ReactNode } from "react";
import { NODE_TYPE_META, type VariableFieldMeta } from "../nodeMetadata";
import { HelpTooltip } from "./panels/HelpTooltip";

interface BaseNodeCardProps {
  nodeId: string;
  nodeType: WorkflowNodeType;
  title: string;
  accentClass: string; // 顶部图标配色，如 "bg-emerald-500"
  icon: ReactNode;
  /** 节点对外输出的字段列表（展示在卡片底部，方便在画布上一眼看懂节点输出） */
  outputFields?: VariableFieldMeta[];
  selected?: boolean;
  children?: ReactNode;
}

export function BaseNodeCard({
  nodeId,
  nodeType,
  title,
  accentClass,
  icon,
  outputFields = [],
  selected,
  children,
}: BaseNodeCardProps) {
  // 精准订阅当前节点的运行态：只有本节点状态变化时才重渲染！
  const runState = useWorkflowRunStore((s) => s.nodeStates[nodeId]);
  // 检查当前节点有没有静态校验报错
  const hasValidationError = useWorkflowEditorStore((s) =>
    s.validationErrors.some((e) => e.node_id === nodeId),
  );

  const nodeMeta = NODE_TYPE_META[nodeType];
  // 画布卡片上只展示顶层输出字段（如 llm 的 text / reasoning_content / usage），避免卡片过长
  const topLevelOutputs = outputFields.filter((f) => !f.name.includes("."));

  // 根据运行态 / 校验态 / 选中态决定边框颜色（优先级：失败/报错 > 审批中 > 运行中 > 成功 > 选中 > 默认）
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
    <div className={`w-60 rounded-xl border bg-card shadow-sm transition-all ${borderClass}`}>
      {/* 头部：图标 + 节点名称 + 功能说明问号 + 右上角运行态徽章 */}
      <div className="flex items-center justify-between gap-2 border-b px-3 py-2">
        <div className="flex min-w-0 items-center gap-1.5">
          <span
            className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-white ${accentClass}`}
          >
            {icon}
          </span>
          <span className="truncate text-sm font-medium">{title}</span>
          <HelpTooltip
            title={`${nodeMeta.label}节点`}
            content={
              <div className="space-y-1">
                <div>{nodeMeta.summary}</div>
                <div className="text-[11px] opacity-85">用法：{nodeMeta.usage}</div>
              </div>
            }
            iconClassName="h-3.5 w-3.5"
          />
        </div>

        {/* 运行态指示器 */}
        {runState?.status === "waiting_human" && (
          <span className="flex shrink-0 items-center gap-1 text-xs text-amber-600">
            <Clock className="h-3.5 w-3.5" />
            待审批
          </span>
        )}
        {runState?.status === "running" && (
          <Loader2 className="h-4 w-4 shrink-0 animate-spin text-blue-500" />
        )}
        {runState?.status === "succeeded" && (
          <span className="flex shrink-0 items-center gap-1 text-xs text-emerald-600">
            <CheckCircle2 className="h-3.5 w-3.5" />
            {runState.durationMs ?? 0}ms
          </span>
        )}
        {runState?.status === "failed" && <XCircle className="h-4 w-4 shrink-0 text-red-500" />}
      </div>

      {/* 卡片主体：显示节点 ID、专属内容（如条件分支桩）与输出字段预览 */}
      <div className="space-y-2 px-3 py-2 text-xs text-muted-foreground">
        <div className="font-mono text-[11px] opacity-70">{nodeId}</div>
        {children}

        {/* 输出字段（Output）预览区：方便用户直观理解该节点可被下游引用的字段 */}
        {topLevelOutputs.length > 0 && (
          <div className="border-t pt-1.5">
            <div className="mb-1 text-[10px] font-medium uppercase tracking-wide opacity-70">
              Output
            </div>
            <div className="flex flex-wrap gap-1">
              {topLevelOutputs.map((field) => (
                <span
                  key={field.name}
                  className="inline-flex items-center gap-1 rounded bg-muted px-1.5 py-0.5 font-mono text-[10px] text-foreground/80"
                >
                  <span>{field.name}</span>
                  {field.isFixed && (
                    <HelpTooltip
                      title={`{{${nodeId}.${field.name}}} (${field.type})`}
                      content={field.description}
                      iconClassName="h-2.5 w-2.5"
                    />
                  )}
                </span>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
