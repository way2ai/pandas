/**
 * Dify 风格变量引用输入组件（VariableTemplateField）
 *
 * 核心交互：
 * 1. 用户在输入框 / 提示词文本框中键入 "/" 时，自动在光标附近弹出可用变量下拉菜单；
 * 2. 继续输入字符（如 "/sys"、"/text"、"/query"）实时过滤上游节点变量与系统全局变量；
 * 3. 支持键盘 ↑ / ↓ 切换高亮项、Enter / Tab 选中替换（把 "/关键字" 精准替换为 "{{node_id.field}}"）、Esc 关闭；
 * 4. 也可以直接点击右上角 "{x}" 按钮手动打开菜单插入变量。
 */
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { useWorkflowEditorStore } from "@/stores/workflowEditorStore";
import { Braces } from "lucide-react";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import {
  getAvailableVariableGroups,
  type VariableGroup,
  type VariableOption,
} from "../../nodeMetadata";
import { HelpTooltip } from "./HelpTooltip";

interface VariableTemplateFieldProps {
  /** 当前正在配置的节点 ID（用于反向 BFS 计算合法的上游可引用节点） */
  nodeId: string;
  /** 字段当前字符串值 */
  value: string;
  /** 值变化回调 */
  onChange: (nextValue: string) => void;
  /** 可选标签内容；传入时会在右侧自动附带 "{x} 插入变量" 快捷触发按钮 */
  label?: ReactNode;
  /** 是否多行文本框（Prompt / Body / End 输出等传 true，URL / 标题 / 条件值传 false） */
  multiline?: boolean;
  /** 多行文本框行数 */
  rows?: number;
  /** 占位提示文案 */
  placeholder?: string;
  /** 额外样式类名 */
  className?: string;
}

interface DropdownRect {
  top: number;
  left: number;
  width: number;
  openUpward: boolean;
}

export function VariableTemplateField({
  nodeId,
  value,
  onChange,
  label,
  multiline = false,
  rows = 3,
  placeholder,
  className,
}: VariableTemplateFieldProps) {
  const nodes = useWorkflowEditorStore((s) => s.nodes);
  const edges = useWorkflowEditorStore((s) => s.edges);
  const conversationVariables = useWorkflowEditorStore((s) => s.conversationVariables);

  const inputRef = useRef<HTMLInputElement | HTMLTextAreaElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);

  // 下拉菜单开关状态：
  // - triggerStart !== null 表示由输入 "/" 触发，记录 "/" 所在下标，选中时替换 [triggerStart, cursor]
  // - manualOpen === true 表示由点击 "{x}" 按钮触发，选中时在光标位置直接插入
  const [triggerStart, setTriggerStart] = useState<number | null>(null);
  const [manualOpen, setManualOpen] = useState(false);
  const [filterQuery, setFilterQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const [dropdownRect, setDropdownRect] = useState<DropdownRect | null>(null);

  const isOpen = triggerStart !== null || manualOpen;

  // 计算当前节点可用的上游变量 + 自定义会话变量 + 系统全局变量
  const allGroups = useMemo(
    () => getAvailableVariableGroups(nodeId, nodes, edges, conversationVariables),
    [nodeId, nodes, edges, conversationVariables],
  );

  // 根据 "/" 后输入的关键词实时过滤变量分组
  const filteredGroups = useMemo<VariableGroup[]>(() => {
    const q = filterQuery.trim().toLowerCase();
    if (!q) return allGroups;

    return allGroups
      .map((group) => {
        const groupMatched =
          group.label.toLowerCase().includes(q) || group.subLabel.toLowerCase().includes(q);
        const items = groupMatched
          ? group.items
          : group.items.filter(
              (item) =>
                item.field.toLowerCase().includes(q) ||
                item.template.toLowerCase().includes(q) ||
                item.description.toLowerCase().includes(q),
            );
        return { ...group, items };
      })
      .filter((group) => group.items.length > 0);
  }, [allGroups, filterQuery]);

  // 展平所有可选项，并建立 template -> 线性索引 映射，方便键盘 ↑ / ↓ 切换且保持渲染纯函数
  const { flatOptions, optionIndexMap } = useMemo(() => {
    const flat: VariableOption[] = [];
    const indexMap = new Map<string, number>();
    for (const group of filteredGroups) {
      for (const item of group.items) {
        indexMap.set(item.template, flat.length);
        flat.push(item);
      }
    }
    return { flatOptions: flat, optionIndexMap: indexMap };
  }, [filteredGroups]);

  // 派生安全高亮索引：过滤结果变短时自动钳位，无需在 useEffect 里同步 setState
  const safeActiveIndex =
    flatOptions.length === 0 ? 0 : Math.min(activeIndex, flatOptions.length - 1);

  /** 计算下拉框在视口中的固定坐标（挂载到 body，不被侧边栏滚动容器裁切） */
  const updateDropdownPosition = useCallback(() => {
    const el = inputRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const menuWidth = Math.max(rect.width, 280);
    const left = Math.max(12, Math.min(rect.left, window.innerWidth - menuWidth - 12));
    const spaceBelow = window.innerHeight - rect.bottom;
    const openUpward = spaceBelow < 260 && rect.top > 260;

    setDropdownRect({
      top: openUpward ? rect.top - 6 : rect.bottom + 6,
      left,
      width: menuWidth,
      openUpward,
    });
  }, []);

  const closeMenu = useCallback(() => {
    setTriggerStart(null);
    setManualOpen(false);
    setFilterQuery("");
    setActiveIndex(0);
  }, []);

  // 打开时同步位置，并在窗口滚动/缩放或点击外部时自动更新/关闭
  useEffect(() => {
    if (!isOpen) return;
    updateDropdownPosition();

    const handleOutsideClick = (event: MouseEvent) => {
      const target = event.target as Node;
      if (
        inputRef.current &&
        !inputRef.current.contains(target) &&
        menuRef.current &&
        !menuRef.current.contains(target)
      ) {
        closeMenu();
      }
    };

    window.addEventListener("resize", updateDropdownPosition);
    window.addEventListener("scroll", updateDropdownPosition, true);
    document.addEventListener("mousedown", handleOutsideClick);
    return () => {
      window.removeEventListener("resize", updateDropdownPosition);
      window.removeEventListener("scroll", updateDropdownPosition, true);
      document.removeEventListener("mousedown", handleOutsideClick);
    };
  }, [isOpen, updateDropdownPosition, closeMenu]);

  /**
   * 选中某个变量项：
   * - "/" 触发模式：将 [triggerStart, cursor]（即 "/关键词"）整体替换为 "{{node.field}}"
   * - 按钮触发模式：在当前光标位置直接插入 "{{node.field}}"
   * 并在下一帧恢复光标到 "}}" 之后，保证连续输入体验丝滑。
   */
  const selectOption = useCallback(
    (option: VariableOption) => {
      const el = inputRef.current;
      const cursorPos = el?.selectionStart ?? value.length;
      const replaceStart = triggerStart !== null ? triggerStart : cursorPos;
      const replaceEnd = el?.selectionEnd ?? cursorPos;

      const before = value.slice(0, replaceStart);
      const after = value.slice(Math.max(replaceEnd, replaceStart));
      const nextValue = `${before}${option.template}${after}`;
      const nextCursorPos = before.length + option.template.length;

      onChange(nextValue);
      closeMenu();

      // requestAnimationFrame 等 React 把新 value 写回 DOM 后，再把光标精准定位到变量末尾
      requestAnimationFrame(() => {
        const target = inputRef.current;
        if (target) {
          target.focus();
          target.setSelectionRange(nextCursorPos, nextCursorPos);
        }
      });
    },
    [value, triggerStart, onChange, closeMenu],
  );

  /** 处理文本输入变化：检测是否刚输入 "/" 或正在输入 "/" 后的过滤关键字 */
  const handleInputChange = (e: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => {
    const nextVal = e.target.value;
    const cursor = e.target.selectionStart ?? nextVal.length;
    onChange(nextVal);

    if (triggerStart !== null) {
      // 已经处于 "/" 触发模式：检查 "/" 是否仍在原地且后续无空白字符
      if (cursor > triggerStart && nextVal[triggerStart] === "/") {
        const query = nextVal.slice(triggerStart + 1, cursor);
        if (!/\s/.test(query)) {
          setFilterQuery(query);
          setActiveIndex(0);
          return;
        }
      }
      closeMenu();
      return;
    }

    // 未打开菜单时：仅当用户本次操作新键入 "/" 才自动弹出（避免浏览已有 URL 时误弹出）
    if (nextVal.length > value.length && cursor > 0 && nextVal[cursor - 1] === "/") {
      setTriggerStart(cursor - 1);
      setManualOpen(false);
      setFilterQuery("");
      setActiveIndex(0);
    }
  };

  /** 键盘导航：↑ / ↓ 选变量、Enter / Tab 插入、Esc 关闭 */
  const handleKeyDown = (e: KeyboardEvent<HTMLInputElement | HTMLTextAreaElement>) => {
    if (!isOpen) return;

    if (e.key === "ArrowDown") {
      if (flatOptions.length === 0) return;
      e.preventDefault();
      setActiveIndex((prev) => (prev + 1) % flatOptions.length);
    } else if (e.key === "ArrowUp") {
      if (flatOptions.length === 0) return;
      e.preventDefault();
      setActiveIndex((prev) => (prev - 1 + flatOptions.length) % flatOptions.length);
    } else if (e.key === "Enter" || e.key === "Tab") {
      const selected = flatOptions[safeActiveIndex];
      if (selected) {
        e.preventDefault();
        selectOption(selected);
      }
    } else if (e.key === "Escape") {
      e.preventDefault();
      closeMenu();
    }
  };

  /** 手动点击 "{x}" 按钮打开/关闭变量选择器 */
  const toggleManualMenu = () => {
    if (isOpen) {
      closeMenu();
    } else {
      setTriggerStart(null);
      setManualOpen(true);
      setFilterQuery("");
      setActiveIndex(0);
      inputRef.current?.focus();
    }
  };

  return (
    <div className="space-y-1.5">
      {label !== undefined && (
        <div className="flex items-center justify-between gap-2">
          <Label className="flex items-center gap-1">{label}</Label>
          <button
            type="button"
            onMouseDown={(e) => e.preventDefault()}
            onClick={toggleManualMenu}
            title="点击插入变量，或在输入框内键入 / 快速唤起"
            className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <Braces className="h-3 w-3" />
            <span>/ 变量</span>
          </button>
        </div>
      )}

      <div className="relative">
        {multiline ? (
          <Textarea
            ref={(el) => {
              inputRef.current = el;
            }}
            rows={rows}
            placeholder={placeholder}
            value={value}
            onChange={handleInputChange}
            onKeyDown={handleKeyDown}
            className={className}
          />
        ) : (
          <Input
            ref={(el) => {
              inputRef.current = el;
            }}
            placeholder={placeholder}
            value={value}
            onChange={handleInputChange}
            onKeyDown={handleKeyDown}
            className={className}
          />
        )}
      </div>

      {/* Dify 风格变量下拉选择浮层（Portal 挂载到 body，避免被父容器裁剪） */}
      {isOpen &&
        dropdownRect &&
        createPortal(
          <div
            ref={menuRef}
            style={{
              position: "fixed",
              top: dropdownRect.top,
              left: dropdownRect.left,
              width: dropdownRect.width,
              transform: dropdownRect.openUpward ? "translateY(-100%)" : "none",
              zIndex: 9998,
            }}
            className="overflow-hidden rounded-lg border bg-popover text-popover-foreground shadow-xl"
          >
            <div className="flex items-center justify-between border-b bg-muted/40 px-2.5 py-1.5 text-[11px] text-muted-foreground">
              <span>
                {filterQuery ? `筛选变量：“${filterQuery}”` : "选择要引用的变量"}
              </span>
              <span className="opacity-75">↑↓ 切换 · Enter 插入</span>
            </div>

            <div className="max-h-64 overflow-y-auto p-1">
              {filteredGroups.length === 0 ? (
                <div className="px-3 py-4 text-center text-xs text-muted-foreground">
                  没有匹配的上游变量或系统变量
                </div>
              ) : (
                filteredGroups.map((group) => (
                  <div key={group.id} className="mb-1 last:mb-0">
                    {/* 分组标题：节点名 + nodeId（或系统全局变量 sys） */}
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

                    {/* 该分组下的字段选项 */}
                    {group.items.map((item) => {
                      const currentIdx = optionIndexMap.get(item.template) ?? 0;
                      const isActive = currentIdx === safeActiveIndex;
                      return (
                        <div
                          key={item.template}
                          role="option"
                          aria-selected={isActive}
                          onMouseEnter={() => setActiveIndex(currentIdx)}
                          // 阻止 mousedown 导致输入框失焦，确保 click 时能顺利写入
                          onMouseDown={(e) => e.preventDefault()}
                          onClick={() => selectOption(item)}
                          className={`flex cursor-pointer items-center justify-between gap-2 rounded-md px-2 py-1.5 text-xs transition-colors ${
                            isActive ? "bg-accent text-accent-foreground" : "hover:bg-accent/60"
                          }`}
                        >
                          <div className="flex min-w-0 items-center gap-1.5">
                            <span className="rounded bg-primary/10 px-1 font-mono text-[10px] font-semibold text-primary">
                              {"{x}"}
                            </span>
                            <span className="truncate font-mono text-xs">{item.field}</span>
                            {item.isFixed && (
                              <HelpTooltip
                                title={item.template}
                                content={item.description}
                                iconClassName="h-3 w-3"
                              />
                            )}
                          </div>
                          <span className="shrink-0 rounded bg-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
                            {item.type}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                ))
              )}
            </div>
          </div>,
          document.body,
        )}
    </div>
  );
}
