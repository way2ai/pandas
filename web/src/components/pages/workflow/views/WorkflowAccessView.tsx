/**
 * 工作流「访问入口」视图（参考 Dify 访问入口页面设计）
 *
 * 布局结构：2 列卡片网格，覆盖 4 种对外访问与触发方式：
 * 1. Web 入口（托管 URL + 嵌入网站弹窗：气泡脚本 / iframe）
 * 2. 后端服务 API（Endpoint + API 密钥管理 + cURL 调用文档）
 * 3. Webhook 触发器（新建一次性密钥 + URL 复制 + 启停/删除）
 * 4. 定时器 Cron（新建 Cron 表达式 + 默认入参 JSON + 启停/删除）
 */
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { workflowApi } from "@/services/workflowApi";
import { useWorkflowEditorStore } from "@/stores/workflowEditorStore";
import type { WorkflowTriggerCreatedResult, WorkflowTriggerItem } from "@/types/workflow";
import {
  AppWindow,
  BookOpen,
  Check,
  Clock,
  Code2,
  Copy,
  ExternalLink,
  KeyRound,
  MessageCircle,
  Plus,
  Power,
  Trash2,
  Webhook,
  Workflow,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

interface WorkflowAccessViewProps {
  workflowId: string;
  workflowName: string;
}

/** 常用 Cron 表达式快捷预设（标准 5 段：分 时 日 月 周） */
const CRON_PRESETS: { label: string; expr: string }[] = [
  { label: "每 5 分钟", expr: "*/5 * * * *" },
  { label: "每小时整点", expr: "0 * * * *" },
  { label: "每天 09:00", expr: "0 9 * * *" },
  { label: "每周一 09:00", expr: "0 9 * * 1" },
];

/** 轻量级开关按钮组件（参考 Dify 卡片右上角蓝色 Switch） */
function ToggleSwitch({
  checked,
  onChange,
  label,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      onClick={() => onChange(!checked)}
      className={`relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full transition-colors ${
        checked ? "bg-blue-600" : "bg-muted-foreground/30"
      }`}
    >
      <span
        className={`inline-block h-3.5 w-3.5 transform rounded-full bg-white shadow transition-transform ${
          checked ? "translate-x-4.5" : "translate-x-1"
        }`}
      />
    </button>
  );
}

export function WorkflowAccessView({ workflowId, workflowName }: WorkflowAccessViewProps) {
  const conversationVariables = useWorkflowEditorStore((s) => s.conversationVariables);
  const [triggers, setTriggers] = useState<WorkflowTriggerItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  // Web 应用 & 后端服务 API 开关状态（本地交互态，便于直观体验）
  const [webEnabled, setWebEnabled] = useState(true);
  const [apiEnabled, setApiEnabled] = useState(true);

  // 弹窗状态
  const [embedModalOpen, setEmbedModalOpen] = useState(false);
  const [embedTab, setEmbedTab] = useState<"bubble" | "iframe">("bubble");
  const [apiKeyModalOpen, setApiKeyModalOpen] = useState(false);
  const [apiDocModalOpen, setApiDocModalOpen] = useState(false);
  // API 调用文档弹窗 Tab：对应后端 response_mode 的三种模式
  const [apiDocTab, setApiDocTab] = useState<"streaming" | "blocking" | "async">("streaming");
  const [cronModalOpen, setCronModalOpen] = useState(false);

  // 新建触发器状态
  const [creatingType, setCreatingType] = useState<string | null>(null);
  const [newlyCreatedWebhook, setNewlyCreatedWebhook] =
    useState<WorkflowTriggerCreatedResult | null>(null);
  const [newlyCreatedApiKey, setNewlyCreatedApiKey] =
    useState<WorkflowTriggerCreatedResult | null>(null);

  // 新建 Cron 表单状态
  const [cronName, setCronName] = useState("每日定时任务");
  const [cronExpr, setCronExpr] = useState("0 9 * * *");
  const [cronInputsJson, setCronInputsJson] = useState('{\n  "query": "每日汇总"\n}');

  const origin = typeof window !== "undefined" ? window.location.origin : "";
  const webAppUrl = `${origin}/workflows/${workflowId}/web`;
  const apiEndpoint = `${origin}/api/workflows/${workflowId}/run`;

  /** 一次性拉取该工作流的全部触发器，再在前端按 trigger_type 分组展示 */
  const loadTriggers = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await workflowApi.listTriggers(workflowId);
      setTriggers(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载触发器配置失败");
    } finally {
      setLoading(false);
    }
  }, [workflowId]);

  useEffect(() => {
    void loadTriggers();
  }, [loadTriggers]);

  // 按类型分组：Webhook / Cron / API Key
  const webhookTriggers = useMemo(
    () => triggers.filter((t) => t.trigger_type === "webhook"),
    [triggers],
  );
  const cronTriggers = useMemo(
    () => triggers.filter((t) => t.trigger_type === "cron"),
    [triggers],
  );
  const apiKeyTriggers = useMemo(
    () => triggers.filter((t) => t.trigger_type === "api_key"),
    [triggers],
  );

  const handleCopy = async (key: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      window.setTimeout(() => {
        setCopiedKey((prev) => (prev === key ? null : prev));
      }, 1500);
    } catch {
      setError("复制失败，请手动选中复制");
    }
  };

  /** 创建 Webhook 触发器 */
  const handleCreateWebhook = async () => {
    setCreatingType("webhook");
    setError(null);
    try {
      const created = await workflowApi.createTrigger(workflowId, {
        trigger_type: "webhook",
        enabled: true,
        config: {},
      });
      setNewlyCreatedWebhook(created);
      await loadTriggers();
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建 Webhook 失败");
    } finally {
      setCreatingType(null);
    }
  };

  /** 创建 API 密钥 */
  const handleCreateApiKey = async () => {
    setCreatingType("api_key");
    setError(null);
    try {
      const created = await workflowApi.createTrigger(workflowId, {
        trigger_type: "api_key",
        enabled: true,
        config: { name: `API Key ${apiKeyTriggers.length + 1}` },
      });
      setNewlyCreatedApiKey(created);
      await loadTriggers();
    } catch (err) {
      setError(err instanceof Error ? err.message : "生成 API 密钥失败");
    } finally {
      setCreatingType(null);
    }
  };

  /** 创建定时器（Cron）触发器 */
  const handleCreateCron = async () => {
    const trimmedExpr = cronExpr.trim();
    if (trimmedExpr.split(/\s+/).length !== 5) {
      setError("请输入标准 5 段 Cron 表达式（例如：0 9 * * *）");
      return;
    }

    let parsedInputs: Record<string, unknown> = {};
    try {
      const obj = JSON.parse(cronInputsJson || "{}") as unknown;
      if (typeof obj !== "object" || obj === null || Array.isArray(obj)) {
        throw new Error("入参必须是 JSON 对象");
      }
      parsedInputs = obj as Record<string, unknown>;
    } catch {
      setError("默认入参必须是合法的 JSON 对象格式");
      return;
    }

    setCreatingType("cron");
    setError(null);
    try {
      await workflowApi.createTrigger(workflowId, {
        trigger_type: "cron",
        enabled: true,
        config: {
          name: cronName.trim() || "定时任务",
          cron: trimmedExpr,
          inputs: parsedInputs,
        },
      });
      setCronModalOpen(false);
      await loadTriggers();
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建定时器失败");
    } finally {
      setCreatingType(null);
    }
  };

  /** 切换触发器启停状态 */
  const handleToggleTrigger = async (trigger: WorkflowTriggerItem) => {
    setError(null);
    try {
      const updated = await workflowApi.updateTrigger(workflowId, trigger.id, !trigger.enabled);
      setTriggers((prev) => prev.map((t) => (t.id === trigger.id ? updated : t)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "更新状态失败");
    }
  };

  /** 删除触发器 */
  const handleDeleteTrigger = async (trigger: WorkflowTriggerItem) => {
    if (!window.confirm("确定要删除该配置吗？删除后对应调用将立即失效。")) return;
    setError(null);
    try {
      await workflowApi.deleteTrigger(workflowId, trigger.id);
      setTriggers((prev) => prev.filter((t) => t.id !== trigger.id));
      if (newlyCreatedWebhook?.id === trigger.id) setNewlyCreatedWebhook(null);
      if (newlyCreatedApiKey?.id === trigger.id) setNewlyCreatedApiKey(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    }
  };

  // 根据已定义的会话变量动态生成示例对象与 URL 参数（未定义时给出 third_party_user_id 典型示范）
  const sampleConvObj = useMemo(() => {
    if (conversationVariables.length === 0) {
      return { third_party_user_id: "u_1001" };
    }
    const obj: Record<string, unknown> = {};
    for (const cv of conversationVariables) {
      obj[cv.name] =
        cv.default_value !== null && cv.default_value !== undefined && cv.default_value !== ""
          ? cv.default_value
          : `<${cv.name}>`;
    }
    return obj;
  }, [conversationVariables]);

  const sampleConvQuery = useMemo(
    () =>
      Object.entries(sampleConvObj)
        .map(([k, v]) => `conv_${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`)
        .join("&"),
    [sampleConvObj],
  );

  // Web 嵌入代码片段：1) 气泡脚本（支持传入 conversationVariables）  2) iframe（支持 URL conv_ 参数与 postMessage）
  const bubbleScriptCode = `<script>
  window.way2aiChatbotConfig = {
    workflowId: "${workflowId}",
    baseUrl: "${origin}",
    title: "${workflowName || "AI 助手"}",
    position: "bottom-right",
    // 传入自定义会话变量（如第三方用户 ID），对话期间自动持久化生效（conversation_id 由系统自动生成）
    conversationVariables: ${JSON.stringify(sampleConvObj, null, 4).replace(/\n/g, "\n    ")}
  };
</script>
<script src="${origin}/embed/bubble.min.js" defer></script>`;

  const iframeEmbedCode = `<iframe
  id="way2ai-workflow-frame"
  src="${webAppUrl}?embed=1&${sampleConvQuery}"
  style="width: 100%; height: 100%; min-height: 680px; border: 0; border-radius: 12px;"
  allow="microphone; clipboard-write"
></iframe>
<!-- 也可在父页面加载后通过 postMessage 动态注入第三方会话变量：
<script>
  document.getElementById("way2ai-workflow-frame").contentWindow.postMessage({
    type: "way2ai:setConversationVariables",
    conversationVariables: ${JSON.stringify(sampleConvObj)}
  }, "${origin}");
</script>
-->`;

  // 开放 API cURL 调用示例（三种模式：streaming / blocking / async）
  const apiStreamingCurlSnippet = `curl -X POST "${apiEndpoint}" \\
  -H "Content-Type: application/json" \\
  -H "Accept: text/event-stream" \\
  -H "Authorization: Bearer <YOUR_API_KEY>" \\
  -d '{
    "mode": "published",
    "response_mode": "streaming",
    "inputs": { "query": "你好" },
    "conversation_id": "",
    "conversation_variables": ${JSON.stringify(sampleConvObj)}
  }'`;

  const apiBlockingCurlSnippet = `curl -X POST "${apiEndpoint}" \\
  -H "Content-Type: application/json" \\
  -H "Authorization: Bearer <YOUR_API_KEY>" \\
  -H "Idempotency-Key: req-20261229-001" \\
  -d '{
    "mode": "published",
    "response_mode": "blocking",
    "timeout_seconds": 60,
    "inputs": { "query": "你好" },
    "conversation_variables": ${JSON.stringify(sampleConvObj)}
  }'`;

  const apiAsyncSubmitCurlSnippet = `curl -X POST "${apiEndpoint}" \\
  -H "Content-Type: application/json" \\
  -H "Authorization: Bearer <YOUR_API_KEY>" \\
  -H "Idempotency-Key: req-20261229-002" \\
  -d '{
    "mode": "published",
    "response_mode": "async",
    "inputs": { "query": "请生成深度行业报告" },
    "conversation_variables": ${JSON.stringify(sampleConvObj)},
    "callback_url": "https://your-service.example.com/webhooks/workflow-done",
    "callback_secret": "your-hmac-secret"
  }'`;

  const apiAsyncPollCurlSnippet = `curl -X GET "${origin}/api/workflows/${workflowId}/runs/<RUN_ID>" \\
  -H "Authorization: Bearer <YOUR_API_KEY>"`;

  const webhookCurlSnippet =
    newlyCreatedWebhook?.webhook_url && newlyCreatedWebhook.webhook_secret
      ? `curl -X POST "${origin}${newlyCreatedWebhook.webhook_url}" \\
  -H "Content-Type: application/json" \\
  -H "X-Webhook-Secret: ${newlyCreatedWebhook.webhook_secret}" \\
  -d '{"query": "hello"}'`
      : "";

  return (
    <div className="flex-1 overflow-y-auto bg-muted/20 p-6">
      <div className="mx-auto max-w-6xl space-y-6">
        {/* 页面标题区（参考 Dify 访问入口顶部） */}
        <div>
          <h1 className="text-lg font-semibold text-foreground">访问入口</h1>
          <p className="mt-1 text-xs text-muted-foreground">
            此应用的所有访问与触发方式。访问入口仅对应当前运行/已发布版本。
          </p>
        </div>

        {error && (
          <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-2.5 text-xs text-red-700">
            {error}
          </div>
        )}

        {/* 2 列响应式卡片网格 */}
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          {/* 卡片 1：Web 入口（托管 URL + 气泡脚本 / iframe） */}
          <div className="flex flex-col justify-between rounded-xl border bg-card p-5 shadow-xs">
            <div className="space-y-4">
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-center gap-3">
                  <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-blue-50 text-blue-600">
                    <AppWindow className="h-5 w-5" />
                  </div>
                  <div>
                    <div className="text-sm font-semibold">Web 应用</div>
                    <div className="text-xs text-muted-foreground">
                      通过托管网页、气泡脚本或 iframe 嵌入使用应用
                    </div>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <span
                    className={`flex items-center gap-1.5 text-xs font-medium ${
                      webEnabled ? "text-emerald-600" : "text-muted-foreground"
                    }`}
                  >
                    <span
                      className={`h-2 w-2 rounded-full ${
                        webEnabled ? "bg-emerald-500" : "bg-muted-foreground/40"
                      }`}
                    />
                    {webEnabled ? "服务中" : "已停用"}
                  </span>
                  <ToggleSwitch
                    checked={webEnabled}
                    onChange={setWebEnabled}
                    label="切换 Web 应用状态"
                  />
                </div>
              </div>

              <div className="space-y-1.5">
                <div className="text-xs font-medium text-muted-foreground">访问 URL</div>
                <div className="flex items-center gap-1.5 rounded-lg border bg-muted/40 px-3 py-2 text-xs">
                  <span className="min-w-0 flex-1 truncate font-mono text-foreground/90">
                    {webAppUrl}
                  </span>
                  <Button
                    type="button"
                    size="icon"
                    variant="ghost"
                    className="h-6 w-6 shrink-0"
                    title="复制 URL"
                    onClick={() => void handleCopy("web-url", webAppUrl)}
                  >
                    {copiedKey === "web-url" ? (
                      <Check className="h-3.5 w-3.5 text-emerald-600" />
                    ) : (
                      <Copy className="h-3.5 w-3.5" />
                    )}
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="h-6 shrink-0 px-2 text-xs"
                    disabled={!webEnabled}
                    onClick={() => window.open(webAppUrl, "_blank", "noopener,noreferrer")}
                  >
                    <ExternalLink className="mr-1 h-3 w-3" />
                    打开
                  </Button>
                </div>
                <div className="text-[11px] text-muted-foreground">
                  支持通过 URL 参数传递会话变量：
                  <code className="ml-1 rounded bg-muted px-1 font-mono text-[10px]">
                    ?{sampleConvQuery}
                  </code>
                </div>
              </div>
            </div>

            <div className="mt-5 flex flex-wrap items-center gap-2 border-t pt-4">
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => {
                  setEmbedTab("bubble");
                  setEmbedModalOpen(true);
                }}
              >
                <MessageCircle className="mr-1.5 h-3.5 w-3.5" />
                气泡脚本
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => {
                  setEmbedTab("iframe");
                  setEmbedModalOpen(true);
                }}
              >
                <Code2 className="mr-1.5 h-3.5 w-3.5" />
                iframe 嵌入
              </Button>
            </div>
          </div>

          {/* 卡片 2：后端服务 API（Endpoint + API 密钥 + 调用文档） */}
          <div className="flex flex-col justify-between rounded-xl border bg-card p-5 shadow-xs">
            <div className="space-y-4">
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-center gap-3">
                  <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-indigo-50 text-indigo-600">
                    <Workflow className="h-5 w-5" />
                  </div>
                  <div>
                    <div className="text-sm font-semibold">后端服务 API</div>
                    <div className="text-xs text-muted-foreground">
                      支持 SSE 流式、Blocking 同步、Async 异步三种模式集成到业务服务
                    </div>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <span
                    className={`flex items-center gap-1.5 text-xs font-medium ${
                      apiEnabled ? "text-emerald-600" : "text-muted-foreground"
                    }`}
                  >
                    <span
                      className={`h-2 w-2 rounded-full ${
                        apiEnabled ? "bg-emerald-500" : "bg-muted-foreground/40"
                      }`}
                    />
                    {apiEnabled ? "服务中" : "已停用"}
                  </span>
                  <ToggleSwitch
                    checked={apiEnabled}
                    onChange={setApiEnabled}
                    label="切换后端 API 状态"
                  />
                </div>
              </div>

              <div className="space-y-1.5">
                <div className="text-xs font-medium text-muted-foreground">API Endpoint</div>
                <div className="flex items-center gap-1.5 rounded-lg border bg-muted/40 px-3 py-2 text-xs">
                  <span className="min-w-0 flex-1 truncate font-mono text-foreground/90">
                    {apiEndpoint}
                  </span>
                  <Button
                    type="button"
                    size="icon"
                    variant="ghost"
                    className="h-6 w-6 shrink-0"
                    title="复制 API Endpoint"
                    onClick={() => void handleCopy("api-endpoint", apiEndpoint)}
                  >
                    {copiedKey === "api-endpoint" ? (
                      <Check className="h-3.5 w-3.5 text-emerald-600" />
                    ) : (
                      <Copy className="h-3.5 w-3.5" />
                    )}
                  </Button>
                </div>
              </div>
            </div>

            <div className="mt-5 flex flex-wrap items-center gap-2 border-t pt-4">
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => {
                  setNewlyCreatedApiKey(null);
                  setApiKeyModalOpen(true);
                }}
              >
                <KeyRound className="mr-1.5 h-3.5 w-3.5" />
                API 密钥
                <Badge variant="secondary" className="ml-1.5 px-1.5 py-0 text-[10px]">
                  {apiKeyTriggers.length}
                </Badge>
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => setApiDocModalOpen(true)}
              >
                <BookOpen className="mr-1.5 h-3.5 w-3.5" />
                查阅 API 文档
              </Button>
            </div>
          </div>

          {/* 卡片 3：Webhook 触发器 */}
          <div className="flex flex-col justify-between rounded-xl border bg-card p-5 shadow-xs">
            <div className="space-y-4">
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-center gap-3">
                  <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-amber-50 text-amber-600">
                    <Webhook className="h-5 w-5" />
                  </div>
                  <div>
                    <div className="text-sm font-semibold">Webhook 触发器</div>
                    <div className="text-xs text-muted-foreground">
                      外部事件推送触发（验签 + RabbitMQ 异步队列执行）
                    </div>
                  </div>
                </div>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={creatingType === "webhook"}
                  onClick={() => void handleCreateWebhook()}
                >
                  <Plus className="mr-1 h-3.5 w-3.5" />
                  {creatingType === "webhook" ? "创建中..." : "新建"}
                </Button>
              </div>

              {/* 新建 Webhook 一次性明文密钥与 cURL 卡片 */}
              {newlyCreatedWebhook?.webhook_secret && (
                <div className="space-y-2 rounded-lg border border-amber-300 bg-amber-50/70 p-3 text-xs">
                  <div className="font-semibold text-amber-900">
                    Webhook 已创建（Secret 仅显示一次，请妥善保存）
                  </div>
                  <div className="flex items-center justify-between gap-2 rounded bg-white px-2 py-1 font-mono">
                    <span className="truncate">{newlyCreatedWebhook.webhook_secret}</span>
                    <Button
                      size="icon"
                      variant="ghost"
                      className="h-6 w-6 shrink-0"
                      onClick={() =>
                        void handleCopy("wh-sec", newlyCreatedWebhook.webhook_secret!)
                      }
                    >
                      {copiedKey === "wh-sec" ? (
                        <Check className="h-3.5 w-3.5 text-emerald-600" />
                      ) : (
                        <Copy className="h-3.5 w-3.5" />
                      )}
                    </Button>
                  </div>
                  {webhookCurlSnippet && (
                    <div className="space-y-1">
                      <div className="flex items-center justify-between text-amber-800">
                        <span>测试命令（cURL）</span>
                        <Button
                          size="sm"
                          variant="ghost"
                          className="h-5 px-1.5 text-[11px]"
                          onClick={() => void handleCopy("wh-curl", webhookCurlSnippet)}
                        >
                          {copiedKey === "wh-curl" ? "已复制" : "复制"}
                        </Button>
                      </div>
                      <pre className="max-h-24 overflow-auto whitespace-pre-wrap break-all rounded bg-white p-2 font-mono text-[11px]">
                        {webhookCurlSnippet}
                      </pre>
                    </div>
                  )}
                </div>
              )}

              {/* 已有 Webhook 列表 */}
              <div className="max-h-48 space-y-2 overflow-y-auto">
                {loading ? (
                  <div className="py-4 text-center text-xs text-muted-foreground">加载中...</div>
                ) : webhookTriggers.length === 0 ? (
                  <div className="rounded-lg border border-dashed py-6 text-center text-xs text-muted-foreground">
                    暂无 Webhook，点击右上角「新建」即可生成专属回调地址与密钥
                  </div>
                ) : (
                  webhookTriggers.map((t) => {
                    const hookUrl = `${origin}/api/hooks/workflows/${t.id}`;
                    return (
                      <div
                        key={t.id}
                        className="flex items-center justify-between gap-2 rounded-lg border bg-muted/20 px-3 py-2 text-xs"
                      >
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="flex items-center gap-1.5">
                            <Badge variant={t.enabled ? "secondary" : "destructive"}>
                              {t.enabled ? "已启用" : "已停用"}
                            </Badge>
                            <span className="text-[11px] text-muted-foreground">
                              {new Date(t.created_at).toLocaleDateString()}
                            </span>
                          </div>
                          <div className="truncate font-mono text-[11px] text-muted-foreground">
                            {hookUrl}
                          </div>
                        </div>
                        <div className="flex shrink-0 items-center gap-1">
                          <Button
                            size="icon"
                            variant="ghost"
                            className="h-7 w-7"
                            title="复制 Webhook URL"
                            onClick={() => void handleCopy(t.id, hookUrl)}
                          >
                            {copiedKey === t.id ? (
                              <Check className="h-3.5 w-3.5 text-emerald-600" />
                            ) : (
                              <Copy className="h-3.5 w-3.5" />
                            )}
                          </Button>
                          <Button
                            size="icon"
                            variant="ghost"
                            className="h-7 w-7"
                            title={t.enabled ? "停用" : "启用"}
                            onClick={() => void handleToggleTrigger(t)}
                          >
                            <Power
                              className={`h-3.5 w-3.5 ${
                                t.enabled ? "text-emerald-600" : "text-muted-foreground"
                              }`}
                            />
                          </Button>
                          <Button
                            size="icon"
                            variant="ghost"
                            className="h-7 w-7 text-muted-foreground hover:text-destructive"
                            title="删除"
                            onClick={() => void handleDeleteTrigger(t)}
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </Button>
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            </div>
          </div>

          {/* 卡片 4：定时器（Cron） */}
          <div className="flex flex-col justify-between rounded-xl border bg-card p-5 shadow-xs">
            <div className="space-y-4">
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-center gap-3">
                  <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-emerald-50 text-emerald-600">
                    <Clock className="h-5 w-5" />
                  </div>
                  <div>
                    <div className="text-sm font-semibold">定时器（Cron）</div>
                    <div className="text-xs text-muted-foreground">
                      按固定 Cron 周期自动触发工作流执行（如每日汇总、巡检）
                    </div>
                  </div>
                </div>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => setCronModalOpen(true)}
                >
                  <Plus className="mr-1 h-3.5 w-3.5" />
                  新建
                </Button>
              </div>

              {/* 已有 Cron 列表 */}
              <div className="max-h-48 space-y-2 overflow-y-auto">
                {loading ? (
                  <div className="py-4 text-center text-xs text-muted-foreground">加载中...</div>
                ) : cronTriggers.length === 0 ? (
                  <div className="rounded-lg border border-dashed py-6 text-center text-xs text-muted-foreground">
                    暂无定时触发器，点击右上角「新建」配置 Cron 表达式与默认入参
                  </div>
                ) : (
                  cronTriggers.map((t) => {
                    const cfgName =
                      typeof t.config.name === "string" ? t.config.name : "定时任务";
                    const cfgCron =
                      typeof t.config.cron === "string" ? t.config.cron : "* * * * *";
                    const cfgTz =
                      typeof t.config.timezone === "string" ? t.config.timezone : "Asia/Shanghai";
                    const cfgNextRun =
                      typeof t.config.next_run_at === "string"
                        ? new Date(t.config.next_run_at).toLocaleString()
                        : null;
                    return (
                      <div
                        key={t.id}
                        className="flex items-center justify-between gap-2 rounded-lg border bg-muted/20 px-3 py-2 text-xs"
                      >
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="flex items-center gap-1.5">
                            <span className="truncate font-medium text-foreground">{cfgName}</span>
                            <Badge variant={t.enabled ? "secondary" : "destructive"}>
                              {t.enabled ? "运行中" : "已暂停"}
                            </Badge>
                          </div>
                          <div className="font-mono text-[11px] text-muted-foreground">
                            Cron: {cfgCron} ({cfgTz})
                          </div>
                          {cfgNextRun && t.enabled && (
                            <div className="text-[11px] text-muted-foreground">
                              下次触发：{cfgNextRun}
                            </div>
                          )}
                        </div>
                        <div className="flex shrink-0 items-center gap-1">
                          <Button
                            size="icon"
                            variant="ghost"
                            className="h-7 w-7"
                            title={t.enabled ? "暂停" : "启用"}
                            onClick={() => void handleToggleTrigger(t)}
                          >
                            <Power
                              className={`h-3.5 w-3.5 ${
                                t.enabled ? "text-emerald-600" : "text-muted-foreground"
                              }`}
                            />
                          </Button>
                          <Button
                            size="icon"
                            variant="ghost"
                            className="h-7 w-7 text-muted-foreground hover:text-destructive"
                            title="删除定时器"
                            onClick={() => void handleDeleteTrigger(t)}
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </Button>
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* 弹窗 1：嵌入网站（气泡脚本 / iframe 切换） */}
      <Dialog open={embedModalOpen} onOpenChange={setEmbedModalOpen}>
        <DialogContent className="sm:max-w-2xl overflow-hidden">
          <DialogHeader>
            <DialogTitle>嵌入网站</DialogTitle>
          </DialogHeader>
          <div className="min-w-0 space-y-4 text-sm">
            {/* Tab 切换：气泡脚本 vs iframe */}
            <div className="flex gap-2 border-b pb-2">
              <Button
                type="button"
                size="sm"
                variant={embedTab === "bubble" ? "default" : "ghost"}
                onClick={() => setEmbedTab("bubble")}
              >
                <MessageCircle className="mr-1.5 h-3.5 w-3.5" />
                气泡脚本（右下角悬浮）
              </Button>
              <Button
                type="button"
                size="sm"
                variant={embedTab === "iframe" ? "default" : "ghost"}
                onClick={() => setEmbedTab("iframe")}
              >
                <Code2 className="mr-1.5 h-3.5 w-3.5" />
                iframe 嵌入
              </Button>
            </div>

            {embedTab === "bubble" ? (
              <div className="space-y-2">
                <p className="text-xs text-muted-foreground">
                  将以下脚本粘贴到目标网站的 <code>&lt;head&gt;</code> 或{" "}
                  <code>&lt;body&gt;</code> 中，页面右下角会自动出现可展开的工作流对话气泡：
                </p>
                <div className="relative">
                  <pre className="max-h-60 overflow-auto rounded-lg border bg-muted/40 p-3 font-mono text-xs">
                    {bubbleScriptCode}
                  </pre>
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    className="absolute right-2 top-2 h-7 px-2 text-xs"
                    onClick={() => void handleCopy("embed-bubble", bubbleScriptCode)}
                  >
                    {copiedKey === "embed-bubble" ? "已复制" : "复制代码"}
                  </Button>
                </div>
              </div>
            ) : (
              <div className="space-y-2">
                <p className="text-xs text-muted-foreground">
                  将以下 iframe 标签嵌入到你的后台系统或门户页面任意容器中：
                </p>
                <div className="relative">
                  <pre className="max-h-60 overflow-auto rounded-lg border bg-muted/40 p-3 font-mono text-xs">
                    {iframeEmbedCode}
                  </pre>
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    className="absolute right-2 top-2 h-7 px-2 text-xs"
                    onClick={() => void handleCopy("embed-iframe", iframeEmbedCode)}
                  >
                    {copiedKey === "embed-iframe" ? "已复制" : "复制代码"}
                  </Button>
                </div>
              </div>
            )}
          </div>
        </DialogContent>
      </Dialog>

      {/* 弹窗 2：API 密钥管理 */}
      <Dialog open={apiKeyModalOpen} onOpenChange={setApiKeyModalOpen}>
        <DialogContent className="sm:max-w-xl overflow-hidden">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <KeyRound className="h-4 w-4" />
              API 密钥管理
            </DialogTitle>
          </DialogHeader>
          <div className="min-w-0 space-y-4 text-sm">
            {newlyCreatedApiKey?.webhook_secret && (
              <div className="space-y-2 rounded-lg border border-amber-300 bg-amber-50/70 p-3 text-xs">
                <div className="font-semibold text-amber-900">
                  新 API 密钥已生成（仅展示这一次，请立即复制保存）
                </div>
                <div className="flex items-center justify-between gap-2 rounded bg-white px-2.5 py-1.5 font-mono">
                  <span className="truncate">{newlyCreatedApiKey.webhook_secret}</span>
                  <Button
                    size="icon"
                    variant="ghost"
                    className="h-6 w-6 shrink-0"
                    onClick={() =>
                      void handleCopy("new-apikey", newlyCreatedApiKey.webhook_secret!)
                    }
                  >
                    {copiedKey === "new-apikey" ? (
                      <Check className="h-3.5 w-3.5 text-emerald-600" />
                    ) : (
                      <Copy className="h-3.5 w-3.5" />
                    )}
                  </Button>
                </div>
              </div>
            )}

            <div className="flex items-center justify-between">
              <span className="text-xs text-muted-foreground">
                已创建密钥（{apiKeyTriggers.length}）
              </span>
              <Button
                type="button"
                size="sm"
                disabled={creatingType === "api_key"}
                onClick={() => void handleCreateApiKey()}
              >
                <Plus className="mr-1 h-3.5 w-3.5" />
                {creatingType === "api_key" ? "生成中..." : "创建新密钥"}
              </Button>
            </div>

            <div className="max-h-60 space-y-2 overflow-y-auto">
              {apiKeyTriggers.length === 0 ? (
                <div className="rounded-md border border-dashed py-6 text-center text-xs text-muted-foreground">
                  暂无 API 密钥
                </div>
              ) : (
                apiKeyTriggers.map((k) => {
                  const preview =
                    typeof k.config.key_preview === "string"
                      ? k.config.key_preview
                      : `app-****${k.id.slice(-4)}`;
                  return (
                    <div
                      key={k.id}
                      className="flex items-center justify-between gap-2 rounded-md border px-3 py-2 text-xs"
                    >
                      <div className="min-w-0 space-y-0.5">
                        <div className="flex items-center gap-2">
                          <span className="font-mono font-medium">{preview}</span>
                          <Badge variant={k.enabled ? "secondary" : "destructive"}>
                            {k.enabled ? "启用" : "停用"}
                          </Badge>
                        </div>
                        <div className="text-[11px] text-muted-foreground">
                          创建于 {new Date(k.created_at).toLocaleString()}
                        </div>
                      </div>
                      <div className="flex shrink-0 items-center gap-1">
                        <Button
                          size="sm"
                          variant="outline"
                          className="h-7 px-2 text-xs"
                          onClick={() => void handleToggleTrigger(k)}
                        >
                          {k.enabled ? "停用" : "启用"}
                        </Button>
                        <Button
                          size="icon"
                          variant="ghost"
                          className="h-7 w-7 text-muted-foreground hover:text-destructive"
                          onClick={() => void handleDeleteTrigger(k)}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </Button>
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </div>
        </DialogContent>
      </Dialog>

      {/* 弹窗 3：API 调用文档（streaming / blocking / async 三种模式） */}
      <Dialog open={apiDocModalOpen} onOpenChange={setApiDocModalOpen}>
        <DialogContent className="sm:max-w-2xl overflow-hidden">
          <DialogHeader>
            <DialogTitle>后端服务 API 调用示例</DialogTitle>
          </DialogHeader>
          <div className="min-w-0 space-y-3 text-xs">
            {/* 模式切换 Tab：使用字面量联合类型精确对应后端 response_mode */}
            <div className="flex flex-wrap gap-2 border-b pb-2">
              <Button
                type="button"
                size="sm"
                variant={apiDocTab === "streaming" ? "default" : "ghost"}
                onClick={() => setApiDocTab("streaming")}
              >
                streaming（SSE 流式）
              </Button>
              <Button
                type="button"
                size="sm"
                variant={apiDocTab === "blocking" ? "default" : "ghost"}
                onClick={() => setApiDocTab("blocking")}
              >
                blocking（非流式同步）
              </Button>
              <Button
                type="button"
                size="sm"
                variant={apiDocTab === "async" ? "default" : "ghost"}
                onClick={() => setApiDocTab("async")}
              >
                async（异步 + 轮询/回调）
              </Button>
            </div>

            {apiDocTab === "streaming" && (
              <div className="space-y-2">
                <p className="text-muted-foreground">
                  适用于对话机器人、需要打字机效果的前端。响应为标准 Server-Sent Events（SSE）流，依次推送{" "}
                  <code>run_started</code>、<code>node_started</code>、<code>llm_chunk</code>、
                  <code>node_finished</code>、<code>run_finished</code> 等事件。
                </p>
                <div className="relative">
                  <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-all rounded-lg border bg-muted/40 p-3 font-mono text-xs">
                    {apiStreamingCurlSnippet}
                  </pre>
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    className="absolute right-2 top-2 h-7 px-2 text-xs"
                    onClick={() => void handleCopy("api-curl-streaming", apiStreamingCurlSnippet)}
                  >
                    {copiedKey === "api-curl-streaming" ? "已复制" : "复制 cURL"}
                  </Button>
                </div>
              </div>
            )}

            {apiDocTab === "blocking" && (
              <div className="space-y-2">
                <p className="text-muted-foreground">
                  适用于耗时短（&lt; 60s）的 API 集成与后端脚本调用，服务端同步等待执行完成后直接返回最终 JSON。
                  支持通过请求体 <code>idempotency_key</code> 或请求头 <code>Idempotency-Key</code> 防重复提交。
                </p>
                <div className="rounded-md border border-amber-200 bg-amber-50/70 px-3 py-2 text-[11px] text-amber-900">
                  建议仅用于 60s~120s 内跑完的工作流（单次上限 120s，超时返回 408），并在上游网关调大该路由超时；更长耗时任务请改用{" "}
                  <code>async</code> 模式。
                </div>
                <div className="relative">
                  <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-all rounded-lg border bg-muted/40 p-3 font-mono text-xs">
                    {apiBlockingCurlSnippet}
                  </pre>
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    className="absolute right-2 top-2 h-7 px-2 text-xs"
                    onClick={() => void handleCopy("api-curl-blocking", apiBlockingCurlSnippet)}
                  >
                    {copiedKey === "api-curl-blocking" ? "已复制" : "复制 cURL"}
                  </Button>
                </div>
              </div>
            )}

            {apiDocTab === "async" && (
              <div className="space-y-3">
                <p className="text-muted-foreground">
                  适用于耗时不确定或 &gt; 60s 的复杂工作流。提交后任务进入 RabbitMQ 持久化队列并立刻返回{" "}
                  <code>run_id</code>，调用方可轮询查询接口，或等待 <code>callback_url</code> Webhook 回调（带{" "}
                  <code>X-Way2ai-Signature</code> HMAC-SHA256 签名）。
                </p>
                <div className="space-y-1">
                  <div className="font-medium text-foreground">1. 异步提交任务</div>
                  <div className="relative">
                    <pre className="max-h-56 overflow-auto whitespace-pre-wrap break-all rounded-lg border bg-muted/40 p-3 font-mono text-xs">
                      {apiAsyncSubmitCurlSnippet}
                    </pre>
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      className="absolute right-2 top-2 h-7 px-2 text-xs"
                      onClick={() =>
                        void handleCopy("api-curl-async-submit", apiAsyncSubmitCurlSnippet)
                      }
                    >
                      {copiedKey === "api-curl-async-submit" ? "已复制" : "复制 cURL"}
                    </Button>
                  </div>
                </div>
                <div className="space-y-1">
                  <div className="font-medium text-foreground">2. 轮询运行状态与最终输出</div>
                  <div className="relative">
                    <pre className="max-h-32 overflow-auto whitespace-pre-wrap break-all rounded-lg border bg-muted/40 p-3 font-mono text-xs">
                      {apiAsyncPollCurlSnippet}
                    </pre>
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      className="absolute right-2 top-2 h-7 px-2 text-xs"
                      onClick={() => void handleCopy("api-curl-async-poll", apiAsyncPollCurlSnippet)}
                    >
                      {copiedKey === "api-curl-async-poll" ? "已复制" : "复制 cURL"}
                    </Button>
                  </div>
                </div>
              </div>
            )}
          </div>
        </DialogContent>
      </Dialog>

      {/* 弹窗 4：新建定时器（Cron） */}
      <Dialog open={cronModalOpen} onOpenChange={setCronModalOpen}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>新建定时器（Cron）</DialogTitle>
          </DialogHeader>
          <div className="space-y-4 text-sm">
            <div className="space-y-1.5">
              <Label>任务名称</Label>
              <Input
                value={cronName}
                onChange={(e) => setCronName(e.target.value)}
                placeholder="例如：每日早报汇总"
              />
            </div>

            <div className="space-y-1.5">
              <Label>Cron 表达式（分 时 日 月 周）</Label>
              <Input
                value={cronExpr}
                onChange={(e) => setCronExpr(e.target.value)}
                placeholder="0 9 * * *"
                className="font-mono"
              />
              <div className="flex flex-wrap gap-1.5 pt-1">
                {CRON_PRESETS.map((p) => (
                  <button
                    key={p.expr}
                    type="button"
                    onClick={() => setCronExpr(p.expr)}
                    className="rounded border bg-muted/50 px-2 py-0.5 text-[11px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                  >
                    {p.label} ({p.expr})
                  </button>
                ))}
              </div>
            </div>

            <div className="space-y-1.5">
              <Label>默认入参（JSON 对象）</Label>
              <Textarea
                rows={4}
                value={cronInputsJson}
                onChange={(e) => setCronInputsJson(e.target.value)}
                className="font-mono text-xs"
              />
            </div>

            <div className="flex justify-end gap-2">
              <Button type="button" variant="outline" onClick={() => setCronModalOpen(false)}>
                取消
              </Button>
              <Button
                type="button"
                disabled={creatingType === "cron"}
                onClick={() => void handleCreateCron()}
              >
                {creatingType === "cron" ? "创建中..." : "保存定时器"}
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
