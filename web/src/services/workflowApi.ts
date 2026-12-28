import { http } from "@/services/request";
import { useAuthStore } from "@/stores/authStore";
import type {
  GraphDSL,
  WorkflowDetail,
  WorkflowListResult,
  WorkflowRunListResult,
  WorkflowRunRequest,
  WorkflowSSEEvent,
  WorkflowTraceResult,
  WorkflowValidateResult,
} from "@/types/workflow";

/**
 * 发起工作流 SSE 流式运行请求（支持 POST JSON 体、自定义鉴权头与 AbortController 随时中断）。
 *
 * 参数:
 *   workflowId: 目标工作流 UUID
 *   body: 运行入参（mode / inputs / session_id / draft_graph）
 *   onEvent: 每解析出一帧完整 SSE 事件时的回调函数
 *   signal: 可选 AbortSignal，用户点击“停止运行”时立刻断开连接并触发后端取消任务
 */
export async function streamRunWorkflow(
  workflowId: string,
  body: WorkflowRunRequest,
  onEvent: (evt: WorkflowSSEEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const { token, currentWorkspaceId } = useAuthStore.getState();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "text/event-stream",
  };
  // 1. 复用 authStore 里的鉴权头（与 request.ts 保持完全一致）
  if (token) headers["X-Way2ai-Authorization"] = `Bearer ${token}`;
  if (currentWorkspaceId) headers["X-Way2ai-Workspace-Id"] = currentWorkspaceId;

  const response = await fetch(`/api/workflows/${workflowId}/run`, {
    method: "POST",
    headers,
    body: JSON.stringify(body),
    signal,
  });

  if (!response.ok || !response.body) {
    throw new Error(`工作流启动失败（HTTP ${response.status}）`);
  }

  // 关键！后端 BusinessError 返回的是 HTTP 200 + application/json（而非 text/event-stream）
  // 如果不检查 Content-Type，JSON 报错体会被当成空 SSE 流静默吞掉！
  const contentType = response.headers.get("content-type") ?? "";
  if (contentType.includes("application/json")) {
    const errJson = (await response.json()) as { code?: number; message?: string };
    throw new Error(errJson.message || "工作流启动失败");
  }

  // 2. 获取底层字节流读取器 + UTF-8 解码器
  //（stream: true 防止中文多字节字符被截断乱码！）
  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");

  // 网络分包不一定正好按事件边界到达，所以用 buffer 暂存未收完的半帧文本
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });
    // SSE 协议规定：每帧事件以双换行 "\n\n" 结束
    const frames = buffer.split("\n\n");
    // pop() 取出最后一段（可能是不完整的半帧），留到下次循环拼接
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

export const workflowApi = {
  listWorkflows: () => http.get<WorkflowListResult>("/workflows"),
  createWorkflow: (data: { name: string; description?: string }) =>
    http.post<WorkflowDetail>("/workflows", data),
  getWorkflow: (id: string) => http.get<WorkflowDetail>(`/workflows/${id}`),
  updateWorkflow: (
    id: string,
    data: { name?: string; description?: string | null; draft_graph?: GraphDSL },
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
    params?: { cursor?: string | null; limit?: number; status?: string },
  ) => {
    const qs = new URLSearchParams();
    if (params?.cursor) qs.set("cursor", params.cursor);
    if (params?.limit) qs.set("limit", String(params.limit));
    if (params?.status) qs.set("status", params.status);
    const query = qs.toString();
    return http.get<WorkflowRunListResult>(
      `/workflows/${workflowId}/runs${query ? `?${query}` : ""}`,
    );
  },
  // 按需拉取单次运行的节点明细轨迹 JSON
  getRunTrace: (workflowId: string, runId: string) =>
    http.get<WorkflowTraceResult>(`/workflows/${workflowId}/runs/${runId}/trace`),
};
