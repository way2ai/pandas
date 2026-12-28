// 运行态数据结构 + 判别联合

import type { WorkflowSSEEvent } from "@/types/workflow";
import { create } from "zustand";

export type NodeRunStatus = "idle" | "running" | "waiting_human" | "succeeded" | "failed";

export interface HumanInterruptInfo {
  run_id: string;
  node_id: string;
  title: string;
  prompt: string;
  form_fields?: { name: string; label: string; type: string; required: boolean }[];
}

export interface NodeRunState {
  status: NodeRunStatus;
  durationMs?: number;
  outputs?: Record<string, unknown>;
  error?: string;
}

export interface LlmStreamBuffer {
  reasoning: string;
  text: string;
}

interface WorkflowRunState {
  runId: string | null;
  status: "idle" | "running" | "waiting_human" | "succeeded" | "failed";
  nodeStates: Record<string, NodeRunState>;
  llmStreams: Record<string, LlmStreamBuffer>;
  pendingInterrupt: HumanInterruptInfo | null;
  finalOutputs: Record<string, unknown> | null;
  totalSteps: number;
  totalTokensIn: number;
  totalTokensOut: number;
  durationMs: number | null;
  error: string | null;

  reset: () => void;
  startRun: () => void;
  resumeRun: () => void;
  handleSSEEvent: (evt: WorkflowSSEEvent) => void;
}

export const useWorkflowRunStore = create<WorkflowRunState>((set) => ({
  runId: null,
  status: "idle",
  nodeStates: {},
  llmStreams: {},
  pendingInterrupt: null,
  finalOutputs: null,
  totalSteps: 0,
  totalTokensIn: 0,
  totalTokensOut: 0,
  durationMs: null,
  error: null,

  reset: () =>
    set({
      runId: null,
      status: "idle",
      nodeStates: {},
      llmStreams: {},
      pendingInterrupt: null,
      finalOutputs: null,
      totalSteps: 0,
      totalTokensIn: 0,
      totalTokensOut: 0,
      durationMs: null,
      error: null,
    }),

  startRun: () =>
    set({
      runId: null,
      status: "running",
      nodeStates: {},
      llmStreams: {},
      pendingInterrupt: null,
      finalOutputs: null,
      error: null,
    }),

  // 审批恢复时保留上游已完成节点状态，仅清空挂起上下文并切回 running
  resumeRun: () =>
    set({
      status: "running",
      pendingInterrupt: null,
      error: null,
    }),

  // 核心亮点：因为 WorkflowSSEEvent 是判别联合，在每个 case 里 evt.data 自动有精确类型提示！
  handleSSEEvent: (evt) =>
    set((state) => {
      switch (evt.event) {
        case "run_started":
          return { runId: evt.data.run_id, status: "running" };

        case "node_started":
          return {
            nodeStates: {
              ...state.nodeStates,
              [evt.data.node_id]: { status: "running" },
            },
          };

        case "llm_chunk": {
          const prev = state.llmStreams[evt.data.node_id] ?? { reasoning: "", text: "" };
          const next: LlmStreamBuffer =
            evt.data.chunk_type === "reasoning"
              ? { ...prev, reasoning: prev.reasoning + evt.data.delta }
              : { ...prev, text: prev.text + evt.data.delta };
          return { llmStreams: { ...state.llmStreams, [evt.data.node_id]: next } };
        }

        case "node_finished":
          return {
            nodeStates: {
              ...state.nodeStates,
              [evt.data.node_id]: {
                status: "succeeded",
                durationMs: evt.data.duration_ms,
                outputs: evt.data.outputs,
              },
            },
          };

        case "node_failed":
          return {
            nodeStates: {
              ...state.nodeStates,
              [evt.data.node_id]: { status: "failed", error: evt.data.error },
            },
          };

        case "run_finished":
          return {
            status: "succeeded",
            finalOutputs: evt.data.outputs,
            totalSteps: evt.data.total_steps,
            totalTokensIn: evt.data.total_tokens_in,
            totalTokensOut: evt.data.total_tokens_out,
            durationMs: evt.data.duration_ms,
          };

        case "run_failed":
          return { status: "failed", error: evt.data.error };

        case "human_interrupt":
          return {
            runId: evt.data.run_id,
            status: "waiting_human",
            pendingInterrupt: evt.data,
            nodeStates: {
              ...state.nodeStates,
              [evt.data.node_id]: { status: "waiting_human" },
            },
          };

        case "ping":
          return state;

        default:
          return state;
      }
    }),
}));
