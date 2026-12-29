/**
 * 右侧「会话变量」抽屉（参考 Dify 编排页右侧会话变量面板）：
 * - 允许用户在编排期自定义会话级变量（名称、类型、默认值、描述），在同一个 conversation_id 对话期间持久化生效；
 * - 节点内输入 "/" 即可通过 {{conversation.变量名}} 引用；
 * - Web 入口与 API 入口均支持传入初始/覆盖值（如第三方用户 ID）。
 */
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useWorkflowEditorStore } from "@/stores/workflowEditorStore";
import type { ConversationVariable } from "@/types/workflow";
import { Braces, Check, Copy, Pencil, Plus, Trash2, X } from "lucide-react";
import { useState } from "react";
import { CONVERSATION_NAMESPACE } from "../../nodeMetadata";

interface ConversationVariablesPanelProps {
  onClose: () => void;
}

const VAR_NAME_REGEX = /^[a-zA-Z_][a-zA-Z0-9_-]*$/;

/** 将表单字符串按声明类型解析为真实默认值 */
function parseDefaultValue(type: ConversationVariable["type"], raw: string): unknown {
  if (raw.trim() === "") {
    if (type === "string") return "";
    if (type === "boolean") return false;
    if (type === "object") return {};
    if (type === "array") return [];
    return null;
  }
  if (type === "number") {
    const num = Number(raw);
    return Number.isNaN(num) ? 0 : num;
  }
  if (type === "boolean") {
    return raw === "true";
  }
  if (type === "object" || type === "array") {
    try {
      return JSON.parse(raw);
    } catch {
      return type === "object" ? {} : [];
    }
  }
  return raw;
}

function formatDefaultValue(val: unknown): string {
  if (val === null || val === undefined) return "";
  if (typeof val === "object") return JSON.stringify(val);
  return String(val);
}

export function ConversationVariablesPanel({ onClose }: ConversationVariablesPanelProps) {
  const {
    conversationVariables,
    addConversationVariable,
    updateConversationVariable,
    deleteConversationVariable,
  } = useWorkflowEditorStore();

  // editingIndex: null=关闭表单, -1=新增, >=0=编辑对应下标
  const [editingIndex, setEditingIndex] = useState<number | null>(null);
  const [name, setName] = useState("");
  const [type, setType] = useState<ConversationVariable["type"]>("string");
  const [defaultRaw, setDefaultRaw] = useState("");
  const [description, setDescription] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [copiedName, setCopiedName] = useState<string | null>(null);

  const openAddForm = () => {
    setEditingIndex(-1);
    setName("");
    setType("string");
    setDefaultRaw("");
    setDescription("");
    setFormError(null);
  };

  const openEditForm = (idx: number) => {
    const target = conversationVariables[idx];
    if (!target) return;
    setEditingIndex(idx);
    setName(target.name);
    setType(target.type);
    setDefaultRaw(formatDefaultValue(target.default_value));
    setDescription(target.description ?? "");
    setFormError(null);
  };

  const handleSave = () => {
    const trimmed = name.trim();
    if (!trimmed) {
      setFormError("请输入变量名称");
      return;
    }
    if (!VAR_NAME_REGEX.test(trimmed)) {
      setFormError("变量名仅支持字母、数字、下划线和短横线，且需以字母或下划线开头");
      return;
    }
    const isDuplicate = conversationVariables.some(
      (v, i) => v.name === trimmed && i !== editingIndex,
    );
    if (isDuplicate) {
      setFormError(`会话变量 ${trimmed} 已存在`);
      return;
    }

    const nextVar: ConversationVariable = {
      name: trimmed,
      type,
      default_value: parseDefaultValue(type, defaultRaw),
      description: description.trim(),
    };

    if (editingIndex === -1) {
      addConversationVariable(nextVar);
    } else if (editingIndex !== null && editingIndex >= 0) {
      updateConversationVariable(editingIndex, nextVar);
    }
    setEditingIndex(null);
    setFormError(null);
  };

  const handleCopyTemplate = (varName: string) => {
    const tpl = `{{${CONVERSATION_NAMESPACE}.${varName}}}`;
    void navigator.clipboard?.writeText(tpl);
    setCopiedName(varName);
    window.setTimeout(() => {
      setCopiedName((prev) => (prev === varName ? null : prev));
    }, 1200);
  };

  return (
    <aside className="flex w-84 shrink-0 flex-col border-l bg-background">
      {/* 顶部栏 */}
      <div className="flex items-center justify-between border-b px-4 py-3">
        <div className="flex items-center gap-2">
          <Braces className="h-4 w-4 text-teal-600" />
          <span className="text-sm font-semibold">会话变量</span>
          <Badge variant="secondary" className="px-1.5 py-0 text-[10px]">
            {conversationVariables.length}
          </Badge>
        </div>
        <Button variant="ghost" size="icon" className="h-7 w-7" onClick={onClose}>
          <X className="h-4 w-4" />
        </Button>
      </div>

      {/* 主体内容 */}
      <div className="flex-1 space-y-4 overflow-y-auto p-4 text-sm">
        {/* TIPS 卡片（参考 Dify 会话变量说明） */}
        <div className="space-y-1 rounded-lg border bg-muted/40 p-3 text-xs leading-relaxed text-muted-foreground">
          <div className="inline-block rounded bg-background px-1.5 py-0.5 text-[10px] font-semibold tracking-wider text-foreground">
            TIPS
          </div>
          <p>
            会话变量用于存储多轮会话期间共享的上下文信息（如第三方用户 ID、租户标识、用户偏好等），在同一个{" "}
            <code className="rounded bg-background px-1 font-mono text-[11px]">conversation_id</code>{" "}
            对话期间持久化生效。任意节点输入{" "}
            <code className="rounded bg-background px-1 font-mono text-[11px]">/</code>{" "}
            即可引用。
          </p>
        </div>

        {/* 变量卡片列表 */}
        <div className="space-y-2.5">
          {conversationVariables.map((v, idx) => {
            const tpl = `{{${CONVERSATION_NAMESPACE}.${v.name}}}`;
            return (
              <div
                key={`${v.name}-${idx}`}
                className="group space-y-1.5 rounded-xl border bg-card p-3 shadow-xs transition-colors hover:border-primary/40"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0 space-y-0.5">
                    <div className="flex items-center gap-1.5">
                      <span className="rounded bg-teal-50 px-1 font-mono text-[10px] font-semibold text-teal-700">
                        {"{x}"}
                      </span>
                      <span className="truncate font-mono text-xs font-semibold text-foreground">
                        {v.name}
                      </span>
                    </div>
                    <div className="text-[11px] capitalize text-muted-foreground">{v.type}</div>
                  </div>
                  <div className="flex shrink-0 items-center gap-0.5">
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      className="h-6 w-6"
                      title={`复制引用 ${tpl}`}
                      onClick={() => handleCopyTemplate(v.name)}
                    >
                      {copiedName === v.name ? (
                        <Check className="h-3.5 w-3.5 text-emerald-600" />
                      ) : (
                        <Copy className="h-3.5 w-3.5" />
                      )}
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      className="h-6 w-6"
                      title="编辑变量"
                      onClick={() => openEditForm(idx)}
                    >
                      <Pencil className="h-3.5 w-3.5" />
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      className="h-6 w-6 text-muted-foreground hover:text-destructive"
                      title="删除变量"
                      onClick={() => deleteConversationVariable(idx)}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                </div>

                {v.description && (
                  <div className="text-[11px] text-muted-foreground">{v.description}</div>
                )}

                {formatDefaultValue(v.default_value) !== "" && (
                  <div className="truncate rounded bg-muted/50 px-2 py-1 font-mono text-[11px] text-muted-foreground">
                    默认值: {formatDefaultValue(v.default_value)}
                  </div>
                )}
              </div>
            );
          })}
        </div>

        {/* 新增 / 编辑内联表单 */}
        {editingIndex !== null ? (
          <div className="space-y-3 rounded-xl border border-primary/40 bg-muted/20 p-3 text-xs">
            <div className="font-semibold text-foreground">
              {editingIndex === -1 ? "新增会话变量" : "编辑会话变量"}
            </div>
            {formError && (
              <div className="rounded border border-red-200 bg-red-50 px-2 py-1.5 text-[11px] text-red-700">
                {formError}
              </div>
            )}
            <div className="space-y-1">
              <Label className="text-xs">变量名称 *</Label>
              <Input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="例如：third_party_user_id"
                className="h-8 font-mono text-xs"
              />
            </div>
            <div className="space-y-1">
              <Label className="text-xs">数据类型</Label>
              <select
                className="w-full rounded-md border bg-background px-2 py-1.5 text-xs"
                value={type}
                onChange={(e) => setType(e.target.value as ConversationVariable["type"])}
              >
                <option value="string">string</option>
                <option value="number">number</option>
                <option value="boolean">boolean</option>
                <option value="object">object</option>
                <option value="array">array</option>
              </select>
            </div>
            <div className="space-y-1">
              <Label className="text-xs">默认值（可选）</Label>
              <Input
                value={defaultRaw}
                onChange={(e) => setDefaultRaw(e.target.value)}
                placeholder={
                  type === "object" ? '{"vip": true}' : type === "array" ? '["a"]' : "留空则默认空值"
                }
                className="h-8 font-mono text-xs"
              />
            </div>
            <div className="space-y-1">
              <Label className="text-xs">说明（可选）</Label>
              <Input
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="例如：第三方业务系统的用户唯一 ID"
                className="h-8 text-xs"
              />
            </div>
            <div className="flex justify-end gap-2 pt-1">
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 text-xs"
                onClick={() => setEditingIndex(null)}
              >
                取消
              </Button>
              <Button type="button" size="sm" className="h-7 text-xs" onClick={handleSave}>
                保存
              </Button>
            </div>
          </div>
        ) : (
          <Button
            type="button"
            className="w-full bg-blue-600 text-white hover:bg-blue-700"
            size="sm"
            onClick={openAddForm}
          >
            <Plus className="mr-1 h-4 w-4" />
            添加变量
          </Button>
        )}
      </div>
    </aside>
  );
}
