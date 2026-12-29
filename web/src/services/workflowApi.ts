import { http } from "@/services/request";
import { useAuthStore } from "@/stores/authStore";
import type {
  GraphDSL,
  UploadedWorkflowFile,
  WorkflowDetail,
  WorkflowListResult,
  WorkflowMetricsResult,
  WorkflowResumeRequest,
  WorkflowRunListResult,
  WorkflowRunRequest,
  WorkflowSSEEvent,
  WorkflowTraceResult,
  WorkflowTriggerCreatedResult,
  WorkflowTriggerItem,
  WorkflowValidateResult,
} from "@/types/workflow";

/**
 * 发起工作流 SSE 流式运行请求（支持 POST JSON 体、自定义鉴权头与 AbortController 随时中断）。
 *
 * 参数:
 *   workflowId: 目标工作流 UUID
 *   body: 运行入参（mode / inputs / conversation_id / conversation_variables / draft_graph）
 *   onEvent: 每解析出一帧完整 SSE 事件时的回调函数
 *   signal: 可选 AbortSignal，用户点击“停止运行”时立刻断开连接并触发后端取消任务
 */
async function _postSSE(
  url: string,
  body: unknown,
  onEvent: (evt: WorkflowSSEEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const { token, currentWorkspaceId } = useAuthStore.getState();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "text/event-stream",
  };
  if (token) headers["X-Way2ai-Authorization"] = `Bearer ${token}`;
  if (currentWorkspaceId) headers["X-Way2ai-Workspace-Id"] = currentWorkspaceId;

  const response = await fetch(url, {
    method: "POST",
    headers,
    body: JSON.stringify(body),
    signal,
  });

  if (!response.ok || !response.body) {
    throw new Error(`工作流启动失败（HTTP ${response.status}）`);
  }

  // 后端 BusinessError 返回 HTTP 200 + application/json，必须拦截抛出业务提示
  const contentType = response.headers.get("content-type") ?? "";
  if (contentType.includes("application/json")) {
    const errJson = (await response.json()) as { code?: number; message?: string };
    throw new Error(errJson.message || "工作流请求失败");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });
    const frames = buffer.split("\n\n");
    buffer = frames.pop() ?? "";

    for (const frame of frames) {
      let eventName = "";
      let dataLine = "";
      for (const line of frame.split("\n")) {
        if (line.startsWith("event:")) eventName = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLine = line.slice(5).trim();
      }
      if (eventName && dataLine) {
        onEvent({ event: eventName, data: JSON.parse(dataLine) } as WorkflowSSEEvent);
      }
    }
  }
}

export async function streamRunWorkflow(
  workflowId: string,
  body: WorkflowRunRequest,
  onEvent: (evt: WorkflowSSEEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  return _postSSE(`/api/workflows/${workflowId}/run`, body, onEvent, signal);
}

/** 提交人工审批决策，从断点恢复工作流执行并继续消费 SSE */
export async function streamResumeWorkflow(
  workflowId: string,
  runId: string,
  body: WorkflowResumeRequest,
  onEvent: (evt: WorkflowSSEEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  return _postSSE(`/api/workflows/${workflowId}/runs/${runId}/resume`, body, onEvent, signal);
}

/** 从失败节点断点续跑（复用同一 thread_id，不重复跑上游已成功节点） */
export async function streamRetryWorkflow(
  workflowId: string,
  runId: string,
  draftGraph: Record<string, unknown> | null,
  onEvent: (evt: WorkflowSSEEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  return _postSSE(
    `/api/workflows/${workflowId}/runs/${runId}/retry`,
    { draft_graph: draftGraph },
    onEvent,
    signal,
  );
}

export const workflowApi = {
  listWorkflows: () => http.get<WorkflowListResult>("/workflows"),
  createWorkflow: (data: { name: string; description?: string }) =>
    http.post<WorkflowDetail>("/workflows", data),
  getWorkflow: (id: string) => http.get<WorkflowDetail>(`/workflows/${id}`),
  /**
   * 更新工作流元信息或画布草稿。
   *
   * 参数:
   *   id: 目标工作流 UUID
   *   data: 待更新字段；传入 expected_version 时启用后端乐观锁 CAS 校验，省略则强制覆盖
   *
   * 返回:
   *   更新后的完整工作流详情（包含递增后的最新 draft_version）
   */
  updateWorkflow: (
    id: string,
    data: {
      name?: string;
      description?: string | null;
      draft_graph?: GraphDSL;
      expected_version?: number;
    },
  ) => http.put<WorkflowDetail>(`/workflows/${id}`, data),
  deleteWorkflow: (id: string) => http.delete<void>(`/workflows/${id}`),
  validateWorkflow: (id: string, draftGraph?: GraphDSL) =>
    http.post<WorkflowValidateResult>(
      `/workflows/${id}/validate`,
      draftGraph ? { draft_graph: draftGraph } : undefined,
    ),
  // 游标分页查询运行历史（URLSearchParams 自动对 cursor 中的时间/特殊字符做 URL 编码）
  listRuns: (
    workflowId: string,
    params?: {
      cursor?: string | null;
      limit?: number;
      range?: "today" | "7d" | "30d";
      status?: string;
    },
  ) => {
    const qs = new URLSearchParams();
    if (params?.cursor) qs.set("cursor", params.cursor);
    if (params?.limit) qs.set("limit", String(params.limit));
    if (params?.range) qs.set("range", params.range);
    if (params?.status) qs.set("status", params.status);
    const query = qs.toString();
    return http.get<WorkflowRunListResult>(
      `/workflows/${workflowId}/runs${query ? `?${query}` : ""}`,
    );
  },
  // 提交单次运行的用户满意 / 不满意反馈
  submitFeedback: (workflowId: string, runId: string, feedback: "like" | "dislike", comment?: string) =>
    http.post<null>(`/workflows/${workflowId}/runs/${runId}/feedback`, { feedback, comment }),
  // 查询 5 大监控指标大盘
  getMetrics: (workflowId: string, range: "today" | "7d" | "30d" = "7d") =>
    http.get<WorkflowMetricsResult>(`/workflows/${workflowId}/metrics?range=${range}`),
  // 按需拉取单次运行的节点明细轨迹 JSON
  getRunTrace: (workflowId: string, runId: string) =>
    http.get<WorkflowTraceResult>(`/workflows/${workflowId}/runs/${runId}/trace`),
  // 取消运行中/挂起中的工作流实例
  cancelRun: (workflowId: string, runId: string) =>
    http.post<null>(`/workflows/${workflowId}/runs/${runId}/cancel`),
  // 发布不可变版本快照（v1, v2, ...）
  publishWorkflow: (workflowId: string, changelog?: string) =>
    http.post<{ id: string; version: number; created_at: string }>(
      `/workflows/${workflowId}/publish`,
      changelog ? { changelog } : undefined,
    ),
  // 外部触发器管理
  listTriggers: (workflowId: string) =>
    http.get<WorkflowTriggerItem[]>(`/workflows/${workflowId}/triggers`),
  createTrigger: (
    workflowId: string,
    data: { trigger_type?: "webhook" | "cron" | "email" | "api_key"; enabled?: boolean; config?: Record<string, unknown> },
  ) => http.post<WorkflowTriggerCreatedResult>(`/workflows/${workflowId}/triggers`, data),
  updateTrigger: (workflowId: string, triggerId: string, enabled: boolean) =>
    http.patch<WorkflowTriggerItem>(`/workflows/${workflowId}/triggers/${triggerId}`, { enabled }),
  deleteTrigger: (workflowId: string, triggerId: string) =>
    http.delete<null>(`/workflows/${workflowId}/triggers/${triggerId}`),
  // 上传工作流附件到 MinIO 对象存储（原始二进制体 + X-File-Name，返回可放入 inputs.files 的文件元数据）
  uploadFile: async (workflowId: string, file: File): Promise<UploadedWorkflowFile> => {
    const { token, currentWorkspaceId } = useAuthStore.getState();
    const headers: Record<string, string> = {
      "Content-Type": file.type || "application/octet-stream",
      "X-File-Name": encodeURIComponent(file.name),
    };
    if (token) headers["X-Way2ai-Authorization"] = `Bearer ${token}`;
    if (currentWorkspaceId) headers["X-Way2ai-Workspace-Id"] = currentWorkspaceId;

    const res = await fetch(`/api/workflows/${workflowId}/files/upload`, {
      method: "POST",
      headers,
      body: file,
    });
    const json = (await res.json()) as {
      code?: number;
      message?: string;
      data?: UploadedWorkflowFile;
    };
    if (!res.ok || (json.code !== undefined && json.code !== 200) || !json.data) {
      throw new Error(json.message || `上传失败（HTTP ${res.status}）`);
    }
    return json.data;
  },
};
