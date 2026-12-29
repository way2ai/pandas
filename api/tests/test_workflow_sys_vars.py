"""
工作流系统全局变量（sys.workflow_id / sys.conversation_id / sys.workflow_run_id）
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
    """合法的 {{sys.workflow_id}} / {{sys.conversation_id}} / {{sys.workflow_run_id}} 必须通过静态校验"""
    raw = _build_base_graph(
        "wf={{sys.workflow_id}}, conv={{sys.conversation_id}}, run={{sys.workflow_run_id}}"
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
        "wf={{sys.workflow_id}}|conv={{sys.conversation_id}}|run={{sys.workflow_run_id}}"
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
                        "conversation_id": "conv-999",
                        "workflow_run_id": "run-123",
                    }
                },
                "step_count": 0,
                "final_output": {},
            }
        )
    )
    assert final_state["final_output"] == {
        "out_text": "wf=wf-001|conv=conv-999|run=run-123"
    }


def test_validate_conversation_variables() -> None:
    """已声明的 {{conversation.third_party_user_id}} 应通过校验，未声明的应拦截"""
    raw = _build_base_graph("uid={{conversation.third_party_user_id}}")
    raw["conversation_variables"] = [
        {
            "name": "third_party_user_id",
            "type": "string",
            "default_value": "",
            "description": "第三方用户 ID",
        }
    ]
    ok_res = validate_graph(raw)
    assert ok_res.valid is True, f"预期通过校验，实际报错：{ok_res.errors}"

    # 未声明的会话变量必须报错
    bad_raw = _build_base_graph("bad={{conversation.not_declared}}")
    bad_res = validate_graph(bad_raw)
    assert bad_res.valid is False
    assert any("未定义的会话变量" in err.message for err in bad_res.errors)

    # 节点 ID 禁止使用保留字 conversation
    reserved_raw = _build_base_graph("ok", start_id="conversation")
    reserved_res = validate_graph(reserved_raw)
    assert reserved_res.valid is False
    assert any("保留关键字" in err.message for err in reserved_res.errors)


def test_runtime_renders_conversation_variables() -> None:
    """运行期注入 node_outputs['conversation'] 后，节点能正确渲染会话变量"""
    raw = _build_base_graph(
        "uid={{conversation.third_party_user_id}}|conv={{sys.conversation_id}}"
    )
    raw["conversation_variables"] = [
        {"name": "third_party_user_id", "type": "string", "default_value": "guest"}
    ]
    dsl = GraphDSL.model_validate(raw)
    graph = compile_graph(dsl, NodeContext(run_id="run-456"))

    final_state = asyncio.run(
        graph.ainvoke(
            {
                "inputs": {},
                "node_outputs": {
                    "sys": {
                        "workflow_id": "wf-001",
                        "conversation_id": "conv-777",
                        "workflow_run_id": "run-456",
                    },
                    "conversation": {"third_party_user_id": "u_third_999"},
                },
                "step_count": 0,
                "final_output": {},
            }
        )
    )
    assert final_state["final_output"] == {
        "out_text": "uid=u_third_999|conv=conv-777"
    }


def test_userinput_and_startinput_validation_and_runtime() -> None:
    """校验与运行期渲染 {{userinput.query}} 和 {{startinput.files}}"""
    raw = _build_base_graph("q={{userinput.query}}|files={{startinput.files}}")
    ok_res = validate_graph(raw)
    assert ok_res.valid is True, f"预期通过校验，实际报错：{ok_res.errors}"

    bad_raw = _build_base_graph("bad={{userinput.not_exist}}")
    bad_res = validate_graph(bad_raw)
    assert bad_res.valid is False
    assert any("不存在的输入变量" in err.message for err in bad_res.errors)

    dsl = GraphDSL.model_validate(raw)
    graph = compile_graph(dsl, NodeContext(run_id="run-789"))
    builtin_input = {
        "query": "请总结附件",
        "files": [{"file_id": "f1", "filename": "report.pdf"}],
    }
    final_state = asyncio.run(
        graph.ainvoke(
            {
                "inputs": builtin_input,
                "node_outputs": {
                    "userinput": builtin_input,
                    "startinput": builtin_input,
                },
                "step_count": 0,
                "final_output": {},
            }
        )
    )
    assert "q=请总结附件" in final_state["final_output"]["out_text"]
    assert "report.pdf" in final_state["final_output"]["out_text"]


def test_condition_if_elif_else_and_multi_rules() -> None:
    """测试条件节点 IF + ELIF + ELSE 顺序短路匹配及单分支多条件 AND/OR 逻辑"""
    raw = {
        "version": "1.0",
        "nodes": [
            {
                "id": "start_1",
                "label": "开始",
                "type": "start",
                "position": {"x": 0, "y": 0},
                "data": {"config": {"variables": [{"name": "score", "type": "number"}, {"name": "vip", "type": "boolean"}]}},
            },
            {
                "id": "cond_1",
                "label": "条件分支",
                "type": "condition",
                "position": {"x": 200, "y": 0},
                "data": {
                    "config": {
                        "branches": [
                            {
                                "handle_id": "if",
                                "logical_operator": "and",
                                "conditions": [
                                    {"variable": "{{start_1.score}}", "operator": "gte", "value": 90},
                                    {"variable": "{{start_1.vip}}", "operator": "eq", "value": True},
                                ],
                            },
                            {
                                "handle_id": "elif_1",
                                "logical_operator": "or",
                                "conditions": [
                                    {"variable": "{{start_1.score}}", "operator": "gte", "value": 60},
                                    {"variable": "{{start_1.vip}}", "operator": "eq", "value": True},
                                ],
                            },
                        ],
                        "default_handle": "else",
                    }
                },
            },
            {"id": "end_if", "label": "IF结束", "type": "end", "position": {"x": 450, "y": 0}, "data": {"config": {"out_text": "hit_if"}}},
            {"id": "end_elif", "label": "ELIF结束", "type": "end", "position": {"x": 450, "y": 100}, "data": {"config": {"out_text": "hit_elif"}}},
            {"id": "end_else", "label": "ELSE结束", "type": "end", "position": {"x": 450, "y": 200}, "data": {"config": {"out_text": "hit_else"}}},
        ],
        "edges": [
            {"id": "e1", "source": "start_1", "target": "cond_1"},
            {"id": "e2", "source": "cond_1", "sourceHandle": "if", "target": "end_if"},
            {"id": "e3", "source": "cond_1", "sourceHandle": "elif_1", "target": "end_elif"},
            {"id": "e4", "source": "cond_1", "sourceHandle": "else", "target": "end_else"},
        ],
    }

    assert validate_graph(raw).valid is True
    dsl = GraphDSL.model_validate(raw)
    graph = compile_graph(dsl, NodeContext(run_id="run-cond"))

    def _run(inputs: dict) -> str:
        st = asyncio.run(
            graph.ainvoke(
                {"inputs": inputs, "node_outputs": {}, "step_count": 0, "final_output": {}}
            )
        )
        return st["final_output"]["out_text"]

    # 同时满足 score>=90 且 vip=True -> 命中 IF（并短路不再走 ELIF）
    assert _run({"score": 95, "vip": True}) == "hit_if"
    # score=95 但 vip=False -> 不满足 IF 的 AND，落入 ELIF 的 OR（score>=60 满足）
    assert _run({"score": 95, "vip": False}) == "hit_elif"
    # score=40 且 vip=False -> 均不满足，落入 ELSE
    assert _run({"score": 40, "vip": False}) == "hit_else"
