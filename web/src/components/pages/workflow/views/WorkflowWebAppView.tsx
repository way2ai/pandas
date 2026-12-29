/**
 * Dify 风格 Web 独立对话入口（/workflows/:id/web）
 *
 * 核心能力：
 * 1. 左侧可折叠会话栏（Start New chat + 会话列表 + 设置入口 + POWERED BY Pandas）；
 * 2. 若 Start 节点配置了自定义入参（如 name），先展示 "New chat setup" 卡片填写后点击 Start Chat 才开启对话；
 *    若无自定义入参，直接进入对话界面；
 * 3. 底部输入框内容自动作为 inputs.query（对应 {{userinput.query}}）；
 * 4. 仅当 Start 节点开启 file_upload_enabled 时展示回形针附件上传图标，上传至 MinIO（带限流与自动过期删除），
 *    并透传到 inputs.files（对应 {{startinput.files}}）；
 * 5. 完整实时 SSE 渲染（思考过程 reasoning 折叠块 + 打字机流式正文 + 节点进度徽章 + 耗时/Token 汇总）；
 * 6. 持续支持通过 URL 参数（?conversation_id=...&conv_xxx=...）与 iframe postMessage 传入会话变量（如第三方用户 ID）。
 */
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { streamRunWorkflow, workflowApi } from "@/services/workflowApi";
import { useWorkflowEditorStore } from "@/stores/workflowEditorStore";
import type { StartNodeConfig, UploadedWorkflowFile, WorkflowSSEEvent } from "@/types/workflow";
import {
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Flag,
  Loader2,
  MessageSquare,
  PanelLeftClose,
  PanelLeftOpen,
  Paperclip,
  Send,
  SlidersHorizontal,
  Square,
  SquarePen,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ChangeEvent, type KeyboardEvent } from "react";
import { useSearchParams } from "react-router";

interface WorkflowWebAppViewProps {
  workflowId: string;
}

interface WebLlmSegment {
  nodeId: string;
  label: string;
  reasoning: string;
  text: string;
  streaming: boolean;
  durationMs?: number;
}

interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  files?: UploadedWorkflowFile[];
  /** 按执行顺序保存各 LLM 节点的流式思考过程与正文，避免多 LLM 节点输出粘连 */
  llmSegments?: WebLlmSegment[];
  /** 结束节点最终输出 */
  endOutputText?: string;
  status?: "streaming" | "done" | "error";
  error?: string;
  activeNodes?: { nodeId: string; status: "running" | "succeeded" | "failed" }[];
  durationMs?: number;
  totalTokens?: number;
}

interface ChatSessionItem {
  id: string;
  /** 后端自动生成并回传的 conversation_id（首轮发送前为 null，由系统自动生成） */
  conversationId: string | null;
  title: string;
  messages: ChatMessage[];
  started: boolean;
}

/** 从 URLSearchParams 解析 conv_ 前缀与 conversation_variables JSON 参数 */
function extractInitialConvVars(params: URLSearchParams): Record<string, string> {
  const result: Record<string, string> = {};
  const jsonParam = params.get("conversation_variables");
  if (jsonParam) {
    try {
      const parsed = JSON.parse(jsonParam) as unknown;
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        for (const [k, v] of Object.entries(parsed as Record<string, unknown>)) {
          if (v !== null && v !== undefined) {
            result[k] = typeof v === "object" ? JSON.stringify(v) : String(v);
          }
        }
      }
    } catch {
      // 忽略非法 JSON
    }
  }
  for (const [key, val] of params.entries()) {
    if (key.startsWith("conv_") && key.length > 5) {
      result[key.slice(5)] = val;
    }
  }
  return result;
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function WorkflowWebAppView({ workflowId }: WorkflowWebAppViewProps) {
  const [searchParams] = useSearchParams();
  const { name, description, nodes, conversationVariables } = useWorkflowEditorStore();

  const startNode = nodes.find((n) => n.type === "start");
  const startCfg = (startNode?.data.config ?? {}) as unknown as StartNodeConfig;
  const fileUploadEnabled = Boolean(startCfg.file_upload_enabled);
  const maxFiles = startCfg.max_files ?? 5;
  const maxFileSizeMb = startCfg.max_file_size_mb ?? 10;

  // 自定义入参：过滤内置的 query / files，只保留需要用户在 New chat setup 卡片里填写的自定义变量（如 name）
  const customStartVars = useMemo(
    () =>
      (startCfg.variables ?? []).filter(
        (v) => v.name.trim() && v.name.trim() !== "query" && v.name.trim() !== "files",
      ),
    [startCfg.variables],
  );
  const needsSetup = customStartVars.length > 0;

  // 左侧栏与设置弹窗状态
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [settingsOpen, setSettingsOpen] = useState(false);

  // 多会话管理（conversationId 首轮留空由后端自动生成，并通过 run_started 回传后在后续轮次复用）
  const [sessions, setSessions] = useState<ChatSessionItem[]>(() => {
    const presetConvId = searchParams.get("conversation_id") || null;
    return [
      {
        id: `local_${Date.now().toString(36)}`,
        conversationId: presetConvId,
        title: "新对话",
        messages: [],
        started: false,
      },
    ];
  });
  const [activeSessionId, setActiveSessionId] = useState<string>(
    () => sessions[0]?.id ?? "local_0",
  );

  const activeSession = useMemo(
    () => sessions.find((s) => s.id === activeSessionId) ?? sessions[0],
    [sessions, activeSessionId],
  );
  // 若工作流没有自定义 Start 变量，直接视为已开启对话；有自定义变量则需点 Start Chat
  const isChatReady = !needsSetup || Boolean(activeSession?.started);

  // 自定义变量与会话变量值
  const [customVarValues, setCustomVarValues] = useState<Record<string, string>>({});
  const [setupError, setSetupError] = useState<string | null>(null);
  const [rawConvVars, setRawConvVars] = useState<Record<string, string>>(() =>
    extractInitialConvVars(searchParams),
  );

  // 底部输入框与附件上传状态
  const [queryText, setQueryText] = useState("");
  const [pendingFiles, setPendingFiles] = useState<UploadedWorkflowFile[]>([]);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [streaming, setStreaming] = useState(false);
  const [expandedReasoning, setExpandedReasoning] = useState<Record<string, boolean>>({});

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const messagesEndRef = useRef<HTMLDivElement | null>(null);

  // 自动滚动到最新消息
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [activeSession?.messages]);

  // 监听父窗口 postMessage（支持 iframe / 气泡脚本动态注入第三方用户 ID 等会话变量）
  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      const data = event.data as
        | {
            type?: string;
            conversationId?: string;
            conversationVariables?: Record<string, unknown>;
          }
        | undefined;
      if (!data || data.type !== "way2ai:setConversationVariables") return;
      if (typeof data.conversationId === "string" && data.conversationId.trim()) {
        const cid = data.conversationId.trim();
        setSessions((prev) => {
          const existing = prev.find((s) => s.conversationId === cid);
          if (existing) {
            setActiveSessionId(existing.id);
            return prev;
          }
          const newId = `ext_${Date.now().toString(36)}`;
          setActiveSessionId(newId);
          return [
            { id: newId, conversationId: cid, title: "外部对话", messages: [], started: false },
            ...prev,
          ];
        });
      }
      if (data.conversationVariables && typeof data.conversationVariables === "object") {
        setRawConvVars((prev) => {
          const next = { ...prev };
          for (const [k, v] of Object.entries(data.conversationVariables!)) {
            if (v !== null && v !== undefined) {
              next[k] = typeof v === "object" ? JSON.stringify(v) : String(v);
            }
          }
          return next;
        });
      }
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, []);

  // 汇总所有会话变量名（DSL 声明 + URL/postMessage 注入）
  const allConvVarNames = useMemo(() => {
    const names = new Set<string>(conversationVariables.map((v) => v.name));
    for (const k of Object.keys(rawConvVars)) names.add(k);
    return Array.from(names);
  }, [conversationVariables, rawConvVars]);

  /** 开启全新对话（conversationId 置空，首轮由后端系统自动生成） */
  const handleNewChat = () => {
    if (streaming) abortRef.current?.abort();
    const newId = `local_${Date.now().toString(36)}`;
    setSessions((prev) => [
      { id: newId, conversationId: null, title: "新对话", messages: [], started: false },
      ...prev,
    ]);
    setActiveSessionId(newId);
    setQueryText("");
    setPendingFiles([]);
    setSetupError(null);
    setUploadError(null);
  };

  /** 点击 New chat setup 卡片的 Start Chat 按钮 */
  const handleStartChat = () => {
    for (const v of customStartVars) {
      const val = (customVarValues[v.name] ?? "").trim();
      if (v.required && !val) {
        setSetupError(`请填写必填项：${v.name}`);
        return;
      }
    }
    setSetupError(null);
    setSessions((prev) =>
      prev.map((s) => (s.id === activeSessionId ? { ...s, started: true } : s)),
    );
  };

  /** 选择并上传附件到 MinIO（对应 startinput.files） */
  const handleFileSelected = async (e: ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []);
    // 清空 input.value，允许重复选择同一个文件
    e.target.value = "";
    if (files.length === 0) return;

    setUploadError(null);
    if (pendingFiles.length + files.length > maxFiles) {
      setUploadError(`单次对话最多上传 ${maxFiles} 个附件`);
      return;
    }

    setUploading(true);
    try {
      const uploaded: UploadedWorkflowFile[] = [];
      for (const file of files) {
        if (file.size > maxFileSizeMb * 1024 * 1024) {
          throw new Error(`文件「${file.name}」超过 ${maxFileSizeMb} MB 上限`);
        }
        const meta = await workflowApi.uploadFile(workflowId, file);
        uploaded.push(meta);
      }
      setPendingFiles((prev) => [...prev, ...uploaded]);
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : "附件上传失败");
    } finally {
      setUploading(false);
    }
  };

  /** 更新当前会话中的某条助手消息（用于实时 SSE 增量渲染） */
  const patchAssistantMessage = (
    targetSessionId: string,
    msgId: string,
    updater: (msg: ChatMessage) => ChatMessage,
  ) => {
    setSessions((prev) =>
      prev.map((s) =>
        s.id === targetSessionId
          ? {
              ...s,
              messages: s.messages.map((m) => (m.id === msgId ? updater(m) : m)),
            }
          : s,
      ),
    );
  };

  /** 发送消息并实时消费 SSE 流 */
  const handleSend = async () => {
    const trimmed = queryText.trim();
    if (!isChatReady || streaming || uploading) return;
    if (!trimmed && pendingFiles.length === 0) return;

    const currentSessionId = activeSessionId;
    const attachedFiles = [...pendingFiles];
    const userMsgId = `u_${Date.now()}`;
    const assistantMsgId = `a_${Date.now() + 1}`;

    setQueryText("");
    setPendingFiles([]);
    setUploadError(null);

    // 1. 立即插入用户消息与空的流式助手占位消息
    setSessions((prev) =>
      prev.map((s) => {
        if (s.id !== currentSessionId) return s;
        const nextTitle =
          s.messages.length === 0
            ? (trimmed || attachedFiles[0]?.filename || "新对话").slice(0, 18)
            : s.title;
        return {
          ...s,
          title: nextTitle,
          messages: [
            ...s.messages,
            { id: userMsgId, role: "user", content: trimmed, files: attachedFiles },
            {
              id: assistantMsgId,
              role: "assistant",
              content: "",
              llmSegments: [],
              status: "streaming",
              activeNodes: [],
            },
          ],
        };
      }),
    );

    // 2. 组装 Start inputs：自定义变量 + 默认 query（userinput.query） + 附件 files（startinput.files）
    const inputs: Record<string, unknown> = {
      query: trimmed,
      files: attachedFiles,
    };
    for (const v of customStartVars) {
      const raw = customVarValues[v.name] ?? "";
      if (v.type === "number") inputs[v.name] = raw === "" ? null : Number(raw);
      else if (v.type === "boolean") inputs[v.name] = raw === "true";
      else inputs[v.name] = raw;
    }

    // 3. 组装会话变量（如第三方用户 ID）
    const convPayload: Record<string, unknown> = {};
    for (const varName of allConvVarNames) {
      const raw = rawConvVars[varName];
      if (raw === undefined || raw === "") continue;
      const meta = conversationVariables.find((c) => c.name === varName);
      if (meta?.type === "number") convPayload[varName] = Number(raw);
      else if (meta?.type === "boolean") convPayload[varName] = raw === "true";
      else if (meta?.type === "object" || meta?.type === "array") {
        try {
          convPayload[varName] = JSON.parse(raw);
        } catch {
          convPayload[varName] = raw;
        }
      } else {
        convPayload[varName] = raw;
      }
    }

    const controller = new AbortController();
    abortRef.current = controller;
    setStreaming(true);

    // 4. 实时消费 SSE 事件流，首轮记录后端自动生成的 conversation_id，逐帧更新助手消息气泡
    const onSSE = (evt: WorkflowSSEEvent) => {
      if (evt.event === "run_started" && evt.data.conversation_id) {
        const serverConvId = evt.data.conversation_id;
        setSessions((prev) =>
          prev.map((s) =>
            s.id === currentSessionId && !s.conversationId
              ? { ...s, conversationId: serverConvId }
              : s,
          ),
        );
      } else if (evt.event === "node_started") {
        patchAssistantMessage(currentSessionId, assistantMsgId, (m) => {
          const list = (m.activeNodes ?? []).filter((n) => n.nodeId !== evt.data.node_id);
          return {
            ...m,
            activeNodes: [...list, { nodeId: evt.data.node_id, status: "running" }],
          };
        });
      } else if (evt.event === "node_finished") {
        patchAssistantMessage(currentSessionId, assistantMsgId, (m) => {
          const list = (m.activeNodes ?? []).filter((n) => n.nodeId !== evt.data.node_id);
          const nextSegments = (m.llmSegments ?? []).map((seg) =>
            seg.nodeId === evt.data.node_id
              ? { ...seg, streaming: false, durationMs: evt.data.duration_ms }
              : seg,
          );
          return {
            ...m,
            activeNodes: [...list, { nodeId: evt.data.node_id, status: "succeeded" }],
            llmSegments: nextSegments,
          };
        });
      } else if (evt.event === "node_failed") {
        patchAssistantMessage(currentSessionId, assistantMsgId, (m) => {
          const list = (m.activeNodes ?? []).filter((n) => n.nodeId !== evt.data.node_id);
          const nextSegments = (m.llmSegments ?? []).map((seg) =>
            seg.nodeId === evt.data.node_id ? { ...seg, streaming: false } : seg,
          );
          return {
            ...m,
            activeNodes: [...list, { nodeId: evt.data.node_id, status: "failed" }],
            llmSegments: nextSegments,
          };
        });
      } else if (evt.event === "llm_chunk") {
        const targetNodeId = evt.data.node_id;
        const nodeLabel = nodes.find((n) => n.id === targetNodeId)?.data.label || targetNodeId;
        patchAssistantMessage(currentSessionId, assistantMsgId, (m) => {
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
        patchAssistantMessage(currentSessionId, assistantMsgId, (m) => {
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
            status: "done",
            durationMs: evt.data.duration_ms,
            totalTokens: evt.data.total_tokens_in + evt.data.total_tokens_out,
          };
        });
      } else if (evt.event === "run_failed") {
        patchAssistantMessage(currentSessionId, assistantMsgId, (m) => ({
          ...m,
          llmSegments: (m.llmSegments ?? []).map((s) => ({ ...s, streaming: false })),
          status: "error",
          error: evt.data.error,
        }));
      }
    };

    try {
      await streamRunWorkflow(
        workflowId,
        {
          mode: "debug",
          inputs,
          conversation_id: activeSession?.conversationId ?? undefined,
          conversation_variables: Object.keys(convPayload).length > 0 ? convPayload : undefined,
        },
        onSSE,
        controller.signal,
      );
      // 兜底：若 SSE 正常结束但未收到 run_finished，确保状态不再停留在 streaming
      patchAssistantMessage(currentSessionId, assistantMsgId, (m) =>
        m.status === "streaming" ? { ...m, status: "done" } : m,
      );
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        patchAssistantMessage(currentSessionId, assistantMsgId, (m) => ({
          ...m,
          status: "done",
          content: m.content || "（已停止生成）",
        }));
      } else {
        const msg = err instanceof Error ? err.message : "请求失败";
        patchAssistantMessage(currentSessionId, assistantMsgId, (m) => ({
          ...m,
          status: "error",
          error: msg,
        }));
      }
    } finally {
      setStreaming(false);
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
    <div className="flex h-full min-h-0 flex-1 overflow-hidden bg-white">
      {/* 左侧 Dify 风格会话边栏 */}
      {sidebarOpen && (
        <aside className="flex w-64 shrink-0 flex-col border-r bg-slate-50/80">
          {/* 顶部应用名 + 折叠按钮 */}
          <div className="flex items-center justify-between gap-2 px-4 py-3.5">
            <div className="flex min-w-0 items-center gap-2.5">
              <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-amber-100 text-amber-700 shadow-xs">
                <Bot className="h-4.5 w-4.5" />
              </div>
              <span className="truncate text-sm font-semibold text-slate-800">
                {name || "AI 助手"}
              </span>
            </div>
            <button
              type="button"
              title="收起边栏"
              onClick={() => setSidebarOpen(false)}
              className="rounded-md p-1 text-slate-400 transition-colors hover:bg-slate-200/70 hover:text-slate-700"
            >
              <PanelLeftClose className="h-4 w-4" />
            </button>
          </div>

          {/* Start New chat 按钮 */}
          <div className="px-3 pb-3">
            <button
              type="button"
              onClick={handleNewChat}
              className="flex w-full items-center justify-center gap-2 rounded-lg border bg-white px-3 py-2 text-xs font-medium text-blue-600 shadow-xs transition-colors hover:bg-blue-50/60"
            >
              <SquarePen className="h-3.5 w-3.5" />
              <span>Start New chat</span>
            </button>
          </div>

          {/* 会话历史列表 */}
          <div className="flex-1 space-y-1 overflow-y-auto px-2.5">
            {sessions.map((s) => {
              const isActive = s.id === activeSessionId;
              return (
                <button
                  key={s.id}
                  type="button"
                  onClick={() => setActiveSessionId(s.id)}
                  className={`flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-xs transition-colors ${
                    isActive
                      ? "bg-white font-medium text-slate-900 shadow-xs"
                      : "text-slate-600 hover:bg-slate-200/50"
                  }`}
                >
                  <MessageSquare className="h-3.5 w-3.5 shrink-0 text-slate-400" />
                  <span className="truncate">{s.title}</span>
                </button>
              );
            })}
          </div>

          {/* 底部设置按钮 + POWERED BY Pandas */}
          <div className="flex items-center justify-between border-t px-4 py-3 text-[11px] text-slate-400">
            <button
              type="button"
              title="查看或修改会话变量与入参"
              onClick={() => setSettingsOpen(true)}
              className="rounded-md p-1.5 text-slate-500 transition-colors hover:bg-slate-200/70 hover:text-slate-800"
            >
              <SlidersHorizontal className="h-4 w-4" />
            </button>
            <div className="flex items-center gap-1 tracking-wide">
              <span>POWERED BY</span>
              <span className="font-bold text-slate-700">Pandas</span>
            </div>
          </div>
        </aside>
      )}

      {/* 右侧主对话区 */}
      <div className="relative flex min-w-0 flex-1 flex-col bg-white">
        {!sidebarOpen && (
          <button
            type="button"
            title="展开边栏"
            onClick={() => setSidebarOpen(true)}
            className="absolute left-3 top-3 z-10 rounded-lg border bg-white p-1.5 text-slate-500 shadow-xs hover:text-slate-800"
          >
            <PanelLeftOpen className="h-4 w-4" />
          </button>
        )}

        {/* 消息滚动区 / New chat setup 启动卡片 */}
        <div className="flex-1 overflow-y-auto px-4 py-8">
          <div className="mx-auto max-w-3xl space-y-5">
            {/* 若未开启对话（有自定义 Start 变量需先填写）：渲染 Dify 风格 New chat setup 卡片 */}
            {!isChatReady ? (
              <div className="mx-auto max-w-xl space-y-5 pt-6">
                {description && (
                  <div className="rounded-2xl border bg-white px-5 py-4 text-sm text-slate-700 shadow-xs">
                    {description}
                  </div>
                )}

                <div className="overflow-hidden rounded-2xl border bg-white shadow-sm">
                  <div className="flex items-center gap-2.5 border-b bg-slate-50/60 px-5 py-3.5">
                    <span className="flex h-6 w-6 items-center justify-center rounded-md bg-blue-600 text-white">
                      <MessageSquare className="h-3.5 w-3.5" />
                    </span>
                    <span className="text-sm font-semibold text-slate-800">New chat setup</span>
                  </div>

                  <div className="space-y-4 p-5">
                    {setupError && (
                      <div className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
                        {setupError}
                      </div>
                    )}

                    {customStartVars.map((v) => (
                      <div key={v.name} className="space-y-1.5">
                        <Label className="text-xs font-medium text-slate-700">
                          {v.name}
                          {v.required && <span className="ml-1 text-red-500">*</span>}
                        </Label>
                        <Input
                          value={customVarValues[v.name] ?? ""}
                          placeholder={`请输入 ${v.name}`}
                          onChange={(e) =>
                            setCustomVarValues((prev) => ({
                              ...prev,
                              [v.name]: e.target.value,
                            }))
                          }
                          className="border-slate-200 bg-slate-100/70 focus-visible:bg-white"
                        />
                      </div>
                    ))}

                    <Button
                      type="button"
                      className="mt-2 h-10 w-full rounded-xl bg-blue-600 text-sm font-medium text-white hover:bg-blue-700"
                      onClick={handleStartChat}
                    >
                      Start Chat
                    </Button>
                  </div>
                </div>
              </div>
            ) : activeSession.messages.length === 0 ? (
              /* 已开启对话但尚无消息时的欢迎态 */
              <div className="mx-auto max-w-xl space-y-4 pt-12 text-center">
                <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-blue-50 text-blue-600">
                  <Bot className="h-6 w-6" />
                </div>
                <h2 className="text-lg font-semibold text-slate-800">{name || "AI 助手"}</h2>
                {description && <p className="text-sm text-slate-500">{description}</p>}
              </div>
            ) : (
              /* 实时多轮对话消息列表 */
              activeSession.messages.map((msg) =>
                msg.role === "user" ? (
                  <div key={msg.id} className="flex justify-end">
                    <div className="max-w-[82%] space-y-2 rounded-2xl rounded-tr-sm bg-blue-600 px-4 py-2.5 text-sm text-white shadow-xs">
                      {msg.files && msg.files.length > 0 && (
                        <div className="flex flex-wrap gap-1.5">
                          {msg.files.map((f) => (
                            <span
                              key={f.file_id}
                              className="inline-flex items-center gap-1 rounded-md bg-white/15 px-2 py-0.5 text-[11px]"
                            >
                              <Paperclip className="h-3 w-3" />
                              <span className="max-w-40 truncate">{f.filename}</span>
                            </span>
                          ))}
                        </div>
                      )}
                      {msg.content && <div className="whitespace-pre-wrap">{msg.content}</div>}
                    </div>
                  </div>
                ) : (
                  <div key={msg.id} className="flex items-start gap-3">
                    <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-amber-100 text-amber-700">
                      <Bot className="h-4 w-4" />
                    </div>
                    <div className="min-w-0 flex-1 space-y-2 rounded-2xl rounded-tl-sm border bg-slate-50/70 px-4 py-3 text-sm text-slate-800">
                      {/* 实时节点进度徽章 */}
                      {msg.activeNodes && msg.activeNodes.length > 0 && (
                        <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-slate-500">
                          {msg.activeNodes.map((n) => (
                            <span
                              key={n.nodeId}
                              className="inline-flex items-center gap-1 rounded-md border bg-white px-1.5 py-0.5 font-mono"
                            >
                              {n.status === "running" && (
                                <Loader2 className="h-3 w-3 animate-spin text-blue-500" />
                              )}
                              {n.status === "succeeded" && (
                                <CheckCircle2 className="h-3 w-3 text-emerald-500" />
                              )}
                              <span>{n.nodeId}</span>
                            </span>
                          ))}
                        </div>
                      )}

                      {/* 按 LLM 节点分别展示各自的思考过程与实时流式正文 */}
                      {(msg.llmSegments ?? []).map((seg) => {
                        const reasonKey = `${msg.id}:${seg.nodeId}`;
                        return (
                          <div
                            key={seg.nodeId}
                            className="space-y-1.5 rounded-xl border bg-white p-3"
                          >
                            <div className="flex items-center justify-between text-xs text-slate-500">
                              <span className="flex items-center gap-1.5 font-medium text-indigo-600">
                                <Bot className="h-3.5 w-3.5" />
                                <span>{seg.label}</span>
                                <span className="font-mono text-[11px] text-slate-400">
                                  ({seg.nodeId})
                                </span>
                              </span>
                              {seg.streaming ? (
                                <Loader2 className="h-3.5 w-3.5 animate-spin text-blue-500" />
                              ) : seg.durationMs !== undefined ? (
                                <span className="text-[11px]">{seg.durationMs}ms</span>
                              ) : null}
                            </div>

                            {seg.reasoning && (
                              <div className="rounded-lg border bg-slate-50/80 text-xs text-slate-500">
                                <button
                                  type="button"
                                  onClick={() =>
                                    setExpandedReasoning((prev) => ({
                                      ...prev,
                                      [reasonKey]: !prev[reasonKey],
                                    }))
                                  }
                                  className="flex w-full items-center gap-1.5 px-2.5 py-1.5 font-medium text-slate-600"
                                >
                                  {expandedReasoning[reasonKey] ? (
                                    <ChevronDown className="h-3.5 w-3.5" />
                                  ) : (
                                    <ChevronRight className="h-3.5 w-3.5" />
                                  )}
                                  <span>深度思考过程</span>
                                </button>
                                {expandedReasoning[reasonKey] && (
                                  <div className="whitespace-pre-wrap border-t px-2.5 py-2 leading-relaxed">
                                    {seg.reasoning}
                                  </div>
                                )}
                              </div>
                            )}

                            {seg.text && (
                              <div className="whitespace-pre-wrap leading-relaxed text-slate-800">
                                {seg.text}
                                {seg.streaming && (
                                  <span className="ml-0.5 inline-block h-4 w-1.5 animate-pulse bg-blue-500 align-middle" />
                                )}
                              </div>
                            )}
                          </div>
                        );
                      })}

                      {/* 结束节点最终输出 */}
                      {msg.endOutputText !== undefined && msg.status === "done" && (
                        <div className="space-y-1.5 rounded-xl border border-rose-200 bg-rose-50/40 p-3">
                          <div className="flex items-center gap-1.5 text-xs font-medium text-rose-700">
                            <Flag className="h-3.5 w-3.5" />
                            <span>结束节点输出</span>
                          </div>
                          <div className="whitespace-pre-wrap leading-relaxed text-slate-800">
                            {msg.endOutputText || "（空输出）"}
                          </div>
                        </div>
                      )}

                      {msg.status === "streaming" && (msg.llmSegments ?? []).length === 0 && (
                        <div className="flex items-center gap-1.5 text-xs text-slate-400">
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          <span>正在思考与生成中...</span>
                        </div>
                      )}

                      {msg.content &&
                        (msg.llmSegments ?? []).length === 0 &&
                        msg.endOutputText === undefined && (
                          <div className="whitespace-pre-wrap leading-relaxed text-slate-800">
                            {msg.content}
                          </div>
                        )}

                      {msg.error && (
                        <div className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
                          {msg.error}
                        </div>
                      )}

                      {msg.status === "done" && msg.durationMs !== undefined && (
                        <div className="pt-1 text-[11px] text-slate-400">
                          耗时 {msg.durationMs}ms
                          {msg.totalTokens ? ` · ${msg.totalTokens} tokens` : ""}
                        </div>
                      )}
                    </div>
                  </div>
                ),
              )
            )}
            <div ref={messagesEndRef} />
          </div>
        </div>

        {/* 底部 Dify 风格对话输入栏（映射 userinput.query + startinput.files） */}
        <div className="px-4 pb-5 pt-2">
          <div className="mx-auto max-w-3xl space-y-2">
            {uploadError && (
              <div className="rounded-lg border border-red-200 bg-red-50 px-3 py-1.5 text-xs text-red-700">
                {uploadError}
              </div>
            )}

            {/* 已上传待发送的附件标签 */}
            {pendingFiles.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {pendingFiles.map((f) => (
                  <span
                    key={f.file_id}
                    className="inline-flex items-center gap-1.5 rounded-lg border bg-slate-50 px-2.5 py-1 text-xs text-slate-700"
                  >
                    <Paperclip className="h-3 w-3 text-slate-400" />
                    <span className="max-w-44 truncate">{f.filename}</span>
                    <span className="text-[10px] text-slate-400">{formatFileSize(f.size)}</span>
                    <button
                      type="button"
                      onClick={() =>
                        setPendingFiles((prev) => prev.filter((item) => item.file_id !== f.file_id))
                      }
                      className="text-slate-400 hover:text-slate-700"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </span>
                ))}
              </div>
            )}

            <div
              className={`flex items-end gap-2 rounded-2xl border bg-white px-3.5 py-2.5 shadow-sm transition-all ${
                !isChatReady
                  ? "pointer-events-none opacity-50"
                  : "focus-within:border-blue-400 focus-within:ring-2 focus-within:ring-blue-100"
              }`}
            >
              <textarea
                rows={1}
                disabled={!isChatReady || streaming}
                value={queryText}
                onChange={(e) => setQueryText(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder={`Talk to ${name || "AI 助手"}`}
                className="max-h-32 min-h-[28px] flex-1 resize-none bg-transparent py-1 text-sm text-slate-800 placeholder:text-slate-400 focus:outline-none"
              />

              {/* 仅当工作流 Start 节点开启文件上传功能时，才展示回形针附件上传图标 */}
              {fileUploadEnabled && (
                <>
                  <input
                    ref={fileInputRef}
                    type="file"
                    multiple
                    className="hidden"
                    onChange={(e) => void handleFileSelected(e)}
                  />
                  <button
                    type="button"
                    disabled={!isChatReady || streaming || uploading}
                    title={`上传附件（最多 ${maxFiles} 个，单文件 ≤ ${maxFileSizeMb}MB）`}
                    onClick={() => fileInputRef.current?.click()}
                    className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-slate-100 hover:text-slate-700 disabled:opacity-50"
                  >
                    {uploading ? (
                      <Loader2 className="h-4 w-4 animate-spin text-blue-600" />
                    ) : (
                      <Paperclip className="h-4 w-4" />
                    )}
                  </button>
                </>
              )}

              {streaming ? (
                <button
                  type="button"
                  title="停止生成"
                  onClick={() => abortRef.current?.abort()}
                  className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-red-500 text-white transition-colors hover:bg-red-600"
                >
                  <Square className="h-3.5 w-3.5" />
                </button>
              ) : (
                <button
                  type="button"
                  disabled={
                    !isChatReady || uploading || (!queryText.trim() && pendingFiles.length === 0)
                  }
                  title="发送（Enter）"
                  onClick={() => void handleSend()}
                  className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-blue-600 text-white transition-colors hover:bg-blue-700 disabled:bg-blue-300"
                >
                  <Send className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
          </div>
        </div>
      </div>

      {/* 底部左下角设置弹窗：查看/修改当前会话变量（如第三方用户 ID）与自定义入参 */}
      <Dialog open={settingsOpen} onOpenChange={setSettingsOpen}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>会话参数与变量设置</DialogTitle>
          </DialogHeader>
          <div className="space-y-4 text-xs">
            <div className="space-y-1">
              <Label className="text-xs text-muted-foreground">
                当前对话 ID（conversation_id）
              </Label>
              <Input
                value={activeSession?.conversationId || "发送首条消息后由系统自动生成"}
                readOnly
                className="h-8 font-mono text-xs"
              />
            </div>

            {customStartVars.length > 0 && (
              <div className="space-y-2 border-t pt-3">
                <div className="font-medium text-foreground">自定义开始入参</div>
                {customStartVars.map((v) => (
                  <div key={v.name} className="space-y-1">
                    <Label className="text-xs">{v.name}</Label>
                    <Input
                      value={customVarValues[v.name] ?? ""}
                      onChange={(e) =>
                        setCustomVarValues((prev) => ({ ...prev, [v.name]: e.target.value }))
                      }
                      className="h-8 text-xs"
                    />
                  </div>
                ))}
              </div>
            )}

            {allConvVarNames.length > 0 && (
              <div className="space-y-2 border-t pt-3">
                <div className="font-medium text-foreground">
                  会话变量（conversation.*，会话期间生效）
                </div>
                {allConvVarNames.map((varName) => (
                  <div key={varName} className="space-y-1">
                    <Label className="font-mono text-xs">{varName}</Label>
                    <Input
                      value={rawConvVars[varName] ?? ""}
                      placeholder={`输入 ${varName}`}
                      onChange={(e) =>
                        setRawConvVars((prev) => ({ ...prev, [varName]: e.target.value }))
                      }
                      className="h-8 text-xs"
                    />
                  </div>
                ))}
              </div>
            )}
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
