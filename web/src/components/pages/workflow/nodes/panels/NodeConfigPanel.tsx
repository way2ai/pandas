// 右侧节点配置面板 NodeConfigPanel.tsx
// 设计思想：用 selectedNodeId 驱动右侧面板
// 1. 顶部展示节点类型 + 功能说明问号图标 + 节点 ID + 删除/关闭按钮；
// 2. 中间根据 node.type 渲染专属配置表单（所有支持变量引用的字段统一接入 VariableTemplateField，输入 "/" 弹出变量下拉框）；
// 3. 底部统一展示当前节点的「输出变量（Output）」清单（固定变量带问号说明 + 一键复制引用模板），
//    Start 节点额外展示只读的「系统全局变量（sys）」清单。
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useWorkflowEditorStore } from "@/stores/workflowEditorStore";
import type {
  ConditionNodeConfig,
  EndNodeConfig,
  HttpNodeConfig,
  HumanNodeConfig,
  LlmNodeConfig,
  StartNodeConfig,
  WorkflowNodeType,
} from "@/types/workflow";
import { Check, Copy, Plus, RefreshCw, Trash2, X } from "lucide-react";
import { useState } from "react";
import {
  getNodeOutputFields,
  NODE_TYPE_META,
  SYSTEM_GLOBAL_VARIABLES,
  SYSTEM_NAMESPACE,
  type VariableFieldMeta,
} from "../../nodeMetadata";
import { HelpTooltip } from "./HelpTooltip";
import { VariableTemplateField } from "./VariableTemplateField";

export function NodeConfigPanel() {
  const { nodes, selectedNodeId, selectNode, updateNodeLabel, updateNodeConfig, deleteNode } =
    useWorkflowEditorStore();

  // 根据 selectedNodeId 找到当前选中的节点；没选中则不渲染面板
  const node = nodes.find((n) => n.id === selectedNodeId);
  if (!node) return null;

  const nodeType = (node.type ?? "llm") as WorkflowNodeType;
  const nodeMeta = NODE_TYPE_META[nodeType];
  const outputFields = getNodeOutputFields(node);

  // 快捷更新辅助函数：把 node.id 闭包进来，子表单只需传局部字段 patch
  const patchConfig = (patch: Record<string, unknown>) => updateNodeConfig(node.id, patch);

  return (
    <aside className="w-84 shrink-0 overflow-y-auto border-l bg-background p-4 space-y-4">
      {/* 面板头部：节点类型 + 功能说明问号 + 节点 ID + 删除/关闭按钮 */}
      <div className="flex items-center justify-between border-b pb-3">
        <div className="min-w-0">
          <div className="flex items-center gap-1.5 text-sm font-semibold">
            <span className={`inline-block h-2 w-2 rounded-full ${nodeMeta.accentDotClass}`} />
            <span>{nodeMeta.label}节点配置</span>
            <HelpTooltip
              title={`${nodeMeta.label}节点说明`}
              content={
                <div className="space-y-1.5">
                  <div>{nodeMeta.summary}</div>
                  <div className="rounded bg-muted/60 px-2 py-1 text-[11px]">
                    <span className="font-medium text-foreground">用法：</span>
                    {nodeMeta.usage}
                  </div>
                </div>
              }
            />
          </div>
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
        <EndConfigForm
          nodeId={node.id}
          cfg={node.data.config as unknown as EndNodeConfig}
          onChange={patchConfig}
        />
      )}
      {node.type === "llm" && (
        <LlmConfigForm
          nodeId={node.id}
          cfg={node.data.config as unknown as LlmNodeConfig}
          onChange={patchConfig}
        />
      )}
      {node.type === "start" && (
        <StartConfigForm
          cfg={node.data.config as unknown as StartNodeConfig}
          onChange={patchConfig}
        />
      )}
      {node.type === "condition" && (
        <ConditionConfigForm
          nodeId={node.id}
          cfg={node.data.config as unknown as ConditionNodeConfig}
          onChange={patchConfig}
        />
      )}
      {node.type === "http" && (
        <HttpConfigForm
          nodeId={node.id}
          cfg={node.data.config as unknown as HttpNodeConfig}
          onChange={patchConfig}
        />
      )}
      {node.type === "human" && (
        <HumanConfigForm
          nodeId={node.id}
          cfg={node.data.config as unknown as HumanNodeConfig}
          onChange={patchConfig}
        />
      )}

      {/* 统一输出变量展示区（参考 Dify：每个节点清晰展示 output 字段、类型与用法问号提示） */}
      <NodeVariablesSection
        title="输出变量（Output）"
        helpTitle="节点输出变量说明"
        helpContent={
          nodeType === "start"
            ? "开始节点会将上方配置的入参原样透传输出；下游节点可通过输入 '/' 快速引用。"
            : "本节点执行完成后会固定输出以下字段；下游节点在输入框中键入 '/' 即可直接选择引用。"
        }
        namespace={node.id}
        fields={outputFields}
        emptyText={
          nodeType === "start"
            ? "尚未添加入参，点击上方「+ 添加入参」后下游即可引用"
            : "当前节点暂无输出变量"
        }
      />

      {/* Start 节点额外展示系统全局变量（参考 Dify Start 节点的 sys.* 区块） */}
      {node.type === "start" && (
        <NodeVariablesSection
          title="系统全局变量（sys）"
          helpTitle="系统全局变量说明"
          helpContent="工作流运行时由引擎自动注入的只读全局变量，任意下游节点均可输入 '/' 选择引用（无需额外配置）。"
          namespace={SYSTEM_NAMESPACE}
          fields={SYSTEM_GLOBAL_VARIABLES}
        />
      )}
    </aside>
  );
}

/**
 * 可复用的「变量清单」展示区块（同时用于节点 Output 与系统全局变量 sys）。
 * - 固定变量旁显示问号图标，悬浮展示含义与用法；
 * - 支持一键复制 "{{namespace.field}}" 到剪贴板。
 */
function NodeVariablesSection({
  title,
  helpTitle,
  helpContent,
  namespace,
  fields,
  emptyText,
}: {
  title: string;
  helpTitle: string;
  helpContent: string;
  namespace: string;
  fields: VariableFieldMeta[];
  emptyText?: string;
}) {
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const handleCopy = (template: string) => {
    void navigator.clipboard?.writeText(template);
    setCopiedKey(template);
    window.setTimeout(() => {
      setCopiedKey((prev) => (prev === template ? null : prev));
    }, 1200);
  };

  return (
    <div className="space-y-2 border-t pt-3">
      <div className="flex items-center gap-1.5">
        <span className="text-xs font-semibold text-foreground">{title}</span>
        <HelpTooltip title={helpTitle} content={helpContent} />
      </div>

      {fields.length === 0 ? (
        <div className="rounded-md border border-dashed px-2.5 py-2 text-[11px] text-muted-foreground">
          {emptyText}
        </div>
      ) : (
        <div className="space-y-1.5">
          {fields.map((field) => {
            const template = `{{${namespace}.${field.name}}}`;
            const isCopied = copiedKey === template;
            return (
              <div
                key={field.name}
                className="flex items-center justify-between gap-2 rounded-md border bg-muted/30 px-2.5 py-1.5 text-xs"
              >
                <div className="flex min-w-0 items-center gap-1.5">
                  <span className="truncate font-mono text-[11px] font-medium text-foreground">
                    {field.name}
                  </span>
                  {field.isFixed && (
                    <HelpTooltip
                      title={`${template} · ${field.type}`}
                      content={field.description}
                      iconClassName="h-3.5 w-3.5"
                    />
                  )}
                </div>

                <div className="flex shrink-0 items-center gap-1.5">
                  <span className="rounded bg-background px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground border">
                    {field.type}
                  </span>
                  <button
                    type="button"
                    title={`复制引用：${template}`}
                    onClick={() => handleCopy(template)}
                    className="inline-flex h-5 w-5 items-center justify-center rounded text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                  >
                    {isCopied ? (
                      <Check className="h-3 w-3 text-emerald-600" />
                    ) : (
                      <Copy className="h-3 w-3" />
                    )}
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

// 1. End 节点表单（支持输入 "/" 自动弹出变量下拉框）
function EndConfigForm({
  nodeId,
  cfg,
  onChange,
}: {
  nodeId: string;
  cfg: EndNodeConfig;
  onChange: (patch: Record<string, unknown>) => void;
}) {
  return (
    <VariableTemplateField
      nodeId={nodeId}
      multiline
      rows={5}
      label="最终输出模板"
      placeholder="输入 / 选择上游变量，例如：总结结果：{{llm_1.text}}"
      value={cfg.out_text ?? ""}
      onChange={(val) => onChange({ out_text: val })}
    />
  );
}

// 2. LLM 节点表单（System Prompt 与 User Prompt 均支持 "/" 选变量）
function LlmConfigForm({
  nodeId,
  cfg,
  onChange,
}: {
  nodeId: string;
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
      <VariableTemplateField
        nodeId={nodeId}
        multiline
        rows={3}
        label="System Prompt"
        placeholder="输入 / 可快速插入变量..."
        value={cfg.system_prompt ?? ""}
        onChange={(val) => onChange({ system_prompt: val })}
      />
      <VariableTemplateField
        nodeId={nodeId}
        multiline
        rows={4}
        label="User Prompt *"
        placeholder="输入 / 可快速插入上游变量或系统变量..."
        value={cfg.user_prompt ?? ""}
        onChange={(val) => onChange({ user_prompt: val })}
      />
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
    <div className="space-y-3">
      {/* 内置默认输入字段展示（对应图 3：userinput.query 与 startinput.files） */}
      <div className="space-y-1.5">
        <Label className="text-xs text-muted-foreground">默认内置输入字段</Label>
        <div className="space-y-1.5">
          <div className="flex items-center justify-between rounded-md border bg-muted/25 px-2.5 py-1.5 text-xs">
            <div className="flex items-center gap-1.5 font-mono">
              <span className="text-primary">{"{x}"}</span>
              <span>userinput.query</span>
              <HelpTooltip
                title="{{userinput.query}} · string"
                content="Web 对话入口底部输入框的默认提问内容，任意下游节点均可输入 '/' 直接引用。"
              />
            </div>
            <span className="rounded border bg-background px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
              string
            </span>
          </div>
          <div className="flex items-center justify-between rounded-md border bg-muted/25 px-2.5 py-1.5 text-xs">
            <div className="flex items-center gap-1.5 font-mono">
              <span className="text-primary">{"{x}"}</span>
              <span>startinput.files</span>
              <HelpTooltip
                title="{{startinput.files}} · array"
                content="Web 对话入口上传的附件列表（MinIO 对象存储 + 自动过期删除）。需在下方开启文件上传开关后展示附件图标。"
              />
            </div>
            <span className="rounded border bg-background px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
              array
            </span>
          </div>
        </div>
      </div>

      {/* 文件上传功能开关（开启后 Web 入口才展示上传附件图标） */}
      <div className="space-y-2 rounded-md border bg-muted/15 p-2.5">
        <label className="flex cursor-pointer items-center justify-between text-xs font-medium">
          <span className="flex items-center gap-1.5">
            <span>启用文件上传（startinput.files）</span>
            <HelpTooltip
              title="附件上传说明"
              content="开启后，Web 对话入口输入框右侧才会显示回形针上传图标。上传文件存入 MinIO 对象存储并配置自动过期清理，且受单用户每分钟上传频次限流保护。"
            />
          </span>
          <input
            type="checkbox"
            checked={Boolean(cfg.file_upload_enabled)}
            onChange={(e) => onChange({ file_upload_enabled: e.target.checked })}
          />
        </label>
        {cfg.file_upload_enabled && (
          <div className="grid grid-cols-2 gap-2 pt-1 text-xs">
            <div className="space-y-1">
              <Label className="text-[11px] text-muted-foreground">单次最多文件数</Label>
              <Input
                type="number"
                min={1}
                max={10}
                value={cfg.max_files ?? 5}
                onChange={(e) => onChange({ max_files: Number(e.target.value) })}
                className="h-7 text-xs"
              />
            </div>
            <div className="space-y-1">
              <Label className="text-[11px] text-muted-foreground">单文件上限 (MB)</Label>
              <Input
                type="number"
                min={1}
                max={50}
                value={cfg.max_file_size_mb ?? 10}
                onChange={(e) => onChange({ max_file_size_mb: Number(e.target.value) })}
                className="h-7 text-xs"
              />
            </div>
          </div>
        )}
      </div>

      <div className="space-y-2">
        <Label>自定义入参列表（Web 对话开始前需填写）</Label>
        {vars.map((v, idx) => (
          <div key={idx} className="space-y-1.5 rounded-md border p-2">
            <div className="flex gap-1.5">
              <Input
                placeholder="变量名，如 name"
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
                <option value="object">object</option>
                <option value="array">array</option>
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
    </div>
  );
}

// 4. Condition 节点表单（参考 Dify：IF + ELIF + ELSE，单分支支持多条件 AND/OR 切换）
function ConditionConfigForm({
  nodeId,
  cfg,
  onChange,
}: {
  nodeId: string;
  cfg: ConditionNodeConfig;
  onChange: (patch: Record<string, unknown>) => void;
}) {
  const branches = cfg.branches ?? [];

  const updateBranch = (idx: number, patch: Record<string, unknown>) =>
    onChange({
      branches: branches.map((b, i) => (i === idx ? { ...b, ...patch } : b)),
    });

  const updateRule = (
    branchIdx: number,
    ruleIdx: number,
    patch: Record<string, unknown>,
  ) => {
    const branch = branches[branchIdx];
    if (!branch) return;
    const nextConditions = branch.conditions.map((r, i) =>
      i === ruleIdx ? { ...r, ...patch } : r,
    );
    updateBranch(branchIdx, { conditions: nextConditions });
  };

  const addRule = (branchIdx: number) => {
    const branch = branches[branchIdx];
    if (!branch) return;
    updateBranch(branchIdx, {
      conditions: [...branch.conditions, { variable: "", operator: "eq", value: "" }],
    });
  };

  const removeRule = (branchIdx: number, ruleIdx: number) => {
    const branch = branches[branchIdx];
    if (!branch || branch.conditions.length <= 1) return;
    updateBranch(branchIdx, {
      conditions: branch.conditions.filter((_, i) => i !== ruleIdx),
    });
  };

  const toggleLogicalOperator = (branchIdx: number) => {
    const branch = branches[branchIdx];
    if (!branch) return;
    updateBranch(branchIdx, {
      logical_operator: branch.logical_operator === "and" ? "or" : "and",
    });
  };

  const addElifBranch = () => {
    // 生成不重复的 elif_N 出口句柄 ID
    const existing = new Set(branches.map((b) => b.handle_id));
    let n = branches.length;
    while (existing.has(`elif_${n}`)) n += 1;
    onChange({
      branches: [
        ...branches,
        {
          handle_id: `elif_${n}`,
          logical_operator: "and",
          conditions: [{ variable: "", operator: "eq", value: "" }],
        },
      ],
      default_handle: "else",
    });
  };

  const removeBranch = (branchIdx: number) => {
    if (branches.length <= 1) return;
    onChange({
      branches: branches.filter((_, i) => i !== branchIdx),
    });
  };

  return (
    <div className="space-y-4">
      {branches.map((b, bIdx) => {
        const isFirst = bIdx === 0;
        const hasMultipleRules = b.conditions.length > 1;

        return (
          <div key={`${b.handle_id}-${bIdx}`} className="space-y-2 border-b pb-3.5 last:border-b-0">
            {/* 分支头部：IF 如果 / ELIF + CASE 编号 + handle_id 标识 */}
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-baseline gap-1.5">
                <span className="text-xs font-bold text-foreground">
                  {isFirst ? "IF 如果" : "ELIF"}
                </span>
                <span className="text-[10px] font-medium text-muted-foreground">
                  CASE {bIdx + 1}
                </span>
              </div>
              <span className="rounded bg-amber-50 px-1.5 py-0.5 font-mono text-[10px] text-amber-700">
                {b.handle_id}
              </span>
            </div>

            {/* 条件列表区：多条件时左侧渲染竖向连接线与可点击切换的 AND / OR 胶囊 */}
            <div className="flex items-stretch gap-2">
              {hasMultipleRules && (
                <div className="relative flex w-11 shrink-0 flex-col items-center justify-center">
                  {/* 左侧连接线括号 */}
                  <div className="pointer-events-none absolute bottom-3 left-1/2 top-3 w-3 -translate-x-0.5 rounded-l-md border-b border-l border-t border-slate-300" />
                  <button
                    type="button"
                    title="点击切换 AND（全部满足） / OR（任一满足）"
                    onClick={() => toggleLogicalOperator(bIdx)}
                    className="relative z-10 inline-flex items-center gap-0.5 rounded-md border border-blue-200 bg-white px-1.5 py-0.5 text-[10px] font-semibold text-blue-600 shadow-xs transition-colors hover:bg-blue-50"
                  >
                    <span>{b.logical_operator.toUpperCase()}</span>
                    <RefreshCw className="h-2.5 w-2.5" />
                  </button>
                </div>
              )}

              <div className="min-w-0 flex-1 space-y-2">
                {b.conditions.map((rule, rIdx) => {
                  const needsValue =
                    rule.operator !== "is_empty" && rule.operator !== "not_empty";

                  return (
                    <div
                      key={rIdx}
                      className="space-y-1.5 rounded-lg border bg-muted/25 p-2 text-xs"
                    >
                      <div className="flex items-center gap-1">
                        <div className="min-w-0 flex-1">
                          <VariableTemplateField
                            nodeId={nodeId}
                            placeholder="输入 / 选变量"
                            value={rule.variable}
                            onChange={(val) => updateRule(bIdx, rIdx, { variable: val })}
                            className="h-7 bg-background text-xs"
                          />
                        </div>
                        <select
                          className="h-7 shrink-0 rounded-md border bg-background px-1.5 text-[11px]"
                          value={rule.operator}
                          onChange={(e) => updateRule(bIdx, rIdx, { operator: e.target.value })}
                        >
                          <option value="eq">等于</option>
                          <option value="ne">不等于</option>
                          <option value="contains">包含</option>
                          <option value="gt">&gt;</option>
                          <option value="gte">&gt;=</option>
                          <option value="lt">&lt;</option>
                          <option value="lte">&lt;=</option>
                          <option value="is_empty">为空</option>
                          <option value="not_empty">非空</option>
                        </select>
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          disabled={b.conditions.length <= 1}
                          title={
                            b.conditions.length <= 1 ? "每个分支至少保留 1 条条件" : "删除该条件"
                          }
                          className="h-7 w-7 shrink-0 text-muted-foreground hover:text-destructive disabled:opacity-30"
                          onClick={() => removeRule(bIdx, rIdx)}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </Button>
                      </div>

                      {needsValue && (
                        <VariableTemplateField
                          nodeId={nodeId}
                          placeholder="输入比较值（支持 / 选变量）"
                          value={String(rule.value ?? "")}
                          onChange={(val) => updateRule(bIdx, rIdx, { value: val })}
                          className="h-7 bg-background text-xs"
                        />
                      )}
                    </div>
                  );
                })}
              </div>
            </div>

            {/* 分支底部操作：+ 添加条件 & 移除 ELIF 分支 */}
            <div className="flex items-center justify-between pt-0.5">
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 px-2.5 text-xs"
                onClick={() => addRule(bIdx)}
              >
                <Plus className="mr-1 h-3 w-3" />
                添加条件
              </Button>
              {!isFirst && (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="h-7 px-2 text-xs text-muted-foreground hover:text-destructive"
                  onClick={() => removeBranch(bIdx)}
                >
                  <Trash2 className="mr-1 h-3 w-3" />
                  移除
                </Button>
              )}
            </div>
          </div>
        );
      })}

      {/* 全宽 + ELIF 按钮（参考 Dify） */}
      <Button
        type="button"
        variant="secondary"
        size="sm"
        className="w-full font-medium"
        onClick={addElifBranch}
      >
        <Plus className="mr-1 h-3.5 w-3.5" />
        ELIF
      </Button>

      {/* ELSE 否则 兜底分支说明区 */}
      <div className="space-y-1 border-t pt-3">
        <div className="flex items-center justify-between">
          <span className="text-xs font-bold text-foreground">ELSE 否则</span>
          <span className="rounded bg-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
            else
          </span>
        </div>
        <p className="text-[11px] leading-relaxed text-muted-foreground">
          用于定义当 IF 与所有 ELIF 条件均不满足时应执行的逻辑。
        </p>
      </div>
    </div>
  );
}

// 5. HTTP 节点表单（URL 与请求体内容均支持 "/" 选变量）
function HttpConfigForm({
  nodeId,
  cfg,
  onChange,
}: {
  nodeId: string;
  cfg: HttpNodeConfig;
  onChange: (patch: Record<string, unknown>) => void;
}) {
  return (
    <div className="space-y-3">
      <div className="space-y-1.5">
        <Label>请求方法与 URL</Label>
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
          <div className="min-w-0 flex-1">
            <VariableTemplateField
              nodeId={nodeId}
              placeholder="https://api.example.com（输入 / 插入变量）"
              value={cfg.url ?? ""}
              onChange={(val) => onChange({ url: val })}
            />
          </div>
        </div>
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
        <VariableTemplateField
          nodeId={nodeId}
          multiline
          rows={4}
          label="请求体内容"
          placeholder='{"run_id": "{{sys.workflow_run_id}}", "query": "{{start_1.query}}"}'
          value={
            typeof cfg.body === "string" ? cfg.body : JSON.stringify(cfg.body ?? "", null, 2)
          }
          onChange={(val) => onChange({ body: val })}
        />
      )}
    </div>
  );
}

// 6. Human 人工审批节点表单（标题与提示文案均支持 "/" 选变量）
function HumanConfigForm({
  nodeId,
  cfg,
  onChange,
}: {
  nodeId: string;
  cfg: HumanNodeConfig;
  onChange: (patch: Record<string, unknown>) => void;
}) {
  return (
    <div className="space-y-3">
      <VariableTemplateField
        nodeId={nodeId}
        label="审批标题"
        placeholder="例如：上线发布审批（输入 / 插入变量）"
        value={cfg.title ?? "人工审批"}
        onChange={(val) => onChange({ title: val })}
      />
      <VariableTemplateField
        nodeId={nodeId}
        multiline
        rows={4}
        label="审批提示文案"
        placeholder="输入 / 选择变量，例如：请确认是否发布 {{start_1.topic}}？"
        value={cfg.prompt ?? ""}
        onChange={(val) => onChange({ prompt: val })}
      />
    </div>
  );
}
