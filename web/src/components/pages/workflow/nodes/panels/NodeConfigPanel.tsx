// 右侧节点配置面板 NodeConfigPanel.tsx
// 设计思想：用 selectedNodeId 驱动右侧面板
// 没选中节点时返回 null（画布全屏展开）；
// 选中任意节点时，顶部展示通用的 节点名称 + 节点 ID + 删除按钮，下方根据 node.type 渲染对应的专属配置表单，每次输入都调 updateNodeConfig(node.id, { ... }) 实时写回 Store。
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { useWorkflowEditorStore } from "@/stores/workflowEditorStore";
import type {
  ConditionNodeConfig,
  EndNodeConfig,
  HttpNodeConfig,
  HumanNodeConfig,
  LlmNodeConfig,
  StartNodeConfig,
} from "@/types/workflow";
import { Trash2, X } from "lucide-react";

export function NodeConfigPanel() {
  const { nodes, selectedNodeId, selectNode, updateNodeLabel, updateNodeConfig, deleteNode } =
    useWorkflowEditorStore();

  // 根据 selectedNodeId 找到当前选中的节点；没选中则不渲染面板
  const node = nodes.find((n) => n.id === selectedNodeId);
  if (!node) return null;

  // 快捷更新辅助函数：把 node.id 闭包进来，子表单只需传局部字段 patch
  const patchConfig = (patch: Record<string, unknown>) => updateNodeConfig(node.id, patch);

  return (
    <aside className="w-80 shrink-0 overflow-y-auto border-l bg-background p-4 space-y-4">
      {/* 面板头部：类型标识 + 删除/关闭按钮 */}
      <div className="flex items-center justify-between border-b pb-3">
        <div>
          <div className="text-sm font-semibold">节点配置</div>
          <div className="font-mono text-xs text-muted-foreground">{node.id}</div>
        </div>
        <div className="flex items-center gap-1">
          {/* start 节点不可删除，防止画布失去唯一入口 */}
          {node.type !== "start" && (
            <Button
              variant="ghost"
              size="icon"
              className="h-7 w-7 text-muted-foreground hover:text-destructive"
              onClick={() => deleteNode(node.id)}
            >
              <Trash2 className="h-4 w-4" />
            </Button>
          )}
          <Button variant="ghost" size="icon" className="h-7 w-7" onClick={() => selectNode(null)}>
            <X className="h-4 w-4" />
          </Button>
        </div>
      </div>

      {/* 通用字段：节点名称 */}
      <div className="space-y-1.5">
        <Label>节点名称</Label>
        <Input value={node.data.label} onChange={(e) => updateNodeLabel(node.id, e.target.value)} />
      </div>

      {/* 按节点类型动态渲染专属表单 */}
      {node.type === "end" && (
        <EndConfigForm cfg={node.data.config as unknown as EndNodeConfig} onChange={patchConfig} />
      )}
      {node.type === "llm" && (
        <LlmConfigForm cfg={node.data.config as unknown as LlmNodeConfig} onChange={patchConfig} />
      )}
      {node.type === "start" && (
        <StartConfigForm
          cfg={node.data.config as unknown as StartNodeConfig}
          onChange={patchConfig}
        />
      )}
      {node.type === "condition" && (
        <ConditionConfigForm
          cfg={node.data.config as unknown as ConditionNodeConfig}
          onChange={patchConfig}
        />
      )}
      {node.type === "http" && (
        <HttpConfigForm
          cfg={node.data.config as unknown as HttpNodeConfig}
          onChange={patchConfig}
        />
      )}
      {node.type === "human" && (
        <HumanConfigForm
          cfg={node.data.config as unknown as HumanNodeConfig}
          onChange={patchConfig}
        />
      )}
    </aside>
  );
}

// 示范 1：End 节点表单（极简，支持 {{node_id.field}} 变量模板）
function EndConfigForm({
  cfg,
  onChange,
}: {
  cfg: EndNodeConfig;
  onChange: (patch: Record<string, unknown>) => void;
}) {
  return (
    <div className="space-y-1.5">
      <Label>最终输出模板（支持 {"{{node_id.field}}"}）</Label>
      <Textarea
        rows={5}
        placeholder="例如：总结结果：{{llm_1.text}}"
        value={cfg.out_text ?? ""}
        onChange={(e) => onChange({ out_text: e.target.value })}
      />
    </div>
  );
}

// 示范 2：LLM 节点表单（演示嵌套对象 model_params 的不可变更新）
function LlmConfigForm({
  cfg,
  onChange,
}: {
  cfg: LlmNodeConfig;
  onChange: (patch: Record<string, unknown>) => void;
}) {
  return (
    <div className="space-y-3">
      <div className="space-y-1.5">
        <Label>模型名称（model_name）</Label>
        <Input
          value={cfg.model_name ?? "default"}
          onChange={(e) => onChange({ model_name: e.target.value })}
        />
      </div>
      <div className="space-y-1.5">
        <Label>温度（0 ~ 2）：{cfg.model_params?.temperature ?? 0.7}</Label>
        <Input
          type="number"
          step="0.1"
          min={0}
          max={2}
          value={cfg.model_params?.temperature ?? 0.7}
          onChange={(e) =>
            onChange({
              // 嵌套对象必须展开旧值再覆盖单个字段，不能丢掉其他 model_params 属性！
              model_params: { ...cfg.model_params, temperature: Number(e.target.value) },
            })
          }
        />
      </div>
      <div className="space-y-1.5">
        <Label>System Prompt</Label>
        <Textarea
          rows={3}
          value={cfg.system_prompt ?? ""}
          onChange={(e) => onChange({ system_prompt: e.target.value })}
        />
      </div>
      <div className="space-y-1.5">
        <Label>User Prompt *（支持 {"{{node_id.field}}"}）</Label>
        <Textarea
          rows={4}
          value={cfg.user_prompt ?? ""}
          onChange={(e) => onChange({ user_prompt: e.target.value })}
        />
      </div>
    </div>
  );
}

// 3. Start 节点表单：增删改入参变量列表
function StartConfigForm({
  cfg,
  onChange,
}: {
  cfg: StartNodeConfig;
  onChange: (patch: Record<string, unknown>) => void;
}) {
  const vars = cfg.variables ?? [];
  // 不可变更新数组第 idx 项：返回新数组，不直接改原数组
  const updateVar = (idx: number, patch: Record<string, unknown>) =>
    onChange({ variables: vars.map((v, i) => (i === idx ? { ...v, ...patch } : v)) });

  return (
    <div className="space-y-2">
      <Label>工作流入参列表</Label>
      {vars.map((v, idx) => (
        <div key={idx} className="space-y-1.5 rounded-md border p-2">
          <div className="flex gap-1.5">
            <Input
              placeholder="变量名，如 query"
              value={v.name}
              onChange={(e) => updateVar(idx, { name: e.target.value })}
            />
            <Button
              type="button"
              variant="ghost"
              size="icon"
              onClick={() => onChange({ variables: vars.filter((_, i) => i !== idx) })}
            >
              <Trash2 className="h-3.5 w-3.5" />
            </Button>
          </div>
          <div className="flex items-center justify-between text-xs">
            <select
              className="rounded border px-2 py-1"
              value={v.type}
              onChange={(e) => updateVar(idx, { type: e.target.value })}
            >
              <option value="string">string</option>
              <option value="number">number</option>
              <option value="boolean">boolean</option>
            </select>
            <label className="flex items-center gap-1">
              <input
                type="checkbox"
                checked={v.required}
                onChange={(e) => updateVar(idx, { required: e.target.checked })}
              />
              必填
            </label>
          </div>
        </div>
      ))}
      <Button
        type="button"
        variant="outline"
        size="sm"
        className="w-full"
        onClick={() =>
          onChange({
            variables: [...vars, { name: "", type: "string", required: true, default: null }],
          })
        }
      >
        + 添加入参
      </Button>
    </div>
  );
}

// 4. Condition 节点表单：增删改分支（改 handle_id 时左侧画布上的出口桩会实时同步！）
function ConditionConfigForm({
  cfg,
  onChange,
}: {
  cfg: ConditionNodeConfig;
  onChange: (patch: Record<string, unknown>) => void;
}) {
  const branches = cfg.branches ?? [];
  const updateBranch = (idx: number, patch: Record<string, unknown>) =>
    onChange({ branches: branches.map((b, i) => (i === idx ? { ...b, ...patch } : b)) });

  return (
    <div className="space-y-2">
      <Label>条件分支（兜底出口固定为 default）</Label>
      {branches.map((b, idx) => {
        const rule = b.conditions[0] ?? { variable: "", operator: "eq", value: "" };
        const updateFirstRule = (patch: Record<string, unknown>) =>
          updateBranch(idx, { conditions: [{ ...rule, ...patch }, ...b.conditions.slice(1)] });

        return (
          <div key={idx} className="space-y-1.5 rounded-md border p-2 text-xs">
            <div className="flex gap-1.5">
              <Input
                placeholder="分支名，如 pass"
                value={b.handle_id}
                onChange={(e) => updateBranch(idx, { handle_id: e.target.value })}
              />
              <Button
                type="button"
                variant="ghost"
                size="icon"
                onClick={() => onChange({ branches: branches.filter((_, i) => i !== idx) })}
              >
                <Trash2 className="h-3.5 w-3.5" />
              </Button>
            </div>
            <Input
              placeholder="变量，如 {{start_1.score}}"
              value={rule.variable}
              onChange={(e) => updateFirstRule({ variable: e.target.value })}
            />
            <div className="flex gap-1.5">
              <select
                className="rounded border px-2 py-1"
                value={rule.operator}
                onChange={(e) => updateFirstRule({ operator: e.target.value })}
              >
                <option value="eq">==</option>
                <option value="ne">!=</option>
                <option value="gt">&gt;</option>
                <option value="gte">&gt;=</option>
                <option value="lt">&lt;</option>
                <option value="lte">&lt;=</option>
                <option value="contains">包含</option>
                <option value="is_empty">为空</option>
                <option value="not_empty">非空</option>
              </select>
              <Input
                placeholder="比较值"
                value={String(rule.value ?? "")}
                onChange={(e) => updateFirstRule({ value: e.target.value })}
              />
            </div>
          </div>
        );
      })}
      <Button
        type="button"
        variant="outline"
        size="sm"
        className="w-full"
        onClick={() =>
          onChange({
            branches: [
              ...branches,
              {
                handle_id: `branch_${branches.length + 1}`,
                logical_operator: "and",
                conditions: [{ variable: "", operator: "eq", value: "" }],
              },
            ],
          })
        }
      >
        + 添加分支
      </Button>
    </div>
  );
}

// 5. HTTP 节点表单
function HttpConfigForm({
  cfg,
  onChange,
}: {
  cfg: HttpNodeConfig;
  onChange: (patch: Record<string, unknown>) => void;
}) {
  return (
    <div className="space-y-3">
      <div className="flex gap-2">
        <select
          className="rounded-md border px-2 py-1.5 text-sm"
          value={cfg.method ?? "GET"}
          onChange={(e) => onChange({ method: e.target.value })}
        >
          {["GET", "POST", "PUT", "PATCH", "DELETE"].map((m) => (
            <option key={m} value={m}>
              {m}
            </option>
          ))}
        </select>
        <Input
          placeholder="https://api.example.com"
          value={cfg.url ?? ""}
          onChange={(e) => onChange({ url: e.target.value })}
        />
      </div>
      <div className="space-y-1.5">
        <Label>超时时间（秒，1~120）</Label>
        <Input
          type="number"
          min={1}
          max={120}
          value={cfg.timeout_sec ?? 30}
          onChange={(e) => onChange({ timeout_sec: Number(e.target.value) })}
        />
      </div>
      <div className="space-y-1.5">
        <Label>Body 类型</Label>
        <select
          className="w-full rounded-md border px-2 py-1.5 text-sm"
          value={cfg.body_type ?? "none"}
          onChange={(e) => onChange({ body_type: e.target.value })}
        >
          {["none", "json", "form-data", "x-www-form-urlencoded", "raw"].map((t) => (
            <option key={t} value={t}>
              {t}
            </option>
          ))}
        </select>
      </div>
      {cfg.body_type !== "none" && (
        <div className="space-y-1.5">
          <Label>请求体内容</Label>
          <Textarea
            rows={4}
            placeholder='{"key": "{{start_1.query}}"}'
            value={
              typeof cfg.body === "string" ? cfg.body : JSON.stringify(cfg.body ?? "", null, 2)
            }
            onChange={(e) => onChange({ body: e.target.value })}
          />
        </div>
      )}
    </div>
  );
}

// 6. Human 人工审批节点表单
function HumanConfigForm({
  cfg,
  onChange,
}: {
  cfg: HumanNodeConfig;
  onChange: (patch: Record<string, unknown>) => void;
}) {
  return (
    <div className="space-y-3">
      <div className="space-y-1.5">
        <Label>审批标题</Label>
        <Input
          placeholder="例如：上线发布审批"
          value={cfg.title ?? "人工审批"}
          onChange={(e) => onChange({ title: e.target.value })}
        />
      </div>
      <div className="space-y-1.5">
        <Label>审批提示文案（支持 {"{{node_id.field}}"}）</Label>
        <Textarea
          rows={4}
          placeholder="例如：请确认是否发布 {{start_1.topic}}？"
          value={cfg.prompt ?? ""}
          onChange={(e) => onChange({ prompt: e.target.value })}
        />
      </div>
    </div>
  );
}
