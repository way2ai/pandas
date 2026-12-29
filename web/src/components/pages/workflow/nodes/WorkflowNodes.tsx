import type { FlowNode } from "@/stores/workflowEditorStore";
import type { ConditionNodeConfig, StartNodeConfig } from "@/types/workflow";
import { Handle, Position, type NodeProps } from "@xyflow/react";
import { Bot, Flag, GitBranch, Globe, Play, UserCheck } from "lucide-react";
import { NODE_TYPE_META, type VariableFieldMeta } from "../nodeMetadata";
import { BaseNodeCard } from "./BaseNodeCard";

// 1. 开始节点：只有右侧 source 出口，没有左侧 target 入口；输出为配置的入参列表
export function StartNodeCard({ id, data, selected }: NodeProps<FlowNode>) {
  const cfg = data.config as unknown as StartNodeConfig;
  const outputFields: VariableFieldMeta[] = (cfg.variables ?? [])
    .filter((v) => v.name.trim().length > 0)
    .map((v) => ({
      name: v.name.trim(),
      type: v.type,
      description: `开始节点自定义入参（${v.required ? "必填" : "可选"}）`,
      isFixed: false,
    }));

  return (
    <BaseNodeCard
      nodeId={id}
      nodeType="start"
      title={data.label || "开始"}
      accentClass="bg-emerald-500"
      icon={<Play className="h-3.5 w-3.5" />}
      outputFields={outputFields}
      selected={selected}
    >
      <Handle type="source" position={Position.Right} className="!h-3 !w-3 !bg-emerald-500" />
    </BaseNodeCard>
  );
}

// 2. 条件分支节点：左侧 1 个入口，右侧按 IF / ELIF / ELSE 动态生成多个带 id 的出口桩！
export function ConditionNodeCard({ id, data, selected }: NodeProps<FlowNode>) {
  const cfg = data.config as unknown as ConditionNodeConfig;
  const branches = cfg.branches ?? [];

  const handleRows = [
    ...branches.map((b, idx) => ({
      handleId: b.handle_id,
      badge: idx === 0 ? "IF" : "ELIF",
      meta:
        b.conditions.length > 1
          ? `${b.conditions.length} 条件 · ${b.logical_operator.toUpperCase()}`
          : `${b.conditions.length} 条件`,
    })),
    {
      handleId: "else",
      badge: "ELSE",
      meta: "否则",
    },
  ];

  return (
    <BaseNodeCard
      nodeId={id}
      nodeType="condition"
      title={data.label || "条件分支"}
      accentClass="bg-amber-500"
      icon={<GitBranch className="h-3.5 w-3.5" />}
      outputFields={NODE_TYPE_META.condition.fixedOutputs}
      selected={selected}
    >
      <Handle type="target" position={Position.Left} className="!h-3 !w-3 !bg-amber-500" />
      <div className="mt-2 space-y-1.5">
        {handleRows.map((row) => (
          <div
            key={row.handleId}
            className="relative flex items-center justify-between gap-2 pr-2 text-xs"
          >
            <span className="truncate text-[10px] text-muted-foreground">{row.meta}</span>
            <span className="shrink-0 rounded bg-amber-50 px-1.5 py-0.5 font-semibold text-amber-700">
              {row.badge}
            </span>
            {/* 关键：Handle 的 id 必须等于 handleId，连线时 React Flow 会自动填入 edge.sourceHandle！ */}
            <Handle
              type="source"
              position={Position.Right}
              id={row.handleId}
              className="!-right-3 !h-3 !w-3 !bg-amber-500"
            />
          </div>
        ))}
      </div>
    </BaseNodeCard>
  );
}

// 3. LlmNodeCard：左侧 target + 右侧 source，图标 <Bot />，配色 "bg-indigo-500"
export function LlmNodeCard({ id, data, selected }: NodeProps<FlowNode>) {
  return (
    <BaseNodeCard
      nodeId={id}
      nodeType="llm"
      title={data.label || "大模型"}
      accentClass="bg-indigo-500"
      icon={<Bot className="h-3.5 w-3.5" />}
      outputFields={NODE_TYPE_META.llm.fixedOutputs}
      selected={selected}
    >
      <Handle type="target" position={Position.Left} className="!h-3 !w-3 !bg-indigo-500" />
      <Handle type="source" position={Position.Right} className="!h-3 !w-3 !bg-indigo-500" />
    </BaseNodeCard>
  );
}

// 4. HttpNodeCard：左侧 target + 右侧 source，图标 <Globe />，配色 "bg-sky-500"
export function HttpNodeCard({ id, data, selected }: NodeProps<FlowNode>) {
  return (
    <BaseNodeCard
      nodeId={id}
      nodeType="http"
      title={data.label || "Http"}
      accentClass="bg-sky-500"
      icon={<Globe className="h-3.5 w-3.5" />}
      outputFields={NODE_TYPE_META.http.fixedOutputs}
      selected={selected}
    >
      <Handle type="target" position={Position.Left} className="!h-3 !w-3 !bg-sky-500" />
      <Handle type="source" position={Position.Right} className="!h-3 !w-3 !bg-sky-500" />
    </BaseNodeCard>
  );
}

// 5. 人工审批节点：左侧 target + 右侧 source，挂起等待审批时变黄
export function HumanNodeCard({ id, data, selected }: NodeProps<FlowNode>) {
  return (
    <BaseNodeCard
      nodeId={id}
      nodeType="human"
      title={data.label || "人工审批"}
      accentClass="bg-purple-500"
      icon={<UserCheck className="h-3.5 w-3.5" />}
      outputFields={NODE_TYPE_META.human.fixedOutputs}
      selected={selected}
    >
      <Handle type="target" position={Position.Left} className="!h-3 !w-3 !bg-purple-500" />
      <Handle type="source" position={Position.Right} className="!h-3 !w-3 !bg-purple-500" />
    </BaseNodeCard>
  );
}

// 6. EndNodeCard：只有左侧 target 入口（无右侧出口），图标 <Flag />，配色 "bg-rose-500"
export function EndNodeCard({ id, data, selected }: NodeProps<FlowNode>) {
  return (
    <BaseNodeCard
      nodeId={id}
      nodeType="end"
      title={data.label || "结束"}
      accentClass="bg-rose-500"
      icon={<Flag className="h-3.5 w-3.5" />}
      outputFields={NODE_TYPE_META.end.fixedOutputs}
      selected={selected}
    >
      <Handle type="target" position={Position.Left} className="!h-3 !w-3 !bg-rose-500" />
    </BaseNodeCard>
  );
}

// 必须定义在组件外部！防止每次重渲染导致 React Flow 重建节点
export const workflowNodeTypes = {
  start: StartNodeCard,
  llm: LlmNodeCard,
  condition: ConditionNodeCard,
  http: HttpNodeCard,
  human: HumanNodeCard,
  end: EndNodeCard,
};
