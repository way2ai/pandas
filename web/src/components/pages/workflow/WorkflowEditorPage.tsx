/**
 * 工作流工作台主页面（参考 Dify 左侧导航与路径式路由）：
 * - 路由结构：
 *   /workflows/:id/workflow   -> 编排
 *   /workflows/:id/access     -> 访问入口
 *   /workflows/:id/logs       -> 日志
 *   /workflows/:id/monitoring -> 监测
 *   /workflows/:id/web        -> Web 应用独立入口
 * - 高度由父级 .app-layout--fullscreen（100vh）严格分配剩余空间，避免与顶部 Header 发生重叠。
 */
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { ApiError } from "@/services/request";
import { workflowApi } from "@/services/workflowApi";
import { useWorkflowEditorStore } from "@/stores/workflowEditorStore";
import { useWorkflowRunStore } from "@/stores/workflowRunStore";
import type { WorkflowNodeType } from "@/types/workflow";
import { Background, Controls, MiniMap, ReactFlow } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  Braces,
  CheckCircle,
  ChevronLeft,
  FileText,
  Gauge,
  LayoutGrid,
  LayoutTemplate,
  Play,
  Rocket,
  Save,
  Sparkles,
  Workflow,
} from "lucide-react";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { useNavigate, useParams } from "react-router";
import { workflowNodeTypes } from "./nodes/WorkflowNodes";
import { ConversationVariablesPanel } from "./nodes/panels/ConversationVariablesPanel";
import { DebugRunPanel } from "./nodes/panels/DebugRunPanel";
import { NodeConfigPanel } from "./nodes/panels/NodeConfigPanel";
import { WorkflowAccessView } from "./views/WorkflowAccessView";
import { WorkflowLogsView } from "./views/WorkflowLogsView";
import { WorkflowMonitoringView } from "./views/WorkflowMonitoringView";
import { WorkflowWebAppView } from "./views/WorkflowWebAppView";

type StudioSection = "workflow" | "access" | "logs" | "monitoring";

const STUDIO_NAV_ITEMS: { key: StudioSection; label: string; icon: ReactNode }[] = [
  { key: "workflow", label: "编排", icon: <LayoutTemplate className="h-4 w-4" /> },
  { key: "access", label: "访问入口", icon: <Sparkles className="h-4 w-4" /> },
  { key: "logs", label: "日志", icon: <FileText className="h-4 w-4" /> },
  { key: "monitoring", label: "监测", icon: <Gauge className="h-4 w-4" /> },
];

const PALETTE: { type: WorkflowNodeType; label: string }[] = [
  { type: "start", label: "开始" },
  { type: "llm", label: "大模型 LLM" },
  { type: "condition", label: "条件分支" },
  { type: "http", label: "HTTP 请求" },
  { type: "human", label: "人工审批" },
  { type: "end", label: "结束" },
];

function parseSection(raw: string | undefined): StudioSection {
  if (raw === "access" || raw === "logs" || raw === "monitoring") {
    return raw;
  }
  return "workflow";
}

export default function WorkflowEditorPage() {
  // useParams 读取 URL 里的 :id 和 :section（对应 /workflows/:id/:section）
  const { id, section } = useParams<{ id: string; section?: string }>();
  const navigate = useNavigate();
  const activeSection = parseSection(section);
  const isWebEntryMode = section === "web";

  const {
    name,
    draftVersion,
    nodes,
    edges,
    conversationVariables,
    isDirty,
    validationErrors,
    initWorkflow,
    onNodesChange,
    onEdgesChange,
    onConnect,
    selectNode,
    addNode,
    setValidationErrors,
    markSaved,
    autoLayout,
    toDSL,
  } = useWorkflowEditorStore();

  const resetRun = useWorkflowRunStore((s) => s.reset);
  // 订阅各节点运行态，用于驱动画布连线的虚线流动动画
  const nodeStates = useWorkflowRunStore((s) => s.nodeStates);
  const [notice, setNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [showDebug, setShowDebug] = useState(false);
  const [showConvVars, setShowConvVars] = useState(false);
  // 乐观锁 409 冲突弹窗状态：记录触发冲突的操作类型（save / publish）与后端提示文案
  const [conflict, setConflict] = useState<{
    action: "save" | "publish";
    message: string;
  } | null>(null);

  /** 关闭调试抽屉并清空画布上的运行态高亮与耗时徽章 */
  const closeDebug = () => {
    setShowDebug(false);
    resetRun();
  };

  // useMemo 派生带动画状态的边列表：不污染编辑态 edges，只在运行态变化时重新计算
  const displayEdges = useMemo(
    () =>
      edges.map((e) => ({
        ...e,
        animated:
          nodeStates[e.source]?.status === "running" || nodeStates[e.target]?.status === "running",
      })),
    [edges, nodeStates],
  );

  // 进入页面时从后端拉取工作流详情（含完整 draft_graph 与乐观锁 draft_version）
  useEffect(() => {
    if (!id) return;
    resetRun();
    workflowApi.getWorkflow(id).then((wf) => {
      initWorkflow(wf.id, wf.name, wf.description, wf.draft_graph, wf.draft_version);
    });
  }, [id, initWorkflow, resetRun]);

  /** 切换左侧导航菜单，跳转到对应路径式 URL（如 /workflows/:id/workflow） */
  const handleSelectSection = (nextSection: StudioSection) => {
    if (!id) return;
    navigate(`/workflows/${id}/${nextSection}`);
  };

  /**
   * 提交当前画布草稿到后端 PostgreSQL（默认开启乐观锁 CAS 校验）。
   *
   * 参数:
   *   force: 是否跳过版本比对强制覆盖（仅在用户于 409 冲突弹窗确认“强制覆盖”时传 true）
   *
   * 返回:
   *   更新后的工作流详情（调用方无需重复调用 markSaved）
   */
  const saveDraft = async (force = false) => {
    if (!id) throw new Error("缺少工作流 ID");
    const updated = await workflowApi.updateWorkflow(id, {
      draft_graph: toDSL(),
      // 正常保存传入本地 draftVersion 触发后端 CAS 校验；强制覆盖时传 undefined 跳过比对
      expected_version: force ? undefined : (draftVersion ?? undefined),
    });
    // 用后端返回的最新 draft_version 推进本地版本号，避免下一次保存用旧版本号误报 409
    markSaved(updated.draft_version);
    return updated;
  };

  /**
   * 保存画布草稿；若触发后端 409 乐观锁冲突则弹出冲突解决弹窗。
   */
  const handleSave = async () => {
    if (!id) return;
    setSaving(true);
    try {
      await saveDraft(false);
      setNotice("保存成功");
    } catch (err) {
      // instanceof ApiError 是 TS 类型守卫：收窄后可安全读取 err.code
      if (err instanceof ApiError && err.code === 409) {
        setConflict({ action: "save", message: err.message });
      } else {
        setNotice(err instanceof Error ? err.message : "保存失败");
      }
    } finally {
      setSaving(false);
    }
  };

  // 调用后端 POST /validate 做静态校验，并将错误写入 Store（画布对应节点自动亮红框！）
  const handleValidate = async () => {
    if (!id) return;
    const res = await workflowApi.validateWorkflow(id, toDSL());
    setValidationErrors(res.errors);
    setNotice(res.valid ? "校验通过！" : `发现 ${res.errors.length} 处问题`);
  };

  /**
   * 先以乐观锁保存当前草稿，再冻结发布不可变版本（v1, v2, ...）；
   * 若草稿保存阶段命中 409 冲突，则中断发布并弹出冲突解决弹窗。
   */
  const handlePublish = async () => {
    if (!id) return;
    setSaving(true);
    try {
      await saveDraft(false);
      const ver = await workflowApi.publishWorkflow(id);
      setNotice(`发布成功：v${ver.version}`);
    } catch (err) {
      if (err instanceof ApiError && err.code === 409) {
        setConflict({ action: "publish", message: err.message });
      } else {
        setNotice(err instanceof Error ? err.message : "发布失败");
      }
    } finally {
      setSaving(false);
    }
  };

  /**
   * 冲突解决策略 1：放弃本地未保存改动，从后端重新拉取最新画布草稿与版本号。
   */
  const handleReloadLatest = async () => {
    if (!id) return;
    setSaving(true);
    try {
      const latest = await workflowApi.getWorkflow(id);
      initWorkflow(
        latest.id,
        latest.name,
        latest.description,
        latest.draft_graph,
        latest.draft_version,
      );
      setConflict(null);
      setNotice(`已加载最新版本（草稿 v${latest.draft_version}）`);
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "重新加载失败");
    } finally {
      setSaving(false);
    }
  };

  /**
   * 冲突解决策略 2：以当前画布强行覆盖后端草稿（不传 expected_version），
   * 若冲突源于“发布”操作，则在覆盖保存成功后继续完成发布闭环。
   */
  const handleForceOverwrite = async () => {
    if (!id || !conflict) return;
    const pendingAction = conflict.action;
    setSaving(true);
    try {
      await saveDraft(true);
      setConflict(null);
      if (pendingAction === "publish") {
        const ver = await workflowApi.publishWorkflow(id);
        setNotice(`已覆盖草稿并发布成功：v${ver.version}`);
      } else {
        setNotice("已强制覆盖保存");
      }
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "强制覆盖失败");
    } finally {
      setSaving(false);
    }
  };

  // 当通过 Web 入口 URL（/workflows/:id/web）打开时，直接渲染独立的 Web 应用运行页
  if (isWebEntryMode && id) {
    return <WorkflowWebAppView workflowId={id} />;
  }

  return (
    <div className="flex min-h-0 flex-1 overflow-hidden bg-background">
      {/* 左侧 Dify 风格工作台导航栏 */}
      <aside className="flex w-52 shrink-0 flex-col border-r bg-background">
        {/* 顶部返回工作室入口 */}
        <div className="flex items-center justify-between px-3 py-2.5">
          <button
            type="button"
            onClick={() => navigate("/workflows")}
            className="inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-xs font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <ChevronLeft className="h-3.5 w-3.5" />
            <span>工作室</span>
          </button>
        </div>

        {/* 工作流应用名片 */}
        <div className="mx-3 mb-3 flex items-center gap-2.5 rounded-lg border bg-muted/20 p-2.5">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-blue-600/10 text-blue-600">
            <Workflow className="h-4 w-4" />
          </div>
          <div className="min-w-0 flex-1">
            <div className="truncate text-xs font-semibold text-foreground">
              {name || "加载中..."}
            </div>
            <div className="mt-0.5 flex items-center gap-1.5">
              <span className="text-[10px] font-medium uppercase tracking-wider text-muted-foreground">
                WORKFLOW
              </span>
              {draftVersion !== null && (
                <span className="text-[10px] text-muted-foreground">v{draftVersion}</span>
              )}
              {isDirty && (
                <Badge variant="secondary" className="h-4 px-1 text-[10px]">
                  未保存
                </Badge>
              )}
            </div>
          </div>
        </div>

        {/* 左侧主菜单：编排 / 访问入口 / 日志 / 监测 */}
        <nav className="flex-1 space-y-1 px-2.5">
          {STUDIO_NAV_ITEMS.map((item) => {
            const isActive = activeSection === item.key;
            return (
              <button
                key={item.key}
                type="button"
                onClick={() => handleSelectSection(item.key)}
                className={`flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs transition-colors ${
                  isActive
                    ? "bg-blue-50 font-medium text-blue-600"
                    : "text-muted-foreground hover:bg-muted/60 hover:text-foreground"
                }`}
              >
                {item.icon}
                <span>{item.label}</span>
              </button>
            );
          })}
        </nav>
      </aside>

      {/* 右侧主内容区：按菜单动态切换 */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        {activeSection === "workflow" && (
          <>
            {/* 编排页顶部操作工具栏 */}
            <div className="flex items-center justify-between border-b bg-background px-4 py-2">
              <div className="flex items-center gap-2.5">
                <span className="text-sm font-semibold">编排</span>
                {notice && <span className="text-xs text-muted-foreground">{notice}</span>}
              </div>
              <div className="flex items-center gap-2">
                <Button
                  variant={showConvVars ? "default" : "outline"}
                  size="sm"
                  onClick={() => {
                    selectNode(null);
                    if (showDebug) closeDebug();
                    setShowConvVars((v) => !v);
                  }}
                >
                  <Braces className="mr-1 h-4 w-4" />
                  会话变量
                  {conversationVariables.length > 0 && (
                    <Badge variant="secondary" className="ml-1.5 h-4 px-1 text-[10px]">
                      {conversationVariables.length}
                    </Badge>
                  )}
                </Button>
                <Button variant="outline" size="sm" onClick={() => void autoLayout()}>
                  <LayoutGrid className="mr-1 h-4 w-4" />
                  一键布局
                </Button>
                <Button variant="outline" size="sm" onClick={() => void handleValidate()}>
                  <CheckCircle className="mr-1 h-4 w-4" />
                  校验
                </Button>
                <Button size="sm" disabled={saving} onClick={() => void handleSave()}>
                  <Save className="mr-1 h-4 w-4" />
                  {saving ? "保存中..." : "保存"}
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={saving}
                  onClick={() => void handlePublish()}
                >
                  <Rocket className="mr-1 h-4 w-4" />
                  发布
                </Button>
                <Button
                  variant={showDebug ? "default" : "secondary"}
                  size="sm"
                  onClick={() => {
                    // 切换调试抽屉：关闭时清空画布执行链路高亮；打开时收起节点配置与会话变量面板
                    if (showDebug) {
                      closeDebug();
                    } else {
                      selectNode(null);
                      setShowConvVars(false);
                      setShowDebug(true);
                    }
                  }}
                >
                  <Play className="mr-1 h-4 w-4" />
                  调试运行
                </Button>
              </div>
            </div>

            {/* 校验报错横幅：点击错误条可直接定位选中对应节点！ */}
            {validationErrors.length > 0 && (
              <div className="flex flex-wrap gap-2 border-b bg-red-50 px-4 py-2 text-xs text-red-700">
                {validationErrors.map((e, i) => (
                  <button
                    key={i}
                    type="button"
                    className="rounded border border-red-200 bg-white px-2 py-0.5 hover:bg-red-100"
                    onClick={() => e.node_id && selectNode(e.node_id)}
                  >
                    {e.node_id ? `[${e.node_id}] ` : ""}
                    {e.message}
                  </button>
                ))}
              </div>
            )}

            {/* 编排主体：节点组件栏 + React Flow 画布 + 右侧配置/调试抽屉 */}
            <div className="flex flex-1 overflow-hidden">
              <div className="w-40 shrink-0 space-y-2 border-r bg-muted/20 p-3">
                <div className="text-xs font-medium text-muted-foreground">添加节点</div>
                {PALETTE.map((item) => (
                  <Button
                    key={item.type}
                    variant="outline"
                    size="sm"
                    className="w-full justify-start text-xs"
                    onClick={() => addNode(item.type)}
                  >
                    + {item.label}
                  </Button>
                ))}
              </div>

              <div className="flex-1">
                <ReactFlow
                  nodes={nodes}
                  edges={displayEdges}
                  nodeTypes={workflowNodeTypes}
                  onNodesChange={onNodesChange}
                  onEdgesChange={onEdgesChange}
                  onConnect={onConnect}
                  onNodeClick={(_, node) => {
                    if (showDebug) closeDebug();
                    setShowConvVars(false);
                    selectNode(node.id);
                  }}
                  onPaneClick={() => selectNode(null)}
                  fitView
                >
                  <Background />
                  <Controls />
                  <MiniMap />
                </ReactFlow>
              </div>

              {showDebug ? (
                <DebugRunPanel onClose={closeDebug} />
              ) : showConvVars ? (
                <ConversationVariablesPanel onClose={() => setShowConvVars(false)} />
              ) : (
                <NodeConfigPanel />
              )}
            </div>
          </>
        )}

        {activeSection === "access" && id && (
          <WorkflowAccessView workflowId={id} workflowName={name} />
        )}

        {activeSection === "logs" && id && <WorkflowLogsView workflowId={id} />}

        {activeSection === "monitoring" && id && <WorkflowMonitoringView workflowId={id} />}
      </div>

      {/* 乐观锁 409 版本冲突解决弹窗：防止多人协作或多窗口编辑静默覆盖他人改动 */}
      <Dialog open={conflict !== null} onOpenChange={(open) => !open && setConflict(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>检测到画布版本冲突</DialogTitle>
            <DialogDescription>
              {conflict?.message ||
                "画布草稿已被其他窗口或协作者修改。为防止覆盖他人改动，本次提交已拦截。"}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="outline"
              disabled={saving}
              onClick={() => void handleReloadLatest()}
            >
              重新加载最新版本
            </Button>
            <Button
              variant="destructive"
              disabled={saving}
              onClick={() => void handleForceOverwrite()}
            >
              {conflict?.action === "publish" ? "强制覆盖并发布" : "强制覆盖为当前画布"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
