// 从刚生成的 ui 目录按需导入 shadcn/ui 组件
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Plus, Trash2 } from "lucide-react";

import { workflowApi } from "@/services/workflowApi";
import type { WorkflowListItem } from "@/types/workflow";
import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router";
export default function WorkflowListPage() {
  // useNavigate：React Router 编程式路由跳转钩子
  // （点击卡片跳转到 /workflows/:id 画布）
  const navigate = useNavigate();

  // 列表
  const [items, setItems] = useState<WorkflowListItem[]>([]);
  const [used, setUsed] = useState(0);
  const [limit, setLimit] = useState(5);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // 新建
  const [showModal, setShowModal] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [submitting, setSubmitting] = useState(false);

  // useCallback 缓存函数引用：依赖数组 [] 为空，
  // 组件重渲染时不会重复创建新函数
  const fetchList = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await workflowApi.listWorkflows();
      setItems(res.items);
      setUsed(res.used);
      setLimit(res.limit);
    } catch (err) {
      // TS 中 catch 捕获的 err 默认是 unknown，
      // 必须用 instanceof 收窄后才能读 .message
      setError(err instanceof Error ? err.message : "加载工作流列表失败");
    } finally {
      setLoading(false);
    }
  }, []);

  // 组件首次挂载时拉取列表
  useEffect(() => {
    void fetchList();
  }, [fetchList]);

  // 提交新建工作流（成功后直接跳转到编排画布）
  const handleCreate = async (e: React.SubmitEvent) => {
    e.preventDefault(); // 阻止浏览器表单默认整页刷新
    if (!name.trim()) return;
    setSubmitting(true);
    try {
      const created = await workflowApi.createWorkflow({
        name: name.trim(),
        description: description.trim() || undefined,
      });
      setShowModal(false);
      setName("");
      setDescription("");
      navigate(`/workflows/${created.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建失败");
    } finally {
      setSubmitting(false);
    }
  };

  // 删除（软归档）工作流
  const handleDelete = async (e: React.MouseEvent, id: string, wfName: string) => {
    // stopPropagation() 阻止点击事件冒泡到外层卡片
    // （否则点删除图标会顺带跳转进编辑器！）
    e.stopPropagation();
    if (!window.confirm(`确定要删除工作流「${wfName}」吗？`)) return;
    try {
      await workflowApi.deleteWorkflow(id);
      await fetchList(); // 刷新列表并释放 1 个配额
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    }
  };
  return (
    /*
    1. 顶部栏：左侧标题 + 配额标签（已用 {used} / {limit}），右侧“新建工作流”按钮（disabled={used >= limit}
    2. 错误提示条（error && ...） & 加载中/空状态提示
    3. 卡片网格（grid grid-cols-1 gap-4 md:grid-cols-3）：
        items.map((wf) => ...) 每个卡片点击 navigate(`/workflows/${wf.id}`)，
        显示名称、描述、状态徽章、更新时间，右上角放删除按钮调用 handleDelete(e, wf.id, wf.name)
    4. 新建工作流弹窗（showModal && ...）：form onSubmit={handleCreate}，包含名称/描述输入框和取消/创建按钮
    */

    <div className="mx-auto w-full max-w-5xl p-6 space-y-6">
      {/* 1. 顶部栏：标题 + 配额 Badge + 新建按钮 */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <h1 className="text-2xl font-semibold">工作流</h1>
          {/* variant="secondary" 是 shadcn/ui 的变体属性，自带柔和灰底圆角样式 */}
          <Badge variant={used >= limit ? "destructive" : "secondary"}>
            已用 {used} / {limit}
          </Badge>
        </div>
        <Button disabled={used >= limit} onClick={() => setShowModal(true)}>
          <Plus className="mr-1 h-4 w-4" />
          新建工作流
        </Button>
      </div>

      {/* 2. 错误提示 / 加载中 / 空状态 / 卡片网格（由你手写！） */}
      {/* 条件渲染：只有 error 非空时才渲染红色报错横幅 */}
      {error && (
        <div className="rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
          {error}
        </div>
      )}

      {/* 三段状态渲染：加载中 -> 空列表 -> 卡片网格 */}
      {loading ? (
        <div className="py-16 text-center text-sm text-muted-foreground">加载中...</div>
      ) : items.length === 0 ? (
        <div className="rounded-lg border border-dashed py-16 text-center text-sm text-muted-foreground">
          还没有工作流，点击右上角「新建工作流」开始编排吧
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          {/* React 列表渲染必须提供稳定唯一的 key（用 wf.id，绝不用数组下标 index） */}
          {items.map((wf) => (
            <Card
              key={wf.id}
              className="cursor-pointer transition-shadow hover:shadow-md"
              onClick={() => navigate(`/workflows/${wf.id}`)}
            >
              <CardHeader>
                <div className="flex items-start justify-between gap-2">
                  <CardTitle className="truncate text-base">{wf.name}</CardTitle>
                  {/* 幽灵按钮 + 垃圾桶图标，handleDelete 里已阻止冒泡，不会误触发跳转 */}
                  <Button
                    variant="ghost"
                    size="icon"
                    className="h-7 w-7 shrink-0 text-muted-foreground hover:text-destructive"
                    onClick={(e) => handleDelete(e, wf.id, wf.name)}
                  >
                    <Trash2 className="h-4 w-4" />
                  </Button>
                </div>
                <CardDescription className="line-clamp-2 min-h-10">
                  {wf.description || "暂无描述"}
                </CardDescription>
                <div className="flex items-center justify-between pt-2 text-xs text-muted-foreground">
                  <Badge variant="outline">{wf.status}</Badge>
                  <span>{new Date(wf.updated_at).toLocaleDateString()}</span>
                </div>
              </CardHeader>
            </Card>
          ))}
        </div>
      )}
      {/* 提示：卡片用 <Card className="cursor-pointer hover:shadow-md transition-shadow" onClick={() => navigate(`/workflows/${wf.id}`)}> */}

      {/* 3. shadcn/ui 受控弹窗：open + onOpenChange 自动处理遮罩点击和 ESC 关闭！ */}
      <Dialog open={showModal} onOpenChange={setShowModal}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>新建工作流</DialogTitle>
          </DialogHeader>
          <form onSubmit={handleCreate} className="space-y-4">
            {/* 受控组件：输入框的值完全由 React state (name) 驱动，每次输入触发 setName */}
            <div className="space-y-2">
              <Label htmlFor="wf-name">名称 *</Label>
              <Input
                id="wf-name"
                placeholder="例如：工单自动分类与回复"
                value={name}
                onChange={(e) => setName(e.target.value)}
                maxLength={100}
                required
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="wf-desc">描述</Label>
              <Textarea
                id="wf-desc"
                placeholder="简述这个工作流的用途（可选）"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                maxLength={500}
                rows={3}
              />
            </div>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setShowModal(false)}>
                取消
              </Button>
              <Button type="submit" disabled={submitting || !name.trim()}>
                {submitting ? "创建中..." : "创建并编排"}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
