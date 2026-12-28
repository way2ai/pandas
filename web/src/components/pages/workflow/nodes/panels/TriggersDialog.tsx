import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { workflowApi } from "@/services/workflowApi";
import type { WorkflowTriggerCreatedResult, WorkflowTriggerItem } from "@/types/workflow";
import { Check, Copy, Plus, Power, Trash2, Webhook } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

interface TriggersDialogProps {
  workflowId: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

/**
 * 外部触发器管理弹窗（Phase 3）：
 * - 查看当前工作流的触发器列表
 * - 一键创建 Webhook 触发器并展示一次性明文 Secret 与可直接复制的 curl 命令
 */
export function TriggersDialog({ workflowId, open, onOpenChange }: TriggersDialogProps) {
  const [triggers, setTriggers] = useState<WorkflowTriggerItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [newlyCreated, setNewlyCreated] = useState<WorkflowTriggerCreatedResult | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadTriggers = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await workflowApi.listTriggers(workflowId);
      setTriggers(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载触发器失败");
    } finally {
      setLoading(false);
    }
  }, [workflowId]);

  useEffect(() => {
    if (open) {
      setNewlyCreated(null);
      void loadTriggers();
    }
  }, [open, loadTriggers]);

  const handleCreateWebhook = async () => {
    setCreating(true);
    setError(null);
    try {
      const created = await workflowApi.createTrigger(workflowId, {
        trigger_type: "webhook",
        enabled: true,
        config: {},
      });
      setNewlyCreated(created);
      await loadTriggers();
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建触发器失败");
    } finally {
      setCreating(false);
    }
  };

  const handleCopy = async (key: string, text: string) => {
    await navigator.clipboard.writeText(text);
    setCopiedKey(key);
    setTimeout(() => setCopiedKey(null), 1500);
  };

  // 切换触发器启用 / 停用状态
  const handleToggleEnabled = async (trigger: WorkflowTriggerItem) => {
    setError(null);
    try {
      const updated = await workflowApi.updateTrigger(workflowId, trigger.id, !trigger.enabled);
      setTriggers((prev) => prev.map((t) => (t.id === trigger.id ? updated : t)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "更新触发器状态失败");
    }
  };

  // 删除触发器（若正好是刚新建的，也同步收起一次性密钥卡片）
  const handleDeleteTrigger = async (trigger: WorkflowTriggerItem) => {
    if (!window.confirm("确定要删除这个触发器吗？删除后外部 Webhook 调用将立即失效。")) return;
    setError(null);
    try {
      await workflowApi.deleteTrigger(workflowId, trigger.id);
      setTriggers((prev) => prev.filter((t) => t.id !== trigger.id));
      if (newlyCreated?.id === trigger.id) setNewlyCreated(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除触发器失败");
    }
  };

  const fullWebhookUrl = newlyCreated?.webhook_url
    ? `${window.location.origin}${newlyCreated.webhook_url}`
    : "";

  const curlSnippet =
    newlyCreated && fullWebhookUrl
      ? `curl -X POST "${fullWebhookUrl}" \\\n  -H "Content-Type: application/json" \\\n  -H "X-Webhook-Secret: ${newlyCreated.webhook_secret}" \\\n  -d '{"query": "hello"}'`
      : "";

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {/* sm:max-w-2xl 覆盖 shadcn Dialog 默认的 sm:max-w-sm，overflow-hidden 防止内容撑破圆角边框 */}
      <DialogContent className="sm:max-w-2xl overflow-hidden">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Webhook className="h-4 w-4" />
            外部触发器管理
          </DialogTitle>
        </DialogHeader>

        {/* min-w-0 是 CSS Grid/Flex 关键属性：允许内部 <pre> 和长 URL 收缩换行/横向滚动而不撑破弹窗 */}
        <div className="min-w-0 space-y-4 text-sm">
          {error && (
            <div className="rounded-md border border-red-200 bg-red-50 p-2.5 text-xs text-red-700">
              {error}
            </div>
          )}

          {/* 新建 Webhook 后的一次性密钥与 curl 提示卡片 */}
          {newlyCreated && newlyCreated.webhook_secret && (
            <div className="space-y-2.5 rounded-lg border border-amber-300 bg-amber-50/70 p-3 text-xs">
              <div className="font-semibold text-amber-900">
                Webhook 已创建（密钥仅展示这一次，请妥善保存）
              </div>
              <div className="space-y-1">
                <div className="text-amber-800">触发 URL：</div>
                <div className="flex items-center justify-between gap-2 rounded bg-white px-2 py-1 font-mono">
                  <span className="truncate">{fullWebhookUrl}</span>
                  <Button
                    size="icon"
                    variant="ghost"
                    className="h-6 w-6 shrink-0"
                    onClick={() => void handleCopy("url", fullWebhookUrl)}
                  >
                    {copiedKey === "url" ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                  </Button>
                </div>
              </div>
              <div className="space-y-1">
                <div className="text-amber-800">X-Webhook-Secret：</div>
                <div className="flex items-center justify-between gap-2 rounded bg-white px-2 py-1 font-mono">
                  <span className="truncate">{newlyCreated.webhook_secret}</span>
                  <Button
                    size="icon"
                    variant="ghost"
                    className="h-6 w-6 shrink-0"
                    onClick={() => void handleCopy("sec", newlyCreated.webhook_secret!)}
                  >
                    {copiedKey === "sec" ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                  </Button>
                </div>
              </div>
              <div className="space-y-1">
                <div className="flex items-center justify-between text-amber-800">
                  <span>测试命令（curl）：</span>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="h-6 px-2 text-xs"
                    onClick={() => void handleCopy("curl", curlSnippet)}
                  >
                    {copiedKey === "curl" ? "已复制" : "复制 curl"}
                  </Button>
                </div>
                <pre className="max-w-full overflow-x-auto whitespace-pre-wrap break-all rounded bg-white p-2 font-mono text-[11px]">
                  {curlSnippet}
                </pre>
              </div>
            </div>
          )}

          {/* 顶部操作按钮 */}
          <div className="flex items-center justify-between">
            <span className="text-xs text-muted-foreground">
              已配置触发器（{triggers.length}）
            </span>
            <Button size="sm" disabled={creating} onClick={() => void handleCreateWebhook()}>
              <Plus className="mr-1 h-3.5 w-3.5" />
              {creating ? "创建中..." : "新建 Webhook 触发器"}
            </Button>
          </div>

          {/* 触发器列表 */}
          <div className="max-h-60 space-y-2 overflow-y-auto">
            {loading ? (
              <div className="py-8 text-center text-xs text-muted-foreground">加载中...</div>
            ) : triggers.length === 0 ? (
              <div className="rounded-md border border-dashed py-8 text-center text-xs text-muted-foreground">
                暂无外部触发器，点击右上角创建 Webhook 即可从外部系统异步触发工作流
              </div>
            ) : (
              triggers.map((t) => {
                const hookUrl = `${window.location.origin}/api/hooks/workflows/${t.id}`;
                return (
                  <div
                    key={t.id}
                    className="flex items-center justify-between gap-2 rounded-md border p-2.5 text-xs"
                  >
                    <div className="min-w-0 space-y-1">
                      <div className="flex items-center gap-2">
                        <Badge variant="outline">{t.trigger_type}</Badge>
                        <Badge variant={t.enabled ? "secondary" : "destructive"}>
                          {t.enabled ? "已启用" : "已停用"}
                        </Badge>
                      </div>
                      <div className="truncate font-mono text-[11px] text-muted-foreground">
                        {hookUrl}
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-1">
                      <Button
                        size="icon"
                        variant="ghost"
                        title="复制 Webhook URL"
                        className="h-7 w-7"
                        onClick={() => void handleCopy(t.id, hookUrl)}
                      >
                        {copiedKey === t.id ? (
                          <Check className="h-3.5 w-3.5 text-emerald-600" />
                        ) : (
                          <Copy className="h-3.5 w-3.5" />
                        )}
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-7 px-2 text-xs"
                        onClick={() => void handleToggleEnabled(t)}
                      >
                        <Power className="mr-1 h-3 w-3" />
                        {t.enabled ? "停用" : "启用"}
                      </Button>
                      <Button
                        size="icon"
                        variant="ghost"
                        title="删除触发器"
                        className="h-7 w-7 text-muted-foreground hover:text-destructive"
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
      </DialogContent>
    </Dialog>
  );
}
