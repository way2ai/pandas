// 核心结构 + elkjs 自动布局

import type {
  ConversationVariable,
  GraphDSL,
  ValidationErrorItem,
  WorkflowNodeType,
} from "@/types/workflow";
import {
  addEdge,
  type Connection,
  type Edge,
  type Node,
  type OnEdgesChange,
  type OnNodesChange,
} from "@xyflow/react";
import ELK from "elkjs/lib/elk.bundled.js";
import { create } from "zustand";

// React Flow 节点 data 的 TS 类型（必须满足 Record<string, unknown> 约束）
export type FlowNodeData = {
  label: string;
  config: Record<string, unknown>;
};

// 泛型 Node<FlowNodeData, WorkflowNodeType>：告诉 React Flow 我们的节点 data 和 type 精确长什么样
export type FlowNode = Node<FlowNodeData, WorkflowNodeType>;

// 实例化一个全局 ELK 自动布局引擎（elkjs 采用分层有向图算法 layered，非常适合流程图）
const elk = new ELK();

// 5 种新拖入节点的默认配置工厂（与后端 Pydantic Schema 保持一致）
function defaultConfigFor(type: WorkflowNodeType): {
  label: string;
  config: Record<string, unknown>;
} {
  switch (type) {
    case "start":
      return { label: "开始", config: { variables: [] } };
    case "llm":
      return {
        label: "大模型",
        config: {
          model_name: "default",
          model_provider: "openai",
          model_params: {
            temperature: 0.7,
            seed: null,
            max_tokens: null,
            stop: null,
            n: 1,
            presence_penalty: 0,
            frequency_penalty: 0,
            reasoning_effort: null,
          },
          system_prompt: "",
          user_prompt: "",
          timeout_sec: 60,
          retry_count: 0,
          separate_reasoning: true,
        },
      };
    case "condition":
      return {
        label: "条件分支",
        config: {
          branches: [
            {
              handle_id: "if",
              logical_operator: "and",
              conditions: [{ variable: "", operator: "eq", value: "" }],
            },
          ],
          default_handle: "else",
        },
      };
    case "http":
      return {
        label: "HTTP 请求",
        config: {
          method: "GET",
          url: "",
          headers: [],
          query_params: [],
          body_type: "none",
          body: null,
          verify_ssl: true,
          timeout_sec: 30,
        },
      };
    case "human":
      return {
        label: "人工审批",
        config: {
          title: "人工审批",
          prompt: "请确认是否继续执行？",
          form_fields: [],
        },
      };
    case "end":
      return { label: "结束", config: { out_text: "" } };
  }
}

// 适配器 1：后端 GraphDSL -> React Flow 的 nodes / edges
export function dslToFlow(dsl: GraphDSL): { nodes: FlowNode[]; edges: Edge[] } {
  const nodes: FlowNode[] = dsl.nodes.map((n) => ({
    id: n.id,
    type: n.type,
    position: n.position,
    data: { label: n.label, config: n.data.config },
  }));
  const edges: Edge[] = dsl.edges.map((e) => ({
    id: e.id,
    source: e.source,
    target: e.target,
    sourceHandle: e.sourceHandle ?? undefined,
    label: e.label ?? undefined,
  }));
  return { nodes, edges };
}

// 适配器 2：React Flow 的 nodes / edges + 会话变量 -> 后端 GraphDSL（保存 & 校验时调用）
export function flowToDsl(
  nodes: FlowNode[],
  edges: Edge[],
  conversationVariables: ConversationVariable[] = [],
): GraphDSL {
  return {
    version: "1.0",
    nodes: nodes.map((n) => ({
      id: n.id,
      label: n.data.label,
      type: (n.type ?? "llm") as WorkflowNodeType,
      position: { x: Math.round(n.position.x), y: Math.round(n.position.y) },
      data: { config: n.data.config },
    })),
    edges: edges.map((e) => ({
      id: e.id,
      label: typeof e.label === "string" ? e.label : null,
      source: e.source,
      target: e.target,
      sourceHandle: e.sourceHandle ?? null,
    })),
    conversation_variables: conversationVariables,
  };
}

interface WorkflowEditorState {
  workflowId: string | null;
  name: string;
  description: string | null;
  /** 当前画布已加载/已保存的草稿乐观锁版本号（对应后端 workflows.draft_version） */
  draftVersion: number | null;
  nodes: FlowNode[];
  edges: Edge[];
  conversationVariables: ConversationVariable[];
  selectedNodeId: string | null;
  isDirty: boolean; // 是否有未保存的改动
  validationErrors: ValidationErrorItem[];

  // Actions
  /**
   * 用后端拉取的工作流详情初始化编辑器画布状态。
   *
   * 参数:
   *   id: 工作流 UUID
   *   name: 工作流名称
   *   description: 工作流描述
   *   dsl: 画布草稿 DSL
   *   draftVersion: 后端当前乐观锁版本号（从 1 开始）
   */
  initWorkflow: (
    id: string,
    name: string,
    description: string | null,
    dsl: GraphDSL,
    draftVersion: number,
  ) => void;
  onNodesChange: OnNodesChange<FlowNode>;
  onEdgesChange: OnEdgesChange<Edge>;
  onConnect: (connection: Connection) => void;
  selectNode: (id: string | null) => void;
  addNode: (type: WorkflowNodeType) => void;
  updateNodeLabel: (nodeId: string, label: string) => void;
  updateNodeConfig: (nodeId: string, patch: Record<string, unknown>) => void;
  deleteNode: (nodeId: string) => void;
  addConversationVariable: (variable: ConversationVariable) => void;
  updateConversationVariable: (index: number, variable: ConversationVariable) => void;
  deleteConversationVariable: (index: number) => void;
  setValidationErrors: (errors: ValidationErrorItem[]) => void;
  /**
   * 标记画布已保存并同步推进本地乐观锁版本号，确保下一次保存携带最新的 expected_version。
   *
   * 参数:
   *   nextVersion: 后端更新接口返回的最新 draft_version（可选）
   */
  markSaved: (nextVersion?: number) => void;
  autoLayout: () => Promise<void>;
  toDSL: () => GraphDSL;
}

export const useWorkflowEditorStore = create<WorkflowEditorState>((set, get) => ({
  workflowId: null,
  name: "",
  description: null,
  draftVersion: null,
  nodes: [],
  edges: [],
  conversationVariables: [],
  selectedNodeId: null,
  isDirty: false,
  validationErrors: [],

  initWorkflow: (id, name, description, dsl, draftVersion) => {
    const { nodes, edges } = dslToFlow(dsl);
    set({
      workflowId: id,
      name,
      description,
      draftVersion,
      nodes,
      edges,
      conversationVariables: dsl.conversation_variables ?? [],
      selectedNodeId: null,
      isDirty: false,
      validationErrors: [],
    });
  },

  // React Flow 官方提供的不可变更新工具：处理拖拽移动、选中、键盘删除等
  onNodesChange: (changes) => set({ nodes: changes.applyTo(get().nodes), isDirty: true }),

  onEdgesChange: (changes) => set({ edges: changes.applyTo(get().edges), isDirty: true }),

  onConnect: (connection) =>
    set({
      edges: addEdge(
        { ...connection, id: `e_${connection.source}_${connection.target}_${Date.now()}` },
        get().edges,
      ),
      isDirty: true,
    }),

  selectNode: (id) => set({ selectedNodeId: id }),

  addNode: (type) => {
    const { nodes } = get();
    const id = `${type}_${Date.now().toString().slice(-4)}`;
    const { label, config } = defaultConfigFor(type);
    const newNode: FlowNode = {
      id,
      type,
      // 错开一点坐标，避免连续点添加时叠在同一个点上
      position: { x: 180 + nodes.length * 40, y: 160 + (nodes.length % 4) * 40 },
      data: { label, config },
    };
    set({ nodes: [...nodes, newNode], selectedNodeId: id, isDirty: true });
  },

  updateNodeLabel: (nodeId, label) =>
    set({
      // .map() 遍历返回新数组：命中目标节点时用 ... 浅拷贝外层和 data，只覆盖 label
      nodes: get().nodes.map((n) => (n.id === nodeId ? { ...n, data: { ...n.data, label } } : n)),
      isDirty: true,
    }),

  updateNodeConfig: (nodeId, patch) =>
    set({
      nodes: get().nodes.map((n) =>
        n.id === nodeId ? { ...n, data: { ...n.data, config: { ...n.data.config, ...patch } } } : n,
      ),
      isDirty: true,
    }),

  deleteNode: (nodeId) =>
    set({
      // .filter() 返回不含被删节点的新数组，并顺手清理掉连在它身上的所有边
      nodes: get().nodes.filter((n) => n.id !== nodeId),
      edges: get().edges.filter((e) => e.source !== nodeId && e.target !== nodeId),
      selectedNodeId: get().selectedNodeId === nodeId ? null : get().selectedNodeId,
      isDirty: true,
    }),

  addConversationVariable: (variable) =>
    set({
      conversationVariables: [...get().conversationVariables, variable],
      isDirty: true,
    }),

  updateConversationVariable: (index, variable) =>
    set({
      conversationVariables: get().conversationVariables.map((v, i) =>
        i === index ? variable : v,
      ),
      isDirty: true,
    }),

  deleteConversationVariable: (index) =>
    set({
      conversationVariables: get().conversationVariables.filter((_, i) => i !== index),
      isDirty: true,
    }),

  setValidationErrors: (errors) => set({ validationErrors: errors }),
  // 使用条件展开 `...(nextVersion !== undefined ? { draftVersion: nextVersion } : {})`：
  // 只有传入了新版本号才覆盖 draftVersion，避免传 undefined 时把已有版本号清空
  markSaved: (nextVersion) =>
    set({
      isDirty: false,
      ...(nextVersion !== undefined ? { draftVersion: nextVersion } : {}),
    }),
  toDSL: () => flowToDsl(get().nodes, get().edges, get().conversationVariables),

  // elkjs 一键水平自动布局（从左到右 RIGHT，节点间距 80px）
  autoLayout: async () => {
    const { nodes, edges } = get();
    const layouted = await elk.layout({
      id: "root",
      layoutOptions: {
        "elk.algorithm": "layered",
        "elk.direction": "RIGHT",
        "elk.spacing.nodeNode": "60",
        "elk.layered.spacing.nodeNodeBetweenLayers": "100",
      },
      children: nodes.map((n) => ({ id: n.id, width: 220, height: 96 })),
      edges: edges.map((e) => ({ id: e.id, sources: [e.source], targets: [e.target] })),
    });
    const posMap = new Map(
      (layouted.children ?? []).map((c) => [c.id, { x: c.x ?? 0, y: c.y ?? 0 }]),
    );
    set({
      nodes: nodes.map((n) => ({ ...n, position: posMap.get(n.id) ?? n.position })),
      isDirty: true,
    });
  },
}));
