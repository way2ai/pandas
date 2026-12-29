/**
 * Dify 风格 HTTP 请求节点配置表单（HttpNodeConfigForm.tsx）
 *
 * 核心功能：
 * 1. API 区：HTTP 方法选择 + URL（支持 "/" 快捷插变量）+ 一键「导入 cURL」弹窗；
 * 2. HEADERS / PARAMS：双列键值表格（键 | 值），每个单元格均支持 "/" 插入变量与增删行；
 * 3. BODY（6 种模式）：
 *    - none：无请求体
 *    - form-data：三列表格（键 | 类型 text/file | 值），其中 file 类型仅允许选择文件类型变量
 *    - x-www-form-urlencoded：双列键值表格
 *    - json / raw：带字符统计、一键复制、JSON 格式化与 "/" 变量插入的编辑器
 *    - binary：仅允许选择输出为文件类型（file / array[file]）的变量
 * 4. 验证 SSL 证书开关 + 超时时间设置。
 */
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { useWorkflowEditorStore } from "@/stores/workflowEditorStore";
import type {
  HttpBodyType,
  HttpFormDataItem,
  HttpKeyValueItem,
  HttpMethod,
  HttpNodeConfig,
} from "@/types/workflow";
import {
  Check,
  ChevronDown,
  Copy,
  FileCode2,
  FileInput,
  Paperclip,
  Plus,
  Trash2,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  getAvailableFileVariableGroups,
  type VariableGroup,
  type VariableOption,
} from "../../nodeMetadata";
import { parseCurlCommand } from "../../utils/curlParser";
import { HelpTooltip } from "./HelpTooltip";
import { VariableTemplateField } from "./VariableTemplateField";

const HTTP_METHODS: HttpMethod[] = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"];

const BODY_TYPE_OPTIONS: { value: HttpBodyType; label: string }[] = [
  { value: "none", label: "none" },
  { value: "form-data", label: "form-data" },
  { value: "x-www-form-urlencoded", label: "x-www-form-urlencoded" },
  { value: "json", label: "JSON" },
  { value: "raw", label: "raw" },
  { value: "binary", label: "binary" },
];

/**
 * 将历史 Record<string, string> 或新格式 HttpKeyValueItem[] 统一归一化为键值对数组，
 * 确保打开旧工作流草稿时表格正常渲染。
 *
 * 参数:
 *   raw: 原始 headers / query_params / urlencoded body 数据
 * 返回:
 *   标准化的 HttpKeyValueItem 数组
 */
function normalizeKvList(raw: unknown): HttpKeyValueItem[] {
  if (Array.isArray(raw)) {
    return raw.map((item) => ({
      key: typeof item?.key === "string" ? item.key : "",
      value: typeof item?.value === "string" ? item.value : "",
    }));
  }
  if (raw && typeof raw === "object") {
    return Object.entries(raw as Record<string, unknown>).map(([key, value]) => ({
      key,
      value: value === null || value === undefined ? "" : String(value),
    }));
  }
  return [];
}

/**
 * 将 form-data 请求体归一化为 HttpFormDataItem[] 数组。
 *
 * 参数:
 *   raw: 原始 body 字段
 * 返回:
 *   标准化的 HttpFormDataItem 数组
 */
function normalizeFormDataList(raw: unknown): HttpFormDataItem[] {
  if (Array.isArray(raw)) {
    return raw.map((item) => ({
      key: typeof item?.key === "string" ? item.key : "",
      type: item?.type === "file" ? "file" : "text",
      value: typeof item?.value === "string" ? item.value : "",
    }));
  }
  if (raw && typeof raw === "object") {
    return Object.entries(raw as Record<string, unknown>).map(([key, value]) => ({
      key,
      type: "text" as const,
      value: value === null || value === undefined ? "" : String(value),
    }));
  }
  return [];
}

/**
 * 将变量类型格式化为 Dify 风格展示标签（如 "array[file]" -> "Array[File]"）。
 */
function formatTypeBadge(type: string): string {
  if (type === "array[file]") return "Array[File]";
  if (type === "file") return "File";
  return type;
}

interface HttpNodeConfigFormProps {
  nodeId: string;
  cfg: HttpNodeConfig;
  onChange: (patch: Record<string, unknown>) => void;
}

export function HttpNodeConfigForm({ nodeId, cfg, onChange }: HttpNodeConfigFormProps) {
  const [curlDialogOpen, setCurlDialogOpen] = useState(false);
  const [copiedBody, setCopiedBody] = useState(false);
  const [jsonError, setJsonError] = useState<string | null>(null);

  const headers = useMemo(() => normalizeKvList(cfg.headers), [cfg.headers]);
  const queryParams = useMemo(() => normalizeKvList(cfg.query_params), [cfg.query_params]);
  const bodyType: HttpBodyType = cfg.body_type ?? "none";

  // 切换 body_type 时，将 body 初始化为该模式对应的默认数据结构
  const handleBodyTypeChange = (nextType: HttpBodyType) => {
    setJsonError(null);
    if (nextType === bodyType) return;

    let nextBody: unknown = null;
    if (nextType === "form-data") {
      nextBody = [{ key: "", type: "text", value: "" }];
    } else if (nextType === "x-www-form-urlencoded") {
      nextBody = [{ key: "", value: "" }];
    } else if (nextType === "json" || nextType === "raw" || nextType === "binary") {
      nextBody = "";
    }
    onChange({ body_type: nextType, body: nextBody });
  };

  // JSON / raw 模式下的字符串值
  const textBodyValue =
    typeof cfg.body === "string"
      ? cfg.body
      : cfg.body === null || cfg.body === undefined
        ? ""
        : JSON.stringify(cfg.body, null, 2);

  // 一键复制请求体文本
  const handleCopyBody = () => {
    void navigator.clipboard?.writeText(textBodyValue);
    setCopiedBody(true);
    window.setTimeout(() => setCopiedBody(false), 1200);
  };

  // 一键美化 JSON 请求体（若包含 {{...}} 模板变量可能非严格 JSON，会给出温和提示）
  const handleFormatJson = () => {
    const trimmed = textBodyValue.trim();
    if (!trimmed) {
      setJsonError(null);
      return;
    }
    try {
      const formatted = JSON.stringify(JSON.parse(trimmed), null, 2);
      onChange({ body: formatted });
      setJsonError(null);
    } catch {
      setJsonError("当前文本不是严格 JSON（若含未加引号的 {{变量}} 可忽略，运行期会自动替换）");
    }
  };

  const formDataRows = useMemo(
    () => (bodyType === "form-data" ? normalizeFormDataList(cfg.body) : []),
    [bodyType, cfg.body],
  );
  const urlEncodedRows = useMemo(
    () => (bodyType === "x-www-form-urlencoded" ? normalizeKvList(cfg.body) : []),
    [bodyType, cfg.body],
  );

  return (
    <div className="space-y-4">
      {/* 1. API 区：方法 + URL + 导入 cURL 按钮 */}
      <div className="space-y-1.5">
        <div className="flex items-center justify-between gap-2">
          <Label className="text-xs font-semibold tracking-wide text-foreground">
            API <span className="text-destructive">*</span>
          </Label>
          <button
            type="button"
            onClick={() => setCurlDialogOpen(true)}
            className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <FileInput className="h-3.5 w-3.5" />
            <span>导入 cURL</span>
          </button>
        </div>

        <div className="flex items-center gap-1.5">
          <select
            className="h-8 shrink-0 rounded-md border bg-background px-2 text-xs font-semibold"
            value={cfg.method ?? "GET"}
            onChange={(e) => onChange({ method: e.target.value })}
          >
            {HTTP_METHODS.map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </select>
          <div className="min-w-0 flex-1">
            <VariableTemplateField
              nodeId={nodeId}
              placeholder="输入 URL，输入变量时请键入 '/'"
              value={cfg.url ?? ""}
              onChange={(val) => onChange({ url: val })}
              className="h-8 text-xs"
            />
          </div>
        </div>
      </div>

      {/* 2. HEADERS 自定义键值表 */}
      <KeyValueTable
        nodeId={nodeId}
        title="HEADERS"
        rows={headers}
        onChange={(nextRows) => onChange({ headers: nextRows })}
      />

      {/* 3. PARAMS 自定义键值表 */}
      <KeyValueTable
        nodeId={nodeId}
        title="PARAMS"
        rows={queryParams}
        onChange={(nextRows) => onChange({ query_params: nextRows })}
      />

      {/* 4. BODY 类型单选组 + 动态内容区 */}
      <div className="space-y-2">
        <Label className="text-xs font-semibold tracking-wide text-foreground">
          BODY <span className="text-destructive">*</span>
        </Label>

        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          {BODY_TYPE_OPTIONS.map((opt) => {
            const checked = bodyType === opt.value;
            return (
              <label
                key={opt.value}
                className="flex cursor-pointer items-center gap-1.5 text-xs text-foreground select-none"
              >
                <input
                  type="radio"
                  name={`http-body-type-${nodeId}`}
                  value={opt.value}
                  checked={checked}
                  onChange={() => handleBodyTypeChange(opt.value)}
                  className="h-3.5 w-3.5 accent-blue-600"
                />
                <span>{opt.label}</span>
              </label>
            );
          })}
        </div>

        {/* 4a. form-data 三列表格（键 | 类型 text/file | 值） */}
        {bodyType === "form-data" && (
          <FormDataTable
            nodeId={nodeId}
            rows={formDataRows}
            onChange={(nextRows) => onChange({ body: nextRows })}
          />
        )}

        {/* 4b. x-www-form-urlencoded 双列表格 */}
        {bodyType === "x-www-form-urlencoded" && (
          <KeyValueTable
            nodeId={nodeId}
            rows={urlEncodedRows}
            onChange={(nextRows) => onChange({ body: nextRows })}
          />
        )}

        {/* 4c. JSON / raw 代码编辑区（参考 Dify 顶部工具栏样式） */}
        {(bodyType === "json" || bodyType === "raw") && (
          <div className="overflow-hidden rounded-lg border bg-muted/25">
            <div className="flex items-center justify-between border-b bg-muted/40 px-2.5 py-1.5 text-[11px] text-muted-foreground">
              <span className="font-semibold uppercase text-foreground">{bodyType}</span>
              <div className="flex items-center gap-2">
                <span className="font-mono text-[10px]">{textBodyValue.length}</span>
                {bodyType === "json" && (
                  <button
                    type="button"
                    title="格式化 JSON"
                    onClick={handleFormatJson}
                    className="inline-flex items-center gap-0.5 rounded px-1 py-0.5 hover:bg-muted hover:text-foreground"
                  >
                    <FileCode2 className="h-3 w-3" />
                    <span>格式化</span>
                  </button>
                )}
                <button
                  type="button"
                  title="复制内容"
                  onClick={handleCopyBody}
                  className="inline-flex h-5 w-5 items-center justify-center rounded hover:bg-muted hover:text-foreground"
                >
                  {copiedBody ? (
                    <Check className="h-3 w-3 text-emerald-600" />
                  ) : (
                    <Copy className="h-3 w-3" />
                  )}
                </button>
              </div>
            </div>
            <div className="p-2">
              <VariableTemplateField
                nodeId={nodeId}
                multiline
                rows={5}
                placeholder={
                  bodyType === "json"
                    ? '在这里输入 JSON 请求体，键入 \'/\' 快速插入变量，例如：\n{"query": "{{userinput.query}}"}'
                    : "在这里输入原始文本内容，键入 '/' 快速插入变量"
                }
                value={textBodyValue}
                onChange={(val) => {
                  setJsonError(null);
                  onChange({ body: val });
                }}
                className="border-0 bg-transparent p-0 font-mono text-xs shadow-none focus-visible:ring-0"
              />
            </div>
            {jsonError && (
              <div className="border-t bg-amber-50/80 px-2.5 py-1 text-[11px] text-amber-700">
                {jsonError}
              </div>
            )}
          </div>
        )}

        {/* 4d. binary 文件变量选择器（仅允许引用文件类型变量） */}
        {bodyType === "binary" && (
          <div className="space-y-1">
            <FileVariableSelector
              nodeId={nodeId}
              value={typeof cfg.body === "string" ? cfg.body : ""}
              onChange={(val) => onChange({ body: val })}
              placeholder="选择文件类型变量（仅支持 File / Array[File]）"
            />
          </div>
        )}
      </div>

      {/* 5. 验证 SSL 证书开关 + 超时时间 */}
      <div className="space-y-2.5 border-t pt-3">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-1.5 text-xs font-medium text-foreground">
            <span>验证 SSL 证书</span>
            <HelpTooltip
              title="验证 SSL 证书"
              content="开启时校验证书有效性（推荐）；访问自签名证书的内部测试接口时可关闭。"
            />
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={cfg.verify_ssl !== false}
            onClick={() => onChange({ verify_ssl: cfg.verify_ssl === false })}
            className={`relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full transition-colors ${
              cfg.verify_ssl !== false ? "bg-blue-600" : "bg-muted-foreground/30"
            }`}
          >
            <span
              className={`inline-block h-3.5 w-3.5 transform rounded-full bg-white shadow transition-transform ${
                cfg.verify_ssl !== false ? "translate-x-4.5" : "translate-x-1"
              }`}
            />
          </button>
        </div>

        <div className="flex items-center justify-between gap-3">
          <Label className="text-xs font-medium text-foreground">超时时间（秒，1~120）</Label>
          <Input
            type="number"
            min={1}
            max={120}
            value={cfg.timeout_sec ?? 30}
            onChange={(e) => onChange({ timeout_sec: Number(e.target.value) })}
            className="h-7 w-24 text-right text-xs"
          />
        </div>
      </div>

      {/* 6. 导入 cURL 弹窗 */}
      <ImportCurlDialog
        open={curlDialogOpen}
        onOpenChange={setCurlDialogOpen}
        onImport={(parsed) => {
          onChange({
            method: parsed.method,
            url: parsed.url,
            headers: parsed.headers,
            query_params: parsed.query_params,
            body_type: parsed.body_type,
            body: parsed.body,
            verify_ssl: parsed.verify_ssl,
          });
        }}
      />
    </div>
  );
}

/**
 * 可复用的 Dify 风格双列键值表格（用于 HEADERS、PARAMS、x-www-form-urlencoded）。
 * 当列表为空时自动展示 1 行空输入，方便用户直接输入而无需先点按钮。
 */
function KeyValueTable({
  nodeId,
  title,
  rows,
  onChange,
}: {
  nodeId: string;
  title?: string;
  rows: HttpKeyValueItem[];
  onChange: (nextRows: HttpKeyValueItem[]) => void;
}) {
  // 始终至少渲染 1 行输入区，贴合 Dify 截图体验
  const displayRows = rows.length > 0 ? rows : [{ key: "", value: "" }];

  const updateRow = (idx: number, patch: Partial<HttpKeyValueItem>) => {
    const next = displayRows.map((row, i) => (i === idx ? { ...row, ...patch } : row));
    onChange(next);
  };

  const addRow = () => {
    onChange([...displayRows, { key: "", value: "" }]);
  };

  const removeRow = (idx: number) => {
    if (displayRows.length <= 1) {
      onChange([]);
      return;
    }
    onChange(displayRows.filter((_, i) => i !== idx));
  };

  return (
    <div className="space-y-1.5">
      {title && (
        <div className="flex items-center justify-between">
          <Label className="text-xs font-semibold tracking-wide text-foreground">{title}</Label>
          <button
            type="button"
            onClick={addRow}
            className="inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 text-[11px] font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <Plus className="h-3 w-3" />
            <span>添加</span>
          </button>
        </div>
      )}

      <div className="overflow-hidden rounded-lg border bg-background">
        {/* 表头 */}
        <div className="grid grid-cols-[1fr_1fr_28px] border-b bg-muted/40 text-[11px] font-medium text-muted-foreground">
          <div className="border-r px-2 py-1.5">键</div>
          <div className="px-2 py-1.5">值</div>
          <div />
        </div>

        {/* 数据行 */}
        <div className="divide-y">
          {displayRows.map((row, idx) => (
            <div key={idx} className="grid grid-cols-[1fr_1fr_28px] items-center">
              <div className="min-w-0 border-r px-1 py-0.5">
                <VariableTemplateField
                  nodeId={nodeId}
                  placeholder="键入 '/' 键快速插入变量"
                  value={row.key}
                  onChange={(val) => updateRow(idx, { key: val })}
                  className="h-7 border-0 bg-transparent px-1 text-xs shadow-none focus-visible:ring-0"
                />
              </div>
              <div className="min-w-0 px-1 py-0.5">
                <VariableTemplateField
                  nodeId={nodeId}
                  placeholder="键入 '/' 键快速插入变量"
                  value={row.value}
                  onChange={(val) => updateRow(idx, { value: val })}
                  className="h-7 border-0 bg-transparent px-1 text-xs shadow-none focus-visible:ring-0"
                />
              </div>
              <div className="flex items-center justify-center">
                <button
                  type="button"
                  title="删除该行"
                  onClick={() => removeRow(idx)}
                  className="inline-flex h-6 w-6 items-center justify-center rounded text-muted-foreground/70 transition-colors hover:bg-muted hover:text-destructive"
                >
                  <Trash2 className="h-3 w-3" />
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>

      {!title && (
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="h-7 w-full text-xs"
          onClick={addRow}
        >
          <Plus className="mr-1 h-3 w-3" />
          添加参数
        </Button>
      )}
    </div>
  );
}

/**
 * Dify 风格 form-data 三列表格（键 | 类型 text/file | 值）。
 * 当某行类型切换为 "file" 时，值列强制切换为 FileVariableSelector，仅允许引用文件类型变量。
 */
function FormDataTable({
  nodeId,
  rows,
  onChange,
}: {
  nodeId: string;
  rows: HttpFormDataItem[];
  onChange: (nextRows: HttpFormDataItem[]) => void;
}) {
  const displayRows = rows.length > 0 ? rows : [{ key: "", type: "text" as const, value: "" }];

  const updateRow = (idx: number, patch: Partial<HttpFormDataItem>) => {
    const next = displayRows.map((row, i) => (i === idx ? { ...row, ...patch } : row));
    onChange(next);
  };

  const addRow = () => {
    onChange([...displayRows, { key: "", type: "text", value: "" }]);
  };

  const removeRow = (idx: number) => {
    if (displayRows.length <= 1) {
      onChange([]);
      return;
    }
    onChange(displayRows.filter((_, i) => i !== idx));
  };

  return (
    <div className="space-y-1.5">
      <div className="overflow-hidden rounded-lg border bg-background">
        <div className="grid grid-cols-[minmax(0,1fr)_68px_minmax(0,1.25fr)_26px] border-b bg-muted/40 text-[11px] font-medium text-muted-foreground">
          <div className="border-r px-2 py-1.5">键</div>
          <div className="border-r px-2 py-1.5">类型</div>
          <div className="px-2 py-1.5">值</div>
          <div />
        </div>

        <div className="divide-y">
          {displayRows.map((row, idx) => (
            <div
              key={idx}
              className="grid grid-cols-[minmax(0,1fr)_68px_minmax(0,1.25fr)_26px] items-center"
            >
              <div className="min-w-0 border-r px-1 py-0.5">
                <VariableTemplateField
                  nodeId={nodeId}
                  placeholder="键入 '/' 键..."
                  value={row.key}
                  onChange={(val) => updateRow(idx, { key: val })}
                  className="h-7 border-0 bg-transparent px-1 text-xs shadow-none focus-visible:ring-0"
                />
              </div>

              <div className="border-r px-1 py-0.5">
                <select
                  className="h-7 w-full bg-transparent text-xs outline-none"
                  value={row.type}
                  onChange={(e) => {
                    const nextType = e.target.value === "file" ? "file" : "text";
                    // 切换类型时清空旧值，避免普通文本残留到 file 字段中
                    updateRow(idx, { type: nextType, value: "" });
                  }}
                >
                  <option value="text">text</option>
                  <option value="file">file</option>
                </select>
              </div>

              <div className="min-w-0 px-1 py-0.5">
                {row.type === "file" ? (
                  <FileVariableSelector
                    nodeId={nodeId}
                    value={row.value}
                    onChange={(val) => updateRow(idx, { value: val })}
                    compact
                    placeholder="选择文件变量"
                  />
                ) : (
                  <VariableTemplateField
                    nodeId={nodeId}
                    placeholder="键入 '/' 键..."
                    value={row.value}
                    onChange={(val) => updateRow(idx, { value: val })}
                    className="h-7 border-0 bg-transparent px-1 text-xs shadow-none focus-visible:ring-0"
                  />
                )}
              </div>

              <div className="flex items-center justify-center">
                <button
                  type="button"
                  title="删除该行"
                  onClick={() => removeRow(idx)}
                  className="inline-flex h-6 w-6 items-center justify-center rounded text-muted-foreground/70 transition-colors hover:bg-muted hover:text-destructive"
                >
                  <Trash2 className="h-3 w-3" />
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>

      <Button
        type="button"
        variant="outline"
        size="sm"
        className="h-7 w-full text-xs"
        onClick={addRow}
      >
        <Plus className="mr-1 h-3 w-3" />
        添加字段
      </Button>
    </div>
  );
}

/**
 * 专用文件类型变量选择器（FileVariableSelector）：
 * - 仅展示 getAvailableFileVariableGroups 返回的 file / array[file] 类型变量；
 * - 不可手动输入非文件文本，从交互层杜绝误引普通字符串/数字变量；
 * - 选中后以 Dify 风格胶囊展示（如「默认用户输入 / {x} files  Array[File]」）。
 */
function FileVariableSelector({
  nodeId,
  value,
  onChange,
  compact = false,
  placeholder = "选择文件类型变量",
}: {
  nodeId: string;
  value: string;
  onChange: (nextTemplate: string) => void;
  compact?: boolean;
  placeholder?: string;
}) {
  const nodes = useWorkflowEditorStore((s) => s.nodes);
  const edges = useWorkflowEditorStore((s) => s.edges);
  const conversationVariables = useWorkflowEditorStore((s) => s.conversationVariables);

  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const [open, setOpen] = useState(false);
  const [rect, setRect] = useState<{ top: number; left: number; width: number } | null>(null);

  // 仅计算输出类型为 file / array[file] 的上游与内置变量分组
  const fileGroups: VariableGroup[] = useMemo(
    () => getAvailableFileVariableGroups(nodeId, nodes, edges, conversationVariables),
    [nodeId, nodes, edges, conversationVariables],
  );

  // 查找当前已选中的变量元信息（用于渲染 Dify 风格胶囊）
  const selectedMeta = useMemo(() => {
    const trimmed = value.trim();
    if (!trimmed) return null;
    for (const group of fileGroups) {
      const found = group.items.find((item) => item.template === trimmed);
      if (found) {
        return { groupLabel: group.label, item: found };
      }
    }
    return null;
  }, [fileGroups, value]);

  const updatePos = useCallback(() => {
    const el = triggerRef.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    const menuWidth = Math.max(r.width, 260);
    const left = Math.max(12, Math.min(r.left, window.innerWidth - menuWidth - 12));
    setRect({ top: r.bottom + 4, left, width: menuWidth });
  }, []);

  useEffect(() => {
    if (!open) return;
    updatePos();
    const handleOutside = (e: MouseEvent) => {
      const target = e.target as Node;
      if (
        triggerRef.current &&
        !triggerRef.current.contains(target) &&
        menuRef.current &&
        !menuRef.current.contains(target)
      ) {
        setOpen(false);
      }
    };
    window.addEventListener("resize", updatePos);
    window.addEventListener("scroll", updatePos, true);
    document.addEventListener("mousedown", handleOutside);
    return () => {
      window.removeEventListener("resize", updatePos);
      window.removeEventListener("scroll", updatePos, true);
      document.removeEventListener("mousedown", handleOutside);
    };
  }, [open, updatePos]);

  const handleSelect = (option: VariableOption) => {
    onChange(option.template);
    setOpen(false);
  };

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        className={`flex w-full items-center justify-between gap-1.5 rounded-md text-left text-xs transition-colors ${
          compact
            ? "h-7 bg-transparent px-1 hover:bg-muted/60"
            : "min-h-9 border bg-muted/30 px-2.5 py-1.5 hover:bg-muted/50"
        }`}
      >
        <div className="flex min-w-0 flex-1 items-center gap-1 truncate">
          {selectedMeta ? (
            <>
              <Paperclip className="h-3 w-3 shrink-0 text-muted-foreground" />
              {!compact && (
                <>
                  <span className="truncate text-foreground">{selectedMeta.groupLabel}</span>
                  <span className="text-muted-foreground">/</span>
                </>
              )}
              <span className="font-mono text-[11px] font-semibold text-blue-600">{"{x}"}</span>
              <span className="truncate font-mono font-medium text-blue-600">
                {selectedMeta.item.field}
              </span>
              <span className="ml-0.5 shrink-0 font-mono text-[10px] text-muted-foreground">
                {formatTypeBadge(selectedMeta.item.type)}
              </span>
            </>
          ) : value.trim() ? (
            <span className="truncate font-mono text-destructive" title="非文件类型变量，请重新选择">
              {value}（非文件变量）
            </span>
          ) : (
            <span className="truncate text-muted-foreground">{placeholder}</span>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-0.5">
          {value.trim() && (
            <span
              role="button"
              tabIndex={-1}
              title="清除已选文件变量"
              onClick={(e) => {
                e.stopPropagation();
                onChange("");
              }}
              className="inline-flex h-4 w-4 items-center justify-center rounded text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              <X className="h-3 w-3" />
            </span>
          )}
          <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" />
        </div>
      </button>

      {open &&
        rect &&
        createPortal(
          <div
            ref={menuRef}
            style={{ position: "fixed", top: rect.top, left: rect.left, width: rect.width, zIndex: 9998 }}
            className="overflow-hidden rounded-lg border bg-popover text-popover-foreground shadow-xl"
          >
            <div className="border-b bg-muted/40 px-2.5 py-1.5 text-[11px] text-muted-foreground">
              仅展示文件类型变量（File / Array[File]）
            </div>
            <div className="max-h-56 overflow-y-auto p-1">
              {fileGroups.length === 0 ? (
                <div className="px-3 py-4 text-center text-xs text-muted-foreground">
                  暂无可用的文件类型变量（可使用默认附件 startinput.files，或上游 HTTP 节点的 files 输出）
                </div>
              ) : (
                fileGroups.map((group) => (
                  <div key={group.id} className="mb-1 last:mb-0">
                    <div className="flex items-center justify-between px-2 py-1 text-[11px] font-medium text-muted-foreground">
                      <span className="flex items-center gap-1.5 truncate">
                        <span
                          className={`inline-block h-2 w-2 shrink-0 rounded-full ${group.accentDotClass}`}
                        />
                        <span className="truncate">{group.label}</span>
                      </span>
                      <span className="ml-2 shrink-0 font-mono text-[10px] opacity-70">
                        {group.subLabel}
                      </span>
                    </div>
                    {group.items.map((item) => {
                      const isSelected = item.template === value.trim();
                      return (
                        <button
                          key={item.template}
                          type="button"
                          onClick={() => handleSelect(item)}
                          className={`flex w-full items-center justify-between gap-2 rounded-md px-2 py-1.5 text-xs transition-colors ${
                            isSelected ? "bg-accent text-accent-foreground" : "hover:bg-accent/60"
                          }`}
                        >
                          <span className="flex min-w-0 items-center gap-1.5">
                            <span className="rounded bg-blue-500/10 px-1 font-mono text-[10px] font-semibold text-blue-600">
                              {"{x}"}
                            </span>
                            <span className="truncate font-mono">{item.field}</span>
                          </span>
                          <span className="shrink-0 rounded bg-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
                            {formatTypeBadge(item.type)}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                ))
              )}
            </div>
          </div>,
          document.body,
        )}
    </>
  );
}

/**
 * 导入 cURL 命令弹窗（ImportCurlDialog）：
 * 粘贴来自终端 / Postman / Chrome DevTools 的 cURL 命令后，一键解析回填到 HTTP 节点配置。
 */
function ImportCurlDialog({
  open,
  onOpenChange,
  onImport,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onImport: (parsed: ReturnType<typeof parseCurlCommand>) => void;
}) {
  const [curlInput, setCurlInput] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const handleConfirm = () => {
    try {
      const parsed = parseCurlCommand(curlInput);
      onImport(parsed);
      setCurlInput("");
      setErrorMsg(null);
      onOpenChange(false);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "cURL 解析失败");
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) {
          setErrorMsg(null);
        }
        onOpenChange(nextOpen);
      }}
    >
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>导入 cURL</DialogTitle>
          <DialogDescription>
            粘贴 cURL 命令（支持 -X、-H、URL Query、-d/--data/--data-raw、-F form-data 等），将自动填充请求配置。
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-2">
          <Textarea
            rows={8}
            value={curlInput}
            onChange={(e) => {
              setCurlInput(e.target.value);
              if (errorMsg) setErrorMsg(null);
            }}
            placeholder={`curl -X POST 'https://api.example.com/v1/chat?env=prod' \\\n  -H 'Authorization: Bearer YOUR_TOKEN' \\\n  -H 'Content-Type: application/json' \\\n  -d '{"query": "hello"}'`}
            className="font-mono text-xs"
          />
          {errorMsg && (
            <div className="rounded-md border border-destructive/30 bg-destructive/10 px-2.5 py-1.5 text-xs text-destructive">
              {errorMsg}
            </div>
          )}
        </div>

        <DialogFooter>
          <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button type="button" onClick={handleConfirm}>
            保存并导入
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
