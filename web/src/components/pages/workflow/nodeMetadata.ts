/**
 * 工作流节点元信息、固定输出字段定义、系统全局变量定义与上游变量计算工具。
 *
 * 设计思想（单一数据源 Single Source of Truth）：
 * - 画布节点卡片（展示 output 字段）
 * - 右侧节点配置面板（展示节点功能问号提示、输出变量列表、系统全局变量列表）
 * - 输入 "/" 触发的 Dify 风格变量下拉选择器
 * 三处 UI 统一从这里读取元数据，保证字段名、类型与后端引擎（nodes/*.py / validator.py / runner.py）严格一致。
 */
import type { FlowNode } from "@/stores/workflowEditorStore";
import type { ConversationVariable, StartNodeConfig, WorkflowNodeType } from "@/types/workflow";
import type { Edge } from "@xyflow/react";

/** 变量数据类型（与后端 StartVariable / 各节点输出对齐，file 与 array[file] 专用于文件附件变量） */
export type VariableDataType =
  | "string"
  | "number"
  | "boolean"
  | "object"
  | "array"
  | "file"
  | "array[file]";

/**
 * 判断某个变量数据类型是否为文件类型（file 或 array[file]）。
 * 用于 HTTP 节点 binary 与 form-data(file) 的变量强约束过滤。
 *
 * 参数:
 *   type: 变量数据类型字面量
 * 返回:
 *   若为文件类型返回 true，否则返回 false
 */
export function isFileVariableType(type: VariableDataType): boolean {
  return type === "file" || type === "array[file]";
}

/** 单个变量字段的元数据描述 */
export interface VariableFieldMeta {
  /** 字段名（或嵌套路径，如 "text"、"usage.total_tokens"、"workflow_id"） */
  name: string;
  /** 数据类型，用于 UI 徽章展示 */
  type: VariableDataType;
  /** 字段含义与用法说明（展示在问号图标 Tooltip 中） */
  description: string;
  /** 是否为系统/节点固定输出变量（固定变量会显示问号说明图标） */
  isFixed: boolean;
}

/** 节点类型的静态元信息（功能说明 + 用法 + 固定输出字段） */
export interface NodeTypeMeta {
  type: WorkflowNodeType;
  label: string;
  /** 节点功能简介 */
  summary: string;
  /** 典型用法提示 */
  usage: string;
  /** 节点主题色点（Tailwind 类名） */
  accentDotClass: string;
  /** 节点固定输出的字段列表（start 节点输出由用户动态配置，固定列表为空） */
  fixedOutputs: VariableFieldMeta[];
}

/** 变量选择器中的分组项（对应一个上游节点或系统全局分组 sys） */
export interface VariableOption {
  /** 所属命名空间：节点 ID 或 "sys" */
  namespace: string;
  /** 字段名 */
  field: string;
  /** 完整引用模板，如 "{{llm_1.text}}" 或 "{{sys.workflow_id}}" */
  template: string;
  type: VariableDataType;
  description: string;
  isFixed: boolean;
}

export interface VariableGroup {
  /** 分组唯一标识：节点 ID 或 "sys" */
  id: string;
  /** 分组标题：节点名称或 "系统全局变量" */
  label: string;
  /** 副标题：节点 ID 或 "sys" */
  subLabel: string;
  /** 颜色标识点 */
  accentDotClass: string;
  /** 是否为系统全局分组 */
  isSystem?: boolean;
  /** 该分组下所有可引用的变量 */
  items: VariableOption[];
}

/** 系统全局变量与会话变量命名空间（与后端 validator.py 保持一致） */
export const SYSTEM_NAMESPACE = "sys";
export const CONVERSATION_NAMESPACE = "conversation";
export const USER_INPUT_NAMESPACE = "userinput";
export const START_INPUT_NAMESPACE = "startinput";

/** 默认对话输入内置变量（Web 入口输入框 -> userinput.query，附件上传 -> startinput.files） */
export const BUILTIN_INPUT_VARIABLES: VariableOption[] = [
  {
    namespace: USER_INPUT_NAMESPACE,
    field: "query",
    template: "{{userinput.query}}",
    type: "string",
    description: "Web 对话底部输入框发送的用户提问文本（默认输入字段）。",
    isFixed: true,
  },
  {
    namespace: START_INPUT_NAMESPACE,
    field: "files",
    template: "{{startinput.files}}",
    type: "array[file]",
    description:
      "Web 对话上传的附件文件列表（仅在开始节点开启文件上传功能后可用，文件存于 MinIO 并带自动过期清理）。",
    isFixed: true,
  },
];

/**
 * 工作流系统全局变量定义（运行期由后端 runner.py 自动注入 state["node_outputs"]["sys"]）。
 * 任意节点均可通过 {{sys.xxx}} 直接引用。
 */
export const SYSTEM_GLOBAL_VARIABLES: VariableFieldMeta[] = [
  {
    name: "workflow_id",
    type: "string",
    description:
      "当前工作流的唯一 ID（UUID）。常用于日志追踪、外部 Webhook 回调或区分不同工作流来源。",
    isFixed: true,
  },
  {
    name: "conversation_id",
    type: "string",
    description:
      "多轮对话唯一 ID（首次对话由系统自动生成，后续轮次自动沿用）。常用于串联同一用户的多轮上下文与会话变量。",
    isFixed: true,
  },
  {
    name: "workflow_run_id",
    type: "string",
    description:
      "本次工作流执行的唯一运行实例 ID（即 run_id / LangGraph thread_id）。常用于链路追踪、幂等去重与结果回传。",
    isFixed: true,
  },
];

/**
 * 6 种节点的功能说明、用法与固定输出字段注册表。
 * Record<WorkflowNodeType, NodeTypeMeta> 确保新增节点类型时 TS 编译期强制补齐元信息。
 */
export const NODE_TYPE_META: Record<WorkflowNodeType, NodeTypeMeta> = {
  start: {
    type: "start",
    label: "开始",
    summary: "工作流的唯一入口节点，负责接收、校验并透传外部入参。",
    usage:
      "在此定义入参名、类型与必填项；下游节点输入 '/' 选择 {{start_id.变量名}} 即可引用，同时全局内置 sys 系统变量。",
    accentDotClass: "bg-emerald-500",
    fixedOutputs: [],
  },
  llm: {
    type: "llm",
    label: "大模型",
    summary: "调用大语言模型处理提示词，支持流式输出与推理过程分离。",
    usage:
      "在 System / User Prompt 中输入 '/' 插入上游变量或系统变量；下游可引用本节点的 text、reasoning_content 与 usage 字段。",
    accentDotClass: "bg-indigo-500",
    fixedOutputs: [
      {
        name: "text",
        type: "string",
        description: "大模型最终生成的正文回答内容，是最常用的输出字段。",
        isFixed: true,
      },
      {
        name: "reasoning_content",
        type: "string",
        description: "推理模型的深度思考过程文本（开启推理分离且模型支持时有值，否则为空字符串）。",
        isFixed: true,
      },
      {
        name: "usage",
        type: "object",
        description:
          "本次调用的 Token 消耗统计对象（含 prompt_tokens / completion_tokens / total_tokens）。",
        isFixed: true,
      },
      {
        name: "usage.total_tokens",
        type: "number",
        description: "本次 LLM 调用消耗的总 Token 数量（输入 + 输出）。",
        isFixed: true,
      },
    ],
  },
  condition: {
    type: "condition",
    label: "条件分支",
    summary: "按 IF / ELIF / ELSE 顺序判断条件并路由执行路径，单分支支持多条件 AND / OR 组合。",
    usage:
      "为 IF 与每个 ELIF 分支配置一条或多条判断规则（支持 '/' 选变量），并将右侧对应桩连线到不同下游节点；全不满足时走 ELSE。",
    accentDotClass: "bg-amber-500",
    fixedOutputs: [
      {
        name: "matched_branch",
        type: "string",
        description: "最终命中的分支 handle_id（如 if / elif_1，所有分支均未命中时为 'else'）。",
        isFixed: true,
      },
    ],
  },
  http: {
    type: "http",
    label: "HTTP 请求",
    summary: "向外部 API 发起 HTTP 请求（内置 SSRF 内网访问防护与超时控制）。",
    usage:
      "URL 与请求体均支持输入 '/' 引用变量；下游可通过 status_code、body、headers 获取接口响应数据。",
    accentDotClass: "bg-sky-500",
    fixedOutputs: [
      {
        name: "status_code",
        type: "number",
        description: "HTTP 响应状态码（如 200、404、500），常配合条件分支判断接口是否成功。",
        isFixed: true,
      },
      {
        name: "body",
        type: "string",
        description: "HTTP 响应正文字符串（JSON 或纯文本），可直接喂给下游 LLM 节点解析总结。",
        isFixed: true,
      },
      {
        name: "headers",
        type: "object",
        description: "HTTP 响应头键值对字典对象。",
        isFixed: true,
      },
      {
        name: "files",
        type: "array[file]",
        description:
          "响应附带的文件列表（文件类型数组 Array[File]，可供下游 HTTP 节点文件字段引用）。",
        isFixed: true,
      },
    ],
  },
  human: {
    type: "human",
    label: "人工审批",
    summary: "运行到此节点时自动挂起工作流并持久化断点，等待人工审批后恢复执行。",
    usage:
      "审批标题与提示文案支持 '/' 插入变量展示待审内容；下游可结合条件分支判断 approved 是否通过。",
    accentDotClass: "bg-purple-500",
    fixedOutputs: [
      {
        name: "approved",
        type: "boolean",
        description: "人工审批是否通过（true=通过，false=拒绝），常用于下游条件分支路由。",
        isFixed: true,
      },
      {
        name: "comment",
        type: "string",
        description: "审批人填写的审批意见或驳回原因。",
        isFixed: true,
      },
      {
        name: "form_data",
        type: "object",
        description: "审批人在弹窗中填写的自定义表单数据字典。",
        isFixed: true,
      },
    ],
  },
  end: {
    type: "end",
    label: "结束",
    summary: "工作流的终点节点，负责汇总并格式化最终输出结果。",
    usage:
      "在最终输出模板中输入 '/' 选择上游节点或系统变量组装最终返回内容，作为本次运行的 outputs。",
    accentDotClass: "bg-rose-500",
    fixedOutputs: [
      {
        name: "out_text",
        type: "string",
        description: "渲染模板变量后得到的最终输出文本结果。",
        isFixed: true,
      },
    ],
  },
};

/**
 * 获取单个节点的全部输出字段列表（用于画布卡片展示、右侧配置面板展示以及下游变量引用）。
 *
 * 参数:
 *   node: 当前 React Flow 节点对象
 * 返回:
 *   该节点对外暴露的变量字段元数据数组
 */
export function getNodeOutputFields(node: FlowNode): VariableFieldMeta[] {
  const nodeType = (node.type ?? "llm") as WorkflowNodeType;
  if (nodeType === "start") {
    const cfg = node.data.config as unknown as StartNodeConfig;
    const vars = cfg.variables ?? [];
    return vars
      .filter((v) => v.name.trim().length > 0)
      .map((v) => ({
        name: v.name.trim(),
        type: v.type,
        description: `开始节点自定义入参（${v.required ? "必填" : "可选"}），运行启动时透传给下游节点。`,
        isFixed: false,
      }));
  }
  return NODE_TYPE_META[nodeType]?.fixedOutputs ?? [];
}

/**
 * 反向 BFS 计算指定节点的所有上游祖先节点 ID（不含自身，自动防环）。
 * 与后端 validator.py 的 _get_upstream_node_ids 保持完全一致，确保下拉框只展示合法可引用的上游节点。
 *
 * 参数:
 *   targetNodeId: 当前正在编辑的节点 ID
 *   edges: 画布中全部连线
 * 返回:
 *   所有上游祖先节点 ID 的 Set 集合
 */
export function getUpstreamNodeIds(targetNodeId: string, edges: Edge[]): Set<string> {
  // 构建反向邻接表：target -> [source1, source2, ...]
  const reverseAdj = new Map<string, string[]>();
  for (const edge of edges) {
    const list = reverseAdj.get(edge.target);
    if (list) {
      list.push(edge.source);
    } else {
      reverseAdj.set(edge.target, [edge.source]);
    }
  }

  const upstream = new Set<string>();
  const queue: string[] = [...(reverseAdj.get(targetNodeId) ?? [])];

  // BFS 遍历：时间复杂度 O(V + E)
  while (queue.length > 0) {
    const curr = queue.shift()!;
    if (curr === targetNodeId || upstream.has(curr)) {
      continue;
    }
    upstream.add(curr);
    const parents = reverseAdj.get(curr);
    if (parents) {
      queue.push(...parents);
    }
  }

  return upstream;
}

/**
 * 计算当前节点可用的全部变量分组（上游节点输出 + 系统全局变量 sys）。
 *
 * 参数:
 *   currentNodeId: 当前选中节点的 ID
 *   nodes: 画布全部节点
 *   edges: 画布全部连线
 * 返回:
 *   按“开始节点 -> 其他上游节点 -> 系统全局变量(sys)”顺序排列的变量分组列表
 */
export function getAvailableVariableGroups(
  currentNodeId: string,
  nodes: FlowNode[],
  edges: Edge[],
  conversationVariables: ConversationVariable[] = [],
): VariableGroup[] {
  const upstreamIds = getUpstreamNodeIds(currentNodeId, edges);
  const groups: VariableGroup[] = [];

  // 排序：把 start 节点排在最前面，方便用户第一时间找到工作流入参
  const upstreamNodes = nodes
    .filter((n) => upstreamIds.has(n.id))
    .sort((a, b) => {
      if (a.type === "start") return -1;
      if (b.type === "start") return 1;
      return 0;
    });

  for (const node of upstreamNodes) {
    const nodeType = (node.type ?? "llm") as WorkflowNodeType;
    const meta = NODE_TYPE_META[nodeType];
    const fields = getNodeOutputFields(node);
    if (fields.length === 0) continue;

    groups.push({
      id: node.id,
      label: node.data.label || meta.label,
      subLabel: node.id,
      accentDotClass: meta.accentDotClass,
      items: fields.map((f) => ({
        namespace: node.id,
        field: f.name,
        template: `{{${node.id}.${f.name}}}`,
        type: f.type,
        description: f.description,
        isFixed: f.isFixed,
      })),
    });
  }

  // 默认用户输入变量分组（userinput.query / startinput.files）
  groups.push({
    id: USER_INPUT_NAMESPACE,
    label: "默认用户输入",
    subLabel: "userinput / startinput",
    accentDotClass: "bg-blue-500",
    items: BUILTIN_INPUT_VARIABLES,
  });

  // 自定义会话变量分组（会话期间持久化生效，所有节点均可引用）
  const validConvVars = conversationVariables.filter((v) => v.name.trim().length > 0);
  if (validConvVars.length > 0) {
    groups.push({
      id: CONVERSATION_NAMESPACE,
      label: "会话变量",
      subLabel: CONVERSATION_NAMESPACE,
      accentDotClass: "bg-teal-500",
      items: validConvVars.map((v) => ({
        namespace: CONVERSATION_NAMESPACE,
        field: v.name.trim(),
        template: `{{${CONVERSATION_NAMESPACE}.${v.name.trim()}}}`,
        type: v.type,
        description:
          v.description?.trim() ||
          "自定义会话变量：在同一个 conversation_id 对话期间持久化生效，可通过 Web/API 入口传入。",
        isFixed: true,
      })),
    });
  }

  // 系统全局变量分组（所有节点均可引用）
  groups.push({
    id: SYSTEM_NAMESPACE,
    label: "系统全局变量",
    subLabel: SYSTEM_NAMESPACE,
    accentDotClass: "bg-slate-600",
    isSystem: true,
    items: SYSTEM_GLOBAL_VARIABLES.map((v) => ({
      namespace: SYSTEM_NAMESPACE,
      field: v.name,
      template: `{{${SYSTEM_NAMESPACE}.${v.name}}}`,
      type: v.type,
      description: v.description,
      isFixed: v.isFixed,
    })),
  });

  return groups;
}

/**
 * 过滤当前节点可用的「文件类型（file / array[file]）」变量分组。
 * 专供 HTTP 节点的 binary 请求体与 form-data 文件行使用，确保只能引用输出为文件类型的变量。
 *
 * 参数:
 *   currentNodeId: 当前选中节点 ID
 *   nodes: 画布全部节点
 *   edges: 画布全部连线
 *   conversationVariables: 自定义会话变量列表
 * 返回:
 *   仅保留文件类型变量的分组列表（空分组会被自动剔除）
 */
export function getAvailableFileVariableGroups(
  currentNodeId: string,
  nodes: FlowNode[],
  edges: Edge[],
  conversationVariables: ConversationVariable[] = [],
): VariableGroup[] {
  return getAvailableVariableGroups(currentNodeId, nodes, edges, conversationVariables)
    .map((group) => ({
      ...group,
      items: group.items.filter((item) => isFileVariableType(item.type)),
    }))
    .filter((group) => group.items.length > 0);
}
