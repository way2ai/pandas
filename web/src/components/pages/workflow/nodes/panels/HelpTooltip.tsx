/**
 * 问号图标悬浮提示组件（HelpTooltip）
 *
 * 设计思想：
 * - 右侧配置面板使用 overflow-y-auto 滚动容器，普通 position: absolute 的提示框会被父容器裁切；
 * - 这里通过 React createPortal 把浮层挂载到 document.body，并用 fixed + getBoundingClientRect() 定位，
 *   确保在侧边栏和 React Flow 画布中都不会被遮挡或截断。
 */
import { HelpCircle } from "lucide-react";
import { useCallback, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

interface HelpTooltipProps {
  /** 可选加粗标题（如节点名称或变量模板） */
  title?: string;
  /** 提示正文内容（支持纯文本或 JSX） */
  content: ReactNode;
  /** 可选图标大小样式，默认 h-3.5 w-3.5 */
  iconClassName?: string;
}

interface TooltipCoords {
  top: number;
  left: number;
  placement: "top" | "bottom";
}

export function HelpTooltip({
  title,
  content,
  iconClassName = "h-3.5 w-3.5",
}: HelpTooltipProps) {
  const triggerRef = useRef<HTMLSpanElement | null>(null);
  const [coords, setCoords] = useState<TooltipCoords | null>(null);

  /** 计算浮层在视口中的安全坐标，避免超出左右边界或顶底边界 */
  const show = useCallback(() => {
    const el = triggerRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const tooltipWidth = 260;
    const margin = 12;

    // 水平居中对齐图标，同时限制在视口左右安全范围内
    const idealLeft = rect.left + rect.width / 2 - tooltipWidth / 2;
    const left = Math.max(margin, Math.min(idealLeft, window.innerWidth - tooltipWidth - margin));

    // 默认优先在上方弹出；如果距离顶部太近则自动翻转到下方
    const showBelow = rect.top < 120;
    setCoords({
      top: showBelow ? rect.bottom + 8 : rect.top - 8,
      left,
      placement: showBelow ? "bottom" : "top",
    });
  }, []);

  const hide = useCallback(() => {
    setCoords(null);
  }, []);

  return (
    <>
      <span
        ref={triggerRef}
        role="button"
        tabIndex={0}
        aria-label={title ? `查看 ${title} 说明` : "查看说明"}
        onMouseEnter={show}
        onMouseLeave={hide}
        onFocus={show}
        onBlur={hide}
        onClick={(e) => {
          // 阻止事件冒泡，避免在节点卡片或变量行里点击问号时误触外层选中/插入动作
          e.stopPropagation();
          if (coords) {
            hide();
          } else {
            show();
          }
        }}
        className="inline-flex shrink-0 cursor-help items-center text-muted-foreground/70 transition-colors hover:text-foreground focus:outline-none"
      >
        <HelpCircle className={iconClassName} />
      </span>

      {coords &&
        createPortal(
          <div
            style={{
              position: "fixed",
              top: coords.top,
              left: coords.left,
              width: 260,
              transform: coords.placement === "top" ? "translateY(-100%)" : "none",
              zIndex: 9999,
            }}
            className="pointer-events-none rounded-lg border bg-popover px-3 py-2 text-xs leading-relaxed text-popover-foreground shadow-lg"
          >
            {title && <div className="mb-1 font-semibold text-foreground">{title}</div>}
            <div className="text-muted-foreground">{content}</div>
          </div>,
          document.body,
        )}
    </>
  );
}
