// 字面量联合类型
//（等价于 Python 的 Literal["start", "llm", ...]）
export type WorkflowNodeType = "start" | "end" | "llm" | "condition" | "http" | "human";

export interface NodePosition {
  x: number;
  y: number;
}

// Record<string, unknown> 是 TS 内置工具类型，
// 等价于 Python 的 dict[str, Any]
export interface NodeData {
  config: Record<string, any>;
}

export interface GraphNode {
  id: string;
  label: string;
  type: WorkflowNodeType;
  position: NodePosition;
  data: NodeData;
}

export interface GraphEdge {
  id: string;
  // ?: 表示可选属性（前端不传或后端返回 null 时都兼容）
  label?: string | null;
  source: string;
  target: string;
  sourceHandle?: string | null;
}

/** 自定义会话变量（在同一个 conversation_id 对话期间持久化生效，节点内通过 {{conversation.xxx}} 引用） */
export interface ConversationVariable {
  name: string;
  type: "string" | "number" | "boolean" | "object" | "array";
  default_value: unknown;
  description?: string;
}

export interface GraphDSL {
  version: string;
  nodes: GraphNode[];
  edges: GraphEdge[];
  conversation_variables?: ConversationVariable[];
}

// 工作流 CRUD & 校验响应模型（对应 schemas.py）
export interface WorkflowListItem {
  id: string;
  name: string;
  description: string | null;
  status: "draft" | "published" | "archived";
  /** 画布草稿乐观锁版本号（从 1 开始递增，保存时作为 expected_version 回传后端做 CAS 校验） */
  draft_version: number;
  published_version_id: string | null;
  created_at: string;
  updated_at: string;
}

// interface extends 继承
// （和 Python 的 class WorkflowDetail(WorkflowListItem) 一样！）
export interface WorkflowDetail extends WorkflowListItem {
  draft_graph: GraphDSL;
}

export interface WorkflowListResult {
  items: WorkflowListItem[];
  used: number;
  limit: number;
}

export interface ValidationErrorItem {
  node_id: string | null;
  field: string | null;
  edge_id: string | null;
  message: string;
}

export interface WorkflowValidateResult {
  valid: boolean;
  errors: ValidationErrorItem[];
}

// ---- 判别联合类型（Discriminated Union）：TS 最强特性之一！----
// 每个分支都有相同的字面量标签字段 event，后续写 switch (evt.event) 时，
// TS 会自动收窄 data 的精确类型并给出完美自动补全！
export type WorkflowSSEEvent =
  | {
      event: "run_started";
      data: { run_id: string; conversation_id?: string; started_at: string };
    }
  | {
      event: "node_started";
      data: { run_id: string; node_id: string; node_type: WorkflowNodeType; step_index: number };
    }
  | {
      event: "llm_chunk";
      data: { run_id: string; node_id: string; chunk_type: "reasoning" | "text"; delta: string };
    }
  | {
      event: "node_finished";
      data: {
        run_id: string;
        node_id: string;
        step_index: number;
        outputs: Record<string, unknown>;
        duration_ms: number;
        usage?: { prompt_tokens: number; completion_tokens: number; total_tokens: number } | null;
      };
    }
  | {
      event: "node_failed";
      data: { run_id: string; node_id: string; error: string; is_timeout: boolean };
    }
  | {
      event: "run_finished";
      data: {
        run_id: string;
        outputs: Record<string, unknown>;
        total_steps: number;
        total_tokens_in: number;
        total_tokens_out: number;
        total_cost_usd: string;
        duration_ms: number;
      };
    }
  | { event: "run_failed"; data: { run_id: string; error: string; failed_node_id: string | null } }
  | {
      event: "human_interrupt";
      data: {
        run_id: string;
        node_id: string;
        title: string;
        prompt: string;
        form_fields?: { name: string; label: string; type: string; required: boolean }[];
      };
    }
  | { event: "ping"; data: { ts: number } };

export interface StartVariable {
  name: string;
  type: "string" | "number" | "boolean" | "object" | "array";
  required: boolean;
  default: unknown;
}

export interface StartNodeConfig {
  variables: StartVariable[];
  /** 是否开启 Web 入口文件上传功能（开启后才在 Web 聊天栏显示回形针图标） */
  file_upload_enabled?: boolean;
  /** 单次对话最大附件数 */
  max_files?: number;
  /** 单个附件最大体积（MB） */
  max_file_size_mb?: number;
}

/** 工作流上传附件返回对象（存入 MinIO，带有效期，透传到 startinput.files） */
export interface UploadedWorkflowFile {
  file_id: string;
  filename: string;
  content_type: string;
  size: number;
  object_key: string;
  storage: "minio" | "local";
  expires_at: string;
}

export type ModelParams = {
  temperature: number;
  seed: number | null;
  max_tokens: number | null;
  stop: string[] | null;
  n: number;
  presence_penalty: number;
  frequency_penalty: number;
  reasoning_effort: "low" | "medium" | "high" | null;
};

export interface LlmNodeConfig {
  model_name: string;
  model_provider: string;
  model_params: ModelParams;
  system_prompt: string;
  user_prompt: string;
  timeout_sec: number;
  retry_count: number;
  separate_reasoning: boolean;
}

export type ConditionRule = {
  variable: string;
  operator: "eq" | "ne" | "gt" | "gte" | "lt" | "lte" | "contains" | "is_empty" | "not_empty";
  value: unknown;
};

export type ConditionBranch = {
  handle_id: string;
  logical_operator: "and" | "or";
  conditions: ConditionRule[];
};

export interface ConditionNodeConfig {
  branches: ConditionBranch[];
  readonly default_handle: "else";
}

/** HTTP 请求通用键值对条目（用于 HEADERS、PARAMS、x-www-form-urlencoded） */
export interface HttpKeyValueItem {
  key: string;
  value: string;
}

/** HTTP multipart/form-data 单行字段（type 为 file 时仅允许引用文件类型变量） */
export interface HttpFormDataItem {
  key: string;
  type: "text" | "file";
  value: string;
}

export type HttpMethod = "GET" | "POST" | "PUT" | "DELETE" | "PATCH" | "HEAD";

export type HttpBodyType =
  | "none"
  | "form-data"
  | "x-www-form-urlencoded"
  | "json"
  | "raw"
  | "binary";

export interface HttpNodeConfig {
  method: HttpMethod;
  url: string;
  /** 兼容新格式数组与历史 Record<string, string> 格式 */
  headers: HttpKeyValueItem[] | Record<string, string>;
  /** 兼容新格式数组与历史 Record<string, string> 格式 */
  query_params: HttpKeyValueItem[] | Record<string, string>;
  body_type: HttpBodyType;
  body: unknown;
  /** 是否校验证书（默认 true） */
  verify_ssl?: boolean;
  timeout_sec: number;
}

export interface EndNodeConfig {
  out_text: string;
}

export interface HumanNodeConfig {
  title: string;
  prompt: string;
  form_fields: {
    name: string;
    label: string;
    type: "string" | "number" | "boolean";
    required: boolean;
  }[];
}

export interface WorkflowResumeRequest {
  approved: boolean;
  comment?: string;
  form_data?: Record<string, unknown>;
  draft_graph?: Record<string, unknown> | null;
}

export interface WorkflowRunRequest {
  mode: "debug" | "published";
  inputs: Record<string, unknown>;
  conversation_id?: string | null;
  conversation_variables?: Record<string, unknown>;
  draft_graph?: Record<string, unknown> | null;
}

export interface WorkflowRunListItem {
  id: string;
  workflow_id: string;
  trigger_type: string;
  conversation_id: string | null;
  status: string;
  total_steps: number;
  total_cost_usd: number;
  total_tokens_in: number;
  total_tokens_out: number;
  duration_ms: number;
  error_message: string | null;
  feedback?: "like" | "dislike" | null;
  feedback_comment?: string | null;
  started_at: string | null;
  finished_at: string | null;
  created_at: string | null;
}

export interface WorkflowRunListResult {
  items: WorkflowRunListItem[];
  next_cursor: string | null;
  has_more: boolean;
}

// 单条节点运行轨迹事件（对应后端 runner.py 脱敏落盘的 JSON 元素）
export interface TraceEventItem {
  event: string;
  ts: number;
  data: Record<string, unknown>;
}

// GET /api/workflows/{id}/runs/{run_id}/trace 返回结构
export interface WorkflowTraceResult {
  run_id: string;
  events: TraceEventItem[];
}

// 5 大监控指标大盘（GET /api/workflows/{id}/metrics）
export interface WorkflowMetricsResult {
  total_runs: number;
  total_sessions: number;
  active_users: number;
  avg_turns_per_session: number;
  avg_duration_ms: number;
  like_count: number;
  dislike_count: number;
  like_rate: number;
  dislike_rate: number;
  total_tokens_in: number;
  total_tokens_out: number;
  total_cost_usd: string;
}

export interface WorkflowTriggerItem {
  id: string;
  workflow_id: string;
  trigger_type: "webhook" | "cron" | "email" | "api_key";
  enabled: boolean;
  config: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface WorkflowTriggerCreatedResult extends WorkflowTriggerItem {
  webhook_secret: string | null;
  webhook_url: string | null;
}
