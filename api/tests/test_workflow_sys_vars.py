"""
工作流系统全局变量（sys.workflow_id / sys.session_id / sys.workflow_run_id）
静态校验与运行期渲染单元测试。
"""

import asyncio

from app.modules.workflow.engine.compiler import compile_graph
from app.modules.workflow.engine.nodes import NodeContext
from app.modules.workflow.engine.validator import GraphDSL, validate_graph


def _build_base_graph(out_text: str, start_id: str = "start_1") -> dict:
    """构造最小可执行 Start -> End 画布 DSL，便于聚焦测试模板引用与运行渲染。"""
    return {
        "version": "1.0",
        "nodes": [
            {
                "id": start_id,
                "label": "开始",
                "type": "start",
                "position": {"x": 0, "y": 0},
                "data": {"config": {"variables": []}},
            },
            {
                "id": "end_1",
                "label": "结束",
                "type": "end",
                "position": {"x": 300, "y": 0},
                "data": {"config": {"out_text": out_text}},
            },
        ],
        "edges": [
            {
                "id": "e1",
                "source": start_id,
                "target": "end_1",
            }
        ],
    }


def test_validate_allows_system_global_variables() -> None:
    """合法的 {{sys.workflow_id}} / {{sys.session_id}} / {{sys.workflow_run_id}} 必须通过静态校验"""
    raw = _build_base_graph(
        "wf={{sys.workflow_id}}, sess={{sys.session_id}}, run={{sys.workflow_run_id}}"
    )
    res = validate_graph(raw)
    assert res.valid is True, f"预期通过校验，实际报错：{res.errors}"
    assert res.errors == []


def test_validate_rejects_unknown_system_variable() -> None:
    """引用未定义的系统变量（如 {{sys.not_exist}}）必须被静态校验拦截"""
    raw = _build_base_graph("bad={{sys.not_exist}}")
    res = validate_graph(raw)
    assert res.valid is False
    assert any("不存在的系统全局变量" in err.message for err in res.errors)


def test_validate_rejects_reserved_sys_node_id() -> None:
    """普通节点不允许占用保留命名空间 ID 'sys'"""
    raw = _build_base_graph("ok", start_id="sys")
    res = validate_graph(raw)
    assert res.valid is False
    assert any("保留关键字" in err.message for err in res.errors)


def test_runtime_renders_system_global_variables() -> None:
    """运行期注入 node_outputs['sys'] 后，下游节点能够正确渲染 3 个系统全局变量"""
    raw = _build_base_graph(
        "wf={{sys.workflow_id}}|sess={{sys.session_id}}|run={{sys.workflow_run_id}}"
    )
    dsl = GraphDSL.model_validate(raw)
    ctx = NodeContext(run_id="run-123")
    graph = compile_graph(dsl, ctx)

    final_state = asyncio.run(
        graph.ainvoke(
            {
                "inputs": {},
                "node_outputs": {
                    "sys": {
                        "workflow_id": "wf-001",
                        "session_id": "sess-999",
                        "workflow_run_id": "run-123",
                    }
                },
                "step_count": 0,
                "final_output": {},
            }
        )
    )
    assert final_state["final_output"] == {
        "out_text": "wf=wf-001|sess=sess-999|run=run-123"
    }
