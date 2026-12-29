/**
 * 右侧「调试运行」多轮对话抽屉：
 * 1. 不需要手动填写 conversation_id：首轮发送后由后端自动生成并在 run_started SSE 中回传，
 *    后续轮次自动沿用该 conversation_id，实现多轮对话与会话变量持久化；
 * 2. 点击顶部「新对话」可清空当前多轮记录并重置 conversation_id 开启新对话；
 * 3. 每轮执行同步驱动 useWorkflowRunStore，实时点亮画布节点与连线动画，并保留人工审批恢复与失败断点重试。
 */
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  streamResumeWorkflow,
  streamRetryWorkflow,
  streamRunWorkflow,
  workflowApi,
} from "@/services/workflowApi";
import { useWorkflowEditorStore } from "@/stores/workflowEditorStore";
import { useWorkflowRunStore } from "@/stores/workflowRunStore";
import type { StartNodeConfig, WorkflowSSEEvent } from "@/types/workflow";
import {
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Flag,
  Loader2,
  RotateCcw,
  Send,
  SlidersHorizontal,
  Square,
  SquarePen,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";

interface DebugRunPanelProps {
  onClose: () => void;
}

interface LlmNodeSegment {
  nodeId: string;
  label: string;
  reasoning: string;
  text: string;
  streaming: boolean;
  durationMs?: number;
}

interface DebugMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  /** 按执行顺序分别保存每个 LLM 节点的流式思考过程与正文，避免多 LLM 节点输出粘连 */
  llmSegments?: LlmNodeSegment[];
  /** 结束节点最终输出（run_finished 始终保存并独立展示） */
  endOutputText?: string;
  status?: "streaming" | "done" | "error";
  error?: string;
  nodeBadges?: {
    nodeId: string;
    status: "running" | "succeeded" | "failed";
    durationMs?: number;
  }[];
  outputs?: Record<string, unknown>;
  durationMs?: number;
  totalSteps?: number;
  totalTokens?: number;
}

export function DebugRunPanel({ onClose }: DebugRunPanelProps) {
  const { workflowId, nodes, conversationVariables, toDSL, setValidationErrors } =
    useWorkflowEditorStore();
  const { runId, status, pendingInterrupt, startRun, resumeRun, reset, handleSSEEvent } =
    useWorkflowRunStore();

  // 自定义开始入参（过滤内置 query / files，因底部输入框直接对应 userinput.query）
  const startNode = nodes.find((n) => n.type === "start");
  const customStartVars = useMemo(
    () =>
      ((startNode?.data.config as unknown as StartNodeConfig)?.variables ?? []).filter(
        (v) => v.name.trim() && v.name.trim() !== "query" && v.name.trim() !== "files",
      ),
    [startNode],
  );
  const hasParams = customStartVars.length > 0 || conversationVariables.length > 0;

  // 系统自动生成的对话 ID（用户无需填写，首轮 run_started 自动回填，多轮对话自动沿用）
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<DebugMessage[]>([]);
  const [queryText, setQueryText] = useState("");
  const [rawInputs, setRawInputs] = useState<Record<string, string>>({});
  const [rawConvVars, setRawConvVars] = useState<Record<string, string>>({});
  const [showParams, setShowParams] = useState(hasParams);
  const [approvalComment, setApprovalComment] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);
  const [expandedReasoning, setExpandedReasoning] = useState<Record<string, boolean>>({});
  const [activeAssistantId, setActiveAssistantId] = useState<string | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const messagesEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, pendingInterrupt]);

  /** 增量更新指定助手消息（用于实时 SSE 渲染） */
  const patchAssistant = (msgId: string, updater: (m: DebugMessage) => DebugMessage) => {
    setMessages((prev) => prev.map((m) => (m.id === msgId ? updater(m) : m)));
  };

  /** 根据节点 ID 查找画布上配置的友好名称 */
  const getNodeLabel = (nodeId: string) => nodes.find((n) => n.id === nodeId)?.data.label || nodeId;

  /** 统一 SSE 消费处理器：同时驱动画布高亮（RunStore）与按节点分离的多轮消息流渲染 */
  const createSSEHandler = (assistantMsgId: string) => (evt: WorkflowSSEEvent) => {
    handleSSEEvent(evt);

    if (evt.event === "run_started" && evt.data.conversation_id) {
      setConversationId((prev) => prev ?? evt.data.conversation_id ?? null);
    } else if (evt.event === "node_started") {
      patchAssistant(assistantMsgId, (m) => {
        const list = (m.nodeBadges ?? []).filter((n) => n.nodeId !== evt.data.node_id);
        return { ...m, nodeBadges: [...list, { nodeId: evt.data.node_id, status: "running" }] };
      });
    } else if (evt.event === "node_finished") {
      patchAssistant(assistantMsgId, (m) => {
        const list = (m.nodeBadges ?? []).filter((n) => n.nodeId !== evt.data.node_id);
        const nextSegments = (m.llmSegments ?? []).map((seg) =>
          seg.nodeId === evt.data.node_id
            ? { ...seg, streaming: false, durationMs: evt.data.duration_ms }
            : seg,
        );
        return {
          ...m,
          nodeBadges: [
            ...list,
            { nodeId: evt.data.node_id, status: "succeeded", durationMs: evt.data.duration_ms },
          ],
          llmSegments: nextSegments,
        };
      });
    } else if (evt.event === "node_failed") {
      patchAssistant(assistantMsgId, (m) => {
        const list = (m.nodeBadges ?? []).filter((n) => n.nodeId !== evt.data.node_id);
        const nextSegments = (m.llmSegments ?? []).map((seg) =>
          seg.nodeId === evt.data.node_id ? { ...seg, streaming: false } : seg,
        );
        return {
          ...m,
          nodeBadges: [...list, { nodeId: evt.data.node_id, status: "failed" }],
          llmSegments: nextSegments,
        };
      });
    } else if (evt.event === "llm_chunk") {
      const targetNodeId = evt.data.node_id;
      const nodeLabel = getNodeLabel(targetNodeId);
      patchAssistant(assistantMsgId, (m) => {
        const segments = m.llmSegments ?? [];
        const exists = segments.some((s) => s.nodeId === targetNodeId);
        const nextSegments = exists
          ? segments.map((s) =>
              s.nodeId === targetNodeId
                ? evt.data.chunk_type === "reasoning"
                  ? { ...s, reasoning: s.reasoning + evt.data.delta, streaming: true }
                  : { ...s, text: s.text + evt.data.delta, streaming: true }
                : s,
            )
          : [
              ...segments,
              {
                nodeId: targetNodeId,
                label: nodeLabel,
                reasoning: evt.data.chunk_type === "reasoning" ? evt.data.delta : "",
                text: evt.data.chunk_type === "text" ? evt.data.delta : "",
                streaming: true,
              },
            ];
        return { ...m, llmSegments: nextSegments };
      });
    } else if (evt.event === "run_finished") {
      patchAssistant(assistantMsgId, (m) => {
        const outputs = evt.data.outputs ?? {};
        const rawOutText = outputs.out_text;
        const endOutputText =
          typeof rawOutText === "string"
            ? rawOutText
            : Object.keys(outputs).length > 0
              ? JSON.stringify(outputs, null, 2)
              : "";
        return {
          ...m,
          llmSegments: (m.llmSegments ?? []).map((s) => ({ ...s, streaming: false })),
          endOutputText,
          outputs,
          status: "done",
          durationMs: evt.data.duration_ms,
          totalSteps: evt.data.total_steps,
          totalTokens: evt.data.total_tokens_in + evt.data.total_tokens_out,
        };
      });
    } else if (evt.event === "run_failed") {
      patchAssistant(assistantMsgId, (m) => ({
        ...m,
        llmSegments: (m.llmSegments ?? []).map((s) => ({ ...s, streaming: false })),
        status: "error",
        error: evt.data.error,
      }));
    }
  };

  /** 开启新一轮全新对话（重置 conversation_id 与消息历史） */
  const handleNewConversation = () => {
    abortRef.current?.abort();
    reset();
    setConversationId(null);
    setMessages([]);
    setLocalError(null);
    setQueryText("");
    setActiveAssistantId(null);
  };

  /** 发送一轮调试消息（支持多轮对话，首轮不传 conversation_id 由系统自动生成） */
  const handleSend = async () => {
    if (!workflowId || status === "running") return;
    setLocalError(null);

    const trimmedQuery = queryText.trim();

    // 1. 先做静态校验，不通过时标红画布节点并拦截
    const dsl = toDSL();
    try {
      const check = await workflowApi.validateWorkflow(workflowId, dsl);
      setValidationErrors(check.errors);
      if (!check.valid) {
        setLocalError(check.errors[0]?.message || "工作流校验未通过，请先修复画布标红节点");
        return;
      }
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : "校验请求失败");
      return;
    }

    // 2. 组装 Start inputs（默认 query + 自定义入参）
    const inputs: Record<string, unknown> = { query: trimmedQuery, files: [] };
    for (const v of customStartVars) {
      const raw = rawInputs[v.name] ?? "";
      if (v.type === "number") inputs[v.name] = raw === "" ? null : Number(raw);
      else if (v.type === "boolean") inputs[v.name] = raw === "true";
      else inputs[v.name] = raw;
    }

    // 3. 组装会话变量（留空则自动沿用当前 conversation_id 已持久化值或默认值）
    const convPayload: Record<string, unknown> = {};
    for (const cv of conversationVariables) {
      const raw = rawConvVars[cv.name];
      if (raw === undefined || raw === "") continue;
      if (cv.type === "number") convPayload[cv.name] = Number(raw);
      else if (cv.type === "boolean") convPayload[cv.name] = raw === "true";
      else if (cv.type === "object" || cv.type === "array") {
        try {
          convPayload[cv.name] = JSON.parse(raw);
        } catch {
          convPayload[cv.name] = raw;
        }
      } else {
        convPayload[cv.name] = raw;
      }
    }

    // 4. 插入本轮用户消息与流式助手占位消息
    const userMsgId = `du_${Date.now()}`;
    const assistantMsgId = `da_${Date.now() + 1}`;
    setActiveAssistantId(assistantMsgId);
    setQueryText("");
    setMessages((prev) => [
      ...prev,
      { id: userMsgId, role: "user", content: trimmedQuery || "（触发执行）" },
      {
        id: assistantMsgId,
        role: "assistant",
        content: "",
        llmSegments: [],
        status: "streaming",
        nodeBadges: [],
      },
    ]);

    const controller = new AbortController();
    abortRef.current = controller;
    startRun();

    try {
      await streamRunWorkflow(
        workflowId,
        {
          mode: "debug",
          inputs,
          // 首轮为 undefined，由后端系统自动生成；后续轮次自动复用 conversationId
          conversation_id: conversationId ?? undefined,
          conversation_variables: Object.keys(convPayload).length > 0 ? convPayload : undefined,
          draft_graph: dsl as unknown as Record<string, unknown>,
        },
        createSSEHandler(assistantMsgId),
        controller.signal,
      );
      patchAssistant(assistantMsgId, (m) =>
        m.status === "streaming" ? { ...m, status: "done" } : m,
      );
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        patchAssistant(assistantMsgId, (m) => ({
          ...m,
          status: "done",
          content: m.content || "（已停止生成）",
        }));
        return;
      }
      const msg = err instanceof Error ? err.message : "运行异常";
      setLocalError(msg);
      patchAssistant(assistantMsgId, (m) => ({ ...m, status: "error", error: msg }));
      handleSSEEvent({
        event: "run_failed",
        data: { run_id: "", error: msg, failed_node_id: null },
      });
    } finally {
      abortRef.current = null;
    }
  };

  /** 点击停止运行 */
  const handleStop = () => {
    abortRef.current?.abort();
    if (workflowId && runId) {
      void workflowApi.cancelRun(workflowId, runId).catch(() => {});
    }
    reset();
  };

  /** 从失败节点断点续跑 */
  const handleRetry = async () => {
    if (!workflowId || !runId) return;
    const targetMsgId = activeAssistantId ?? messages[messages.length - 1]?.id;
    setLocalError(null);
    const controller = new AbortController();
    abortRef.current = controller;
    resumeRun();
    if (targetMsgId) {
      patchAssistant(targetMsgId, (m) => ({ ...m, status: "streaming", error: undefined }));
    }

    try {
      await streamRetryWorkflow(
        workflowId,
        runId,
        toDSL() as unknown as Record<string, unknown>,
        targetMsgId ? createSSEHandler(targetMsgId) : handleSSEEvent,
        controller.signal,
      );
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") return;
      const msg = err instanceof Error ? err.message : "断点重试失败";
      setLocalError(msg);
      if (targetMsgId) {
        patchAssistant(targetMsgId, (m) => ({ ...m, status: "error", error: msg }));
      }
      handleSSEEvent({
        event: "run_failed",
        data: { run_id: runId, error: msg, failed_node_id: null },
      });
    } finally {
      abortRef.current = null;
    }
  };

  /** 提交人工审批决策，从断点恢复执行 */
  const handleResume = async (approved: boolean) => {
    if (!workflowId || !runId) return;
    const targetMsgId = activeAssistantId ?? messages[messages.length - 1]?.id;
    setLocalError(null);
    const controller = new AbortController();
    abortRef.current = controller;
    resumeRun();
    if (targetMsgId) {
      patchAssistant(targetMsgId, (m) => ({ ...m, status: "streaming" }));
    }

    try {
      await streamResumeWorkflow(
        workflowId,
        runId,
        {
          approved,
          comment: approvalComment.trim(),
          form_data: {},
          draft_graph: toDSL() as unknown as Record<string, unknown>,
        },
        targetMsgId ? createSSEHandler(targetMsgId) : handleSSEEvent,
        controller.signal,
      );
      setApprovalComment("");
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") return;
      const msg = err instanceof Error ? err.message : "恢复执行失败";
      setLocalError(msg);
      if (targetMsgId) {
        patchAssistant(targetMsgId, (m) => ({ ...m, status: "error", error: msg }));
      }
      handleSSEEvent({
        event: "run_failed",
        data: { run_id: runId, error: msg, failed_node_id: null },
      });
    } finally {
      abortRef.current = null;
    }
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void handleSend();
    }
  };

  return (
    <aside className="flex w-96 shrink-0 flex-col border-l bg-background">
      {/* 顶部栏：标题 + 状态 + 新对话按钮 + 关闭 */}
      <div className="flex items-center justify-between border-b px-4 py-2.5">
        <div className="flex min-w-0 items-center gap-2">
          <span className="text-sm font-semibold">调试对话</span>
          <Badge variant={status === "failed" ? "destructive" : "secondary"}>{status}</Badge>
        </div>
        <div className="flex items-center gap-1">
          {hasParams && (
            <Button
              type="button"
              variant={showParams ? "secondary" : "ghost"}
              size="icon"
              className="h-7 w-7"
              title="展开/收起自定义入参与会话变量"
              onClick={() => setShowParams((v) => !v)}
            >
              <SlidersHorizontal className="h-3.5 w-3.5" />
            </Button>
          )}
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-7 px-2 text-xs"
            title="清空记录并开启新对话（重新生成 conversation_id）"
            onClick={handleNewConversation}
          >
            <SquarePen className="mr-1 h-3.5 w-3.5" />
            新对话
          </Button>
          <Button variant="ghost" size="icon" className="h-7 w-7" onClick={onClose}>
            <X className="h-4 w-4" />
          </Button>
        </div>
      </div>

      {/* 系统自动生成的 conversation_id 只读展示条（不需用户填写） */}
      {conversationId && (
        <div
          title={`系统自动生成的对话 ID：${conversationId}`}
          className="flex items-center justify-between border-b bg-muted/25 px-4 py-1 text-[11px] text-muted-foreground"
        >
          <span>多轮对话中</span>
          <span className="font-mono">conversation_id: {conversationId.slice(0, 12)}...</span>
        </div>
      )}

      {/* 可折叠的自定义入参与会话变量区（仅在有自定义变量或会话变量时展示） */}
      {hasParams && showParams && (
        <div className="max-h-52 space-y-2.5 overflow-y-auto border-b bg-muted/20 p-3 text-xs">
          {customStartVars.length > 0 && (
            <div className="space-y-1.5">
              <div className="font-medium text-muted-foreground">自定义开始入参</div>
              {customStartVars.map((v) => (
                <div key={v.name} className="space-y-1">
                  <Label className="text-[11px]">
                    {v.name} ({v.type}){v.required ? " *" : ""}
                  </Label>
                  <Input
                    placeholder={`输入 ${v.name}`}
                    value={rawInputs[v.name] ?? ""}
                    onChange={(e) =>
                      setRawInputs((prev) => ({ ...prev, [v.name]: e.target.value }))
                    }
                    className="h-7 bg-background text-xs"
                  />
                </div>
              ))}
            </div>
          )}

          {conversationVariables.length > 0 && (
            <div className="space-y-1.5">
              <div className="font-medium text-muted-foreground">
                会话变量（留空沿用当前对话值或默认值）
              </div>
              {conversationVariables.map((cv) => (
                <div key={cv.name} className="space-y-1">
                  <Label className="font-mono text-[11px]">
                    {cv.name} ({cv.type})
                  </Label>
                  <Input
                    placeholder={
                      cv.default_value !== null && cv.default_value !== undefined
                        ? `默认：${String(cv.default_value)}`
                        : `输入 ${cv.name}`
                    }
                    value={rawConvVars[cv.name] ?? ""}
                    onChange={(e) =>
                      setRawConvVars((prev) => ({ ...prev, [cv.name]: e.target.value }))
                    }
                    className="h-7 bg-background text-xs"
                  />
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* 多轮对话消息流 */}
      <div className="flex-1 space-y-3 overflow-y-auto p-4 text-sm">
        {messages.length === 0 ? (
          <div className="py-14 text-center text-xs text-muted-foreground">
            在下方输入消息开始多轮调试，对话 ID（conversation_id）将由系统自动生成并在多轮间沿用
          </div>
        ) : (
          messages.map((msg) =>
            msg.role === "user" ? (
              <div key={msg.id} className="flex justify-end">
                <div className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-tr-sm bg-blue-600 px-3.5 py-2 text-xs text-white">
                  {msg.content}
                </div>
              </div>
            ) : (
              <div key={msg.id} className="flex items-start gap-2">
                <div className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-amber-100 text-amber-700">
                  <Bot className="h-3.5 w-3.5" />
                </div>
                <div className="min-w-0 flex-1 space-y-2 rounded-2xl rounded-tl-sm border bg-muted/25 px-3 py-2.5 text-xs">
                  {/* 节点执行进度徽章 */}
                  {msg.nodeBadges && msg.nodeBadges.length > 0 && (
                    <div className="flex flex-wrap gap-1 text-[10px] text-muted-foreground">
                      {msg.nodeBadges.map((n) => (
                        <span
                          key={n.nodeId}
                          className="inline-flex items-center gap-1 rounded border bg-background px-1.5 py-0.5 font-mono"
                        >
                          {n.status === "running" && (
                            <Loader2 className="h-2.5 w-2.5 animate-spin text-blue-500" />
                          )}
                          {n.status === "succeeded" && (
                            <CheckCircle2 className="h-2.5 w-2.5 text-emerald-500" />
                          )}
                          <span>{n.nodeId}</span>
                          {n.durationMs !== undefined && <span>{n.durationMs}ms</span>}
                        </span>
                      ))}
                    </div>
                  )}

                  {/* 按 LLM 节点分别渲染各自的思考过程与正文输出（避免多 LLM 节点输出粘连） */}
                  {(msg.llmSegments ?? []).map((seg) => {
                    const reasonKey = `${msg.id}:${seg.nodeId}`;
                    return (
                      <div
                        key={seg.nodeId}
                        className="space-y-1.5 rounded-lg border bg-background p-2.5"
                      >
                        <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                          <span className="flex items-center gap-1.5 font-medium text-indigo-600">
                            <Bot className="h-3 w-3" />
                            <span>{seg.label}</span>
                            <span className="font-mono text-[10px] text-muted-foreground">
                              ({seg.nodeId})
                            </span>
                          </span>
                          {seg.streaming ? (
                            <Loader2 className="h-3 w-3 animate-spin text-blue-500" />
                          ) : seg.durationMs !== undefined ? (
                            <span className="text-[10px]">{seg.durationMs}ms</span>
                          ) : null}
                        </div>

                        {seg.reasoning && (
                          <div className="rounded border bg-muted/30 text-[11px] text-muted-foreground">
                            <button
                              type="button"
                              onClick={() =>
                                setExpandedReasoning((prev) => ({
                                  ...prev,
                                  [reasonKey]: !prev[reasonKey],
                                }))
                              }
                              className="flex w-full items-center gap-1 px-2 py-1 font-medium"
                            >
                              {expandedReasoning[reasonKey] ? (
                                <ChevronDown className="h-3 w-3" />
                              ) : (
                                <ChevronRight className="h-3 w-3" />
                              )}
                              <span>深度思考过程</span>
                            </button>
                            {expandedReasoning[reasonKey] && (
                              <div className="whitespace-pre-wrap border-t px-2 py-1.5">
                                {seg.reasoning}
                              </div>
                            )}
                          </div>
                        )}

                        {seg.text && (
                          <div className="whitespace-pre-wrap leading-relaxed text-foreground">
                            {seg.text}
                            {seg.streaming && (
                              <span className="ml-0.5 inline-block h-3.5 w-1 animate-pulse bg-blue-500 align-middle" />
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}

                  {/* 结束节点最终输出（独立区块展示，即使上游有 LLM 输出也清晰可见） */}
                  {msg.endOutputText !== undefined && msg.status === "done" && (
                    <div className="space-y-1.5 rounded-lg border border-rose-200 bg-rose-50/40 p-2.5">
                      <div className="flex items-center gap-1.5 text-[11px] font-medium text-rose-700">
                        <Flag className="h-3 w-3" />
                        <span>结束节点输出</span>
                      </div>
                      <div className="whitespace-pre-wrap leading-relaxed text-foreground">
                        {msg.endOutputText || "（空输出）"}
                      </div>
                    </div>
                  )}

                  {/* 尚无任何输出时的执行中占位 */}
                  {msg.status === "streaming" && (msg.llmSegments ?? []).length === 0 && (
                    <div className="flex items-center gap-1.5 text-muted-foreground">
                      <Loader2 className="h-3 w-3 animate-spin" />
                      <span>执行中...</span>
                    </div>
                  )}

                  {msg.content &&
                    (msg.llmSegments ?? []).length === 0 &&
                    msg.endOutputText === undefined && (
                      <div className="whitespace-pre-wrap leading-relaxed text-foreground">
                        {msg.content}
                      </div>
                    )}

                  {msg.error && (
                    <div className="space-y-1.5 rounded border border-red-200 bg-red-50 p-2 text-[11px] text-red-700">
                      <div>{msg.error}</div>
                      {status === "failed" && runId && msg.id === activeAssistantId && (
                        <Button
                          size="sm"
                          variant="outline"
                          className="h-6 w-full border-red-300 bg-white text-[11px] text-red-700 hover:bg-red-100"
                          onClick={() => void handleRetry()}
                        >
                          <RotateCcw className="mr-1 h-3 w-3" />
                          从失败节点断点重试
                        </Button>
                      )}
                    </div>
                  )}

                  {msg.status === "done" && msg.durationMs !== undefined && (
                    <div className="text-[10px] text-muted-foreground">
                      {msg.totalSteps ?? 0} 步 · {msg.totalTokens ?? 0} tokens · {msg.durationMs}ms
                    </div>
                  )}
                </div>
              </div>
            ),
          )
        )}

        {/* 人工介入审批卡片 */}
        {status === "waiting_human" && pendingInterrupt && (
          <div className="space-y-2 rounded-lg border border-amber-300 bg-amber-50/70 p-3 text-xs">
            <div className="font-semibold text-amber-900">
              {pendingInterrupt.title || "等待人工审批"}
            </div>
            <div className="whitespace-pre-wrap text-amber-800">{pendingInterrupt.prompt}</div>
            <Input
              placeholder="填写审批备注（可选）"
              value={approvalComment}
              onChange={(e) => setApprovalComment(e.target.value)}
              className="h-7 bg-white text-xs"
            />
            <div className="flex gap-2">
              <Button
                size="sm"
                className="h-7 flex-1 text-xs"
                onClick={() => void handleResume(true)}
              >
                同意并继续
              </Button>
              <Button
                size="sm"
                variant="destructive"
                className="h-7 flex-1 text-xs"
                onClick={() => void handleResume(false)}
              >
                拒绝并继续
              </Button>
            </div>
          </div>
        )}

        {localError && (
          <div className="rounded-md border border-red-200 bg-red-50 p-2 text-xs text-red-700">
            {localError}
          </div>
        )}

        <div ref={messagesEndRef} />
      </div>

      {/* 底部多轮对话输入栏 */}
      <div className="border-t bg-background p-3">
        <div className="flex items-end gap-2 rounded-xl border bg-muted/20 px-3 py-2 focus-within:border-blue-400 focus-within:bg-background">
          <textarea
            rows={1}
            disabled={status === "running"}
            value={queryText}
            onChange={(e) => setQueryText(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="输入消息开始调试（Enter 发送）"
            className="max-h-24 min-h-[24px] flex-1 resize-none bg-transparent py-0.5 text-xs focus:outline-none"
          />
          {status === "running" ? (
            <Button
              type="button"
              variant="destructive"
              size="icon"
              className="h-7 w-7 shrink-0"
              title="停止运行"
              onClick={handleStop}
            >
              <Square className="h-3.5 w-3.5" />
            </Button>
          ) : (
            <Button
              type="button"
              size="icon"
              className="h-7 w-7 shrink-0 bg-blue-600 text-white hover:bg-blue-700"
              title="发送（Enter）"
              onClick={() => void handleSend()}
            >
              <Send className="h-3.5 w-3.5" />
            </Button>
          )}
        </div>
      </div>
    </aside>
  );
}
