import json
import re
from typing import Any

# 匹配 {{ node_id.field.sub_field }}，分组 1 是完整路径，如 "llm_1.usage.total_tokens"
TEMPLATE_PATTERN = re.compile(r"\{\{\s*([a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)+)\s*\}\}")


def resolve_path(node_outputs: dict[str, Any], path: str) -> Any:
    """
    按点号路径从 node_outputs 嵌套字典中安全取值（不抛 KeyError）。

    参数:
        node_outputs: 所有已执行节点的输出字典，如 {"start_1": {"score": 85}}
        path: 点号分隔的路径字符串，如 "start_1.score" 或 "llm_1.usage.total_tokens"

    返回:
        找到的目标值（保留原始类型）；若路径中途不存在则返回 None
    """
    # 按 "." 拆分路径，时间复杂度 O(k)，k 为路径深度（通常 2~3 层）
    parts = path.split(".")
    curr: Any = node_outputs

    for key in parts:
        # 只有当前层是 dict 且包含这个 key 时才继续往下钻
        if isinstance(curr, dict) and key in curr:
            curr = curr[key]
        else:
            return None

    return curr


def render_template(template: str, node_outputs: dict[str, Any]) -> Any:
    """
    将模板字符串中的 {{node_id.field}} 替换为真实值。
    - 如果整个字符串恰好只是一个变量引用（如 "{{start_1.score}}"），直接返回原始类型（如 int 85）；
    - 如果是混合文本（如 "得分：{{start_1.score}}"），将每个占位符转为字符串后拼接返回。

    参数:
        template: 包含或不包含 {{...}} 的模板字符串
        node_outputs: 所有已执行节点的输出字典

    返回:
        替换后的结果（纯引用时保留原类型，混合文本时返回 str）
    """
    # fullmatch() 检查“整个字符串从头到尾”是否刚好匹配这 1 个占位符；
    # 匹配成功返回 Match 对象，失败返回 None
    match = TEMPLATE_PATTERN.fullmatch(template.strip())
    if match is not None:
        # match.group(1) 取出正则里第 1 对括号 (...) 捕获到的路径，如 "start_1.score"
        return resolve_path(node_outputs, match.group(1))

    # 内部回调函数：re.sub 每在字符串里找到一个 {{...}}，就会把该次匹配的 Match 对象传进来调用它
    def _replace(m: re.Match[str]) -> str:
        val = resolve_path(node_outputs, m.group(1))
        if val is None:
            # 变量不存在时替换成空字符串，避免把 "None" 四个字母拼进 Prompt 里
            return ""
        # isinstance 第二参数可以传类型元组 (dict, list)，表示“是字典或列表之一”
        if isinstance(val, (dict, list)):
            # ensure_ascii=False 保证中文正常输出，不被转义成 \u4e2d\u6587
            return json.dumps(val, ensure_ascii=False)
        # 其余类型（int / float / bool / str）统一转成字符串拼回去
        return str(val)

    # sub(回调, 原字符串)：扫描整个 template，把每一处匹配都替换成 _replace 的返回值
    # 时间复杂度 O(N)，N 为模板字符串长度
    return TEMPLATE_PATTERN.sub(_replace, template)


def render_value(value: Any, node_outputs: dict[str, Any]) -> Any:
    """
    递归渲染任意配置值（字符串、嵌套字典、列表）中的 {{node_id.field}} 占位符。

    参数:
        value: 待渲染的任意对象（如 HTTP 节点的 headers 字典、JSON body 等）
        node_outputs: 所有已执行节点的输出字典

    返回:
        渲染后的新对象（不修改原配置对象）
    """
    if isinstance(value, str):
        return render_template(value, node_outputs)
    if isinstance(value, dict):
        # 字典推导式：保留原 key，对每个 value 递归调用 render_value，生成全新字典
        return {k: render_value(v, node_outputs) for k, v in value.items()}
    if isinstance(value, list):
        # 列表推导式：对列表里的每一项递归调用 render_value，生成全新列表
        return [render_value(item, node_outputs) for item in value]
    # int / float / bool / None 等基础类型无需渲染，原样返回
    return value
