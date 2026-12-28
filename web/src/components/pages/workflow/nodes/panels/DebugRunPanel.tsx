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
import type { StartNodeConfig } from "@/types/workflow";
import { Play, RotateCcw, Square, X } from "lucide-react";
import { useRef, useState } from "react";

interface DebugRunPanelProps {
  onClose: () => void;
}

export function DebugRunPanel({ onClose }: DebugRunPanelProps) {
  const { workflowId, nodes, conversationVariables, toDSL, setValidationErrors } =
    useWorkflowEditorStore();
  const {
    runId,
    status,
    nodeStates,
    llmStreams,
    pendingInterrupt,
    finalOutputs,
    totalSteps,
    totalTokensIn,
    totalTokensOut,
    durationMs,
    error,
    startRun,
    resumeRun,
    reset,
    handleSSEEvent,
  } = useWorkflowRunStore();

  // 从画布里的 start 节点读出声明的入参列表，动态渲染输入框
  const startNode = nodes.find((n) => n.type === "start");
  const startVars = (
    (startNode?.data.config as unknown as StartNodeConfig)?.variables ?? []
  ).filter((v) => v.name.trim());

  // 保存用户填写的调试入参、会话 ID 与会话变量（全部先按字符串收集，运行时按变量类型转换）
  const [rawInputs, setRawInputs] = useState<Record<string, string>>({});
  const [sessionId, setSessionId] = useState("");
  const [rawConvVars, setRawConvVars] = useState<Record<string, string>>({});
  const [approvalComment, setApprovalComment] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);
  // useRef 保存当前 SSE 请求的取消控制器，不触发重渲染
  const abortRef = useRef<AbortController | null>(null);

  // 点击“开始运行”
  const handleRun = async () => {
    if (!workflowId) return;
    setLocalError(null);

    // 按 start 节点声明的 type 把字符串转成 number / boolean
    const inputs: Record<string, unknown> = {};
    for (const v of startVars) {
      const raw = rawInputs[v.name] ?? "";
      if (v.type === "number") inputs[v.name] = raw === "" ? null : Number(raw);
      else if (v.type === "boolean") inputs[v.name] = raw === "true";
      else inputs[v.name] = raw;
    }

    // 先跑一次静态校验：不通过时直接标红画布对应节点并拦截运行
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

    // 整理本次调试传入的会话变量（留空则沿用会话内已持久化值或默认值）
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

    const controller = new AbortController();
    abortRef.current = controller;
    startRun();

    try {
      await streamRunWorkflow(
        workflowId,
        {
          mode: "debug",
          inputs,
          session_id: sessionId.trim() || undefined,
          conversation_variables: Object.keys(convPayload).length > 0 ? convPayload : undefined,
          draft_graph: dsl as unknown as Record<string, unknown>,
        },
        handleSSEEvent,
        controller.signal,
      );
    } catch (err) {
      // 用户主动点停止触发的 AbortError 属于正常中断，不报红
      if (err instanceof DOMException && err.name === "AbortError") return;
      const msg = err instanceof Error ? err.message : "运行异常";
      setLocalError(msg);
      // 同步把 RunStore 状态从 running 切回 failed，避免按钮永远卡在“停止运行”
      handleSSEEvent({
        event: "run_failed",
        data: { run_id: "", error: msg, failed_node_id: null },
      });
    } finally {
      abortRef.current = null;
    }
  };

  // 点击“停止运行”：立刻掐断 SSE，并调用后端 /cancel 释放并发槽位与重置状态
  const handleStop = () => {
    abortRef.current?.abort();
    if (workflowId && runId) {
      void workflowApi.cancelRun(workflowId, runId).catch(() => {});
    }
    reset();
  };

  // 从失败节点断点续跑（不重复执行上游已成功节点）
  const handleRetry = async () => {
    if (!workflowId || !runId) return;
    setLocalError(null);
    const controller = new AbortController();
    abortRef.current = controller;
    resumeRun();

    try {
      await streamRetryWorkflow(
        workflowId,
        runId,
        toDSL() as unknown as Record<string, unknown>,
        handleSSEEvent,
        controller.signal,
      );
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") return;
      const msg = err instanceof Error ? err.message : "断点重试失败";
      setLocalError(msg);
      handleSSEEvent({
        event: "run_failed",
        data: { run_id: runId, error: msg, failed_node_id: null },
      });
    } finally {
      abortRef.current = null;
    }
  };

  // 提交人工审批决策（同意 / 拒绝），从 PostgreSQL Checkpointer 断点恢复执行
  const handleResume = async (approved: boolean) => {
    if (!workflowId || !runId) return;
    setLocalError(null);
    const controller = new AbortController();
    abortRef.current = controller;
    resumeRun();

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
        handleSSEEvent,
        controller.signal,
      );
      setApprovalComment("");
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") return;
      const msg = err instanceof Error ? err.message : "恢复执行失败";
      setLocalError(msg);
      handleSSEEvent({
        event: "run_failed",
        data: { run_id: runId, error: msg, failed_node_id: null },
      });
    } finally {
      abortRef.current = null;
    }
  };

  return (
    <aside className="flex w-96 shrink-0 flex-col border-l bg-background">
      {/* 头部 */}
      <div className="flex items-center justify-between border-b px-4 py-3">
        <div className="flex items-center gap-2">
          <span className="text-sm font-semibold">调试运行</span>
          <Badge variant={status === "failed" ? "destructive" : "secondary"}>{status}</Badge>
        </div>
        <Button variant="ghost" size="icon" className="h-7 w-7" onClick={onClose}>
          <X className="h-4 w-4" />
        </Button>
      </div>

      {/* 主体滚动区 */}
      <div className="flex-1 space-y-4 overflow-y-auto p-4 text-sm">
        {/* 1. 动态入参表单 */}
        <div className="space-y-2">
          <Label className="text-xs text-muted-foreground">运行入参（来自开始节点）</Label>
          {startVars.length === 0 ? (
            <div className="text-xs text-muted-foreground">当前工作流无需入参，可直接运行</div>
          ) : (
            startVars.map((v) => (
              <div key={v.name} className="space-y-1">
                <Label className="text-xs">
                  {v.name} ({v.type}){v.required ? " *" : ""}
                </Label>
                <Input
                  placeholder={`输入 ${v.name}`}
                  value={rawInputs[v.name] ?? ""}
                  onChange={(e) => setRawInputs((prev) => ({ ...prev, [v.name]: e.target.value }))}
                />
              </div>
            ))
          )}

          {/* 会话 ID 与自定义会话变量调试区 */}
          <div className="space-y-2 rounded-lg border bg-muted/20 p-2.5">
            <div className="space-y-1">
              <Label className="text-[11px] text-muted-foreground">
                会话 ID（session_id，可选，同会话内持久化会话变量）
              </Label>
              <Input
                placeholder="例如：debug_sess_001"
                value={sessionId}
                onChange={(e) => setSessionId(e.target.value)}
                className="h-8 font-mono text-xs"
              />
            </div>

            {conversationVariables.length > 0 && (
              <div className="space-y-1.5 border-t pt-2">
                <Label className="text-[11px] text-muted-foreground">
                  会话变量（conversation.*，留空沿用上次值或默认值）
                </Label>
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
                      className="h-8 text-xs"
                    />
                  </div>
                ))}
              </div>
            )}
          </div>

          {status === "running" ? (
            <Button variant="destructive" size="sm" className="w-full" onClick={handleStop}>
              <Square className="mr-1 h-3.5 w-3.5" />
              停止运行
            </Button>
          ) : (
            <Button size="sm" className="w-full" onClick={() => void handleRun()}>
              <Play className="mr-1 h-3.5 w-3.5" />
              开始运行
            </Button>
          )}
        </div>

        {/* 2. 错误提示 + 断点重试按钮 */}
        {(localError || error) && (
          <div className="space-y-2 rounded-md border border-red-200 bg-red-50 p-2.5 text-xs text-red-700">
            <div>{localError || error}</div>
            {status === "failed" && runId && (
              <Button
                size="sm"
                variant="outline"
                className="h-7 w-full border-red-300 bg-white text-red-700 hover:bg-red-100"
                onClick={() => void handleRetry()}
              >
                <RotateCcw className="mr-1 h-3.5 w-3.5" />
                从失败节点断点重试
              </Button>
            )}
          </div>
        )}

        {/* 2.5 人工介入审批卡片（收到 human_interrupt 事件时弹出） */}
        {status === "waiting_human" && pendingInterrupt && (
          <div className="space-y-2.5 rounded-lg border border-amber-300 bg-amber-50/70 p-3">
            <div className="text-sm font-semibold text-amber-900">
              {pendingInterrupt.title || "等待人工审批"}
            </div>
            <div className="whitespace-pre-wrap text-xs text-amber-800">
              {pendingInterrupt.prompt}
            </div>
            <Input
              placeholder="填写审批备注（可选）"
              value={approvalComment}
              onChange={(e) => setApprovalComment(e.target.value)}
            />
            <div className="flex gap-2">
              <Button size="sm" className="flex-1" onClick={() => void handleResume(true)}>
                同意并继续
              </Button>
              <Button
                size="sm"
                variant="destructive"
                className="flex-1"
                onClick={() => void handleResume(false)}
              >
                拒绝并继续
              </Button>
            </div>
          </div>
        )}

        {/* 3. LLM 打字机双流展示（reasoning 思考过程 + text 正文） */}
        {Object.entries(llmStreams).map(([nodeId, buf]) => (
          <div key={nodeId} className="space-y-1.5 rounded-md border p-3">
            <div className="font-mono text-xs text-muted-foreground">LLM 流 · {nodeId}</div>
            {buf.reasoning && (
              <div className="whitespace-pre-wrap rounded bg-muted/60 p-2 text-xs italic text-muted-foreground">
                {buf.reasoning}
              </div>
            )}
            {buf.text && <div className="whitespace-pre-wrap text-sm">{buf.text}</div>}
          </div>
        ))}

        {/* 4. 节点运行进度日志 */}
        {Object.keys(nodeStates).length > 0 && (
          <div className="space-y-1.5">
            <div className="text-xs font-medium text-muted-foreground">节点执行轨迹</div>
            {Object.entries(nodeStates).map(([nodeId, st]) => (
              <div
                key={nodeId}
                className="flex items-center justify-between rounded border px-2.5 py-1.5 text-xs"
              >
                <span className="font-mono">{nodeId}</span>
                <span>
                  {st.status} {st.durationMs !== undefined ? `· ${st.durationMs}ms` : ""}
                </span>
              </div>
            ))}
          </div>
        )}

        {/* 5. 最终输出与总消耗汇总 */}
        {finalOutputs && (
          <div className="space-y-1.5">
            <div className="text-xs font-medium text-muted-foreground">
              最终输出（{totalSteps} 步 · {totalTokensIn + totalTokensOut} tokens ·{" "}
              {durationMs ?? 0}ms）
            </div>
            <pre className="overflow-x-auto rounded-md bg-muted p-2.5 text-xs">
              {JSON.stringify(finalOutputs, null, 2)}
            </pre>
          </div>
        )}
      </div>
    </aside>
  );
}
