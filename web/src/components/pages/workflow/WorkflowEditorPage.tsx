import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { workflowApi } from "@/services/workflowApi";
import { useWorkflowEditorStore } from "@/stores/workflowEditorStore";
import { useWorkflowRunStore } from "@/stores/workflowRunStore";
import type { WorkflowNodeType } from "@/types/workflow";
import { Background, Controls, MiniMap, ReactFlow } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  ArrowLeft,
  CheckCircle,
  History,
  LayoutGrid,
  Play,
  Rocket,
  Save,
  Webhook,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router";
import { workflowNodeTypes } from "./nodes/WorkflowNodes";
import { DebugRunPanel } from "./nodes/panels/DebugRunPanel";
import { NodeConfigPanel } from "./nodes/panels/NodeConfigPanel";
import { TriggersDialog } from "./nodes/panels/TriggersDialog";

const PALETTE: { type: WorkflowNodeType; label: string }[] = [
  { type: "start", label: "开始" },
  { type: "llm", label: "大模型 LLM" },
  { type: "condition", label: "条件分支" },
  { type: "http", label: "HTTP 请求" },
  { type: "human", label: "人工审批" },
  { type: "end", label: "结束" },
];

export default function WorkflowEditorPage() {
  // useParams 读取 URL 里的 :id（对应 /workflows/:id）
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();

  const {
    name,
    nodes,
    edges,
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
  const [showTriggers, setShowTriggers] = useState(false);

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

  // 进入页面时从后端拉取工作流详情（含完整 draft_graph）
  useEffect(() => {
    if (!id) return;
    resetRun();
    workflowApi.getWorkflow(id).then((wf) => {
      initWorkflow(wf.id, wf.name, wf.description, wf.draft_graph);
    });
  }, [id, initWorkflow, resetRun]);

  // 保存草稿到后端 PostgreSQL
  const handleSave = async () => {
    if (!id) return;
    setSaving(true);
    try {
      await workflowApi.updateWorkflow(id, { draft_graph: toDSL() });
      markSaved();
      setNotice("保存成功");
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "保存失败");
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

  // 先保存草稿再冻结发布不可变版本（v1, v2, ...）
  const handlePublish = async () => {
    if (!id) return;
    setSaving(true);
    try {
      await workflowApi.updateWorkflow(id, { draft_graph: toDSL() });
      markSaved();
      const ver = await workflowApi.publishWorkflow(id);
      setNotice(`发布成功：v${ver.version}`);
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "发布失败");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="flex h-[calc(100vh-120px)] flex-col">
      {/* 顶部工具栏 */}
      <div className="flex items-center justify-between border-b bg-background px-4 py-2">
        <div className="flex items-center gap-3">
          <Button variant="ghost" size="sm" onClick={() => navigate("/workflows")}>
            <ArrowLeft className="mr-1 h-4 w-4" />
            返回
          </Button>
          <span className="font-semibold">{name || "加载中..."}</span>
          {isDirty && <Badge variant="secondary">未保存</Badge>}
          {notice && <span className="text-xs text-muted-foreground">{notice}</span>}
        </div>
        <div className="flex items-center gap-2">
          <Button variant="outline" size="sm" onClick={() => setShowTriggers(true)}>
            <Webhook className="mr-1 h-4 w-4" />
            触发器
          </Button>
          <Button variant="outline" size="sm" onClick={() => navigate(`/workflows/${id}/runs`)}>
            <History className="mr-1 h-4 w-4" />
            运行历史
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
          <Button variant="outline" size="sm" disabled={saving} onClick={() => void handlePublish()}>
            <Rocket className="mr-1 h-4 w-4" />
            发布
          </Button>
          <Button
            variant={showDebug ? "default" : "secondary"}
            size="sm"
            onClick={() => {
              // 打开调试抽屉时收起节点配置面板，避免右侧两个抽屉互斥冲突
              selectNode(null);
              setShowDebug((v) => !v);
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

      {/* 主体：左侧节点栏 + 中间 React Flow 画布（Step 7.3 再在右侧放 NodeConfigPanel） */}
      <div className="flex flex-1 overflow-hidden">
        <aside className="w-44 shrink-0 border-r bg-muted/20 p-3 space-y-2">
          <div className="text-xs font-medium text-muted-foreground">添加节点</div>
          {PALETTE.map((item) => (
            <Button
              key={item.type}
              variant="outline"
              size="sm"
              className="w-full justify-start"
              onClick={() => addNode(item.type)}
            >
              + {item.label}
            </Button>
          ))}
        </aside>

        <div className="flex-1">
          <ReactFlow
            nodes={nodes}
            edges={displayEdges}
            nodeTypes={workflowNodeTypes}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onConnect={onConnect}
            onNodeClick={(_, node) => {
              setShowDebug(false);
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

        {/* 右侧抽屉：必须在 flex-1 画布容器外部作为兄弟节点，才能水平并排在右侧！ */}
        {showDebug ? <DebugRunPanel onClose={() => setShowDebug(false)} /> : <NodeConfigPanel />}
      </div>

      {/* 外部触发器管理弹窗（Webhook） */}
      {id && (
        <TriggersDialog workflowId={id} open={showTriggers} onOpenChange={setShowTriggers} />
      )}
    </div>
  );
}
