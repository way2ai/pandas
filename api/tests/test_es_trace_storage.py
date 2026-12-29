"""
Elasticsearch 8 节点运行轨迹存储（ElasticsearchTraceStorage）与 runner 写入链路单元测试。

通过 httpx.MockTransport 在纯内存拦截 HTTP 请求，无需依赖真实 ES8 容器即可验证：
1. ILM 生命周期策略与 IK 中文分词索引模板（含 events.enabled=false 防 mapping 爆炸）的幂等初始化；
2. 轨迹写入（PUT /{index}/_doc/{run_id}）与 O(1) 主键读取（GET /{index}/_doc/{run_id}）；
3. 跨月通配符检索（filter 精确过滤 + IK 中文关键词 multi_match + 剔除大字段防 OOM）；
4. runner._persist_trace_to_es 敏感头脱敏与 ES 异常兜底保护。
"""

import asyncio
import datetime
import json
from typing import Any

import httpx

from app.extensions.elasticsearch import ElasticsearchTraceStorage
from app.modules.workflow.engine import runner


def _make_mock_storage(
    handler: Any,
    *,
    index_prefix: str = "pandas-workflow-traces",
    retention_days: int = 30,
) -> ElasticsearchTraceStorage:
    """
    构造注入了 httpx.MockTransport 的 ElasticsearchTraceStorage 测试实例。

    参数:
        handler: 接收 httpx.Request 并返回 httpx.Response 的回调函数
        index_prefix: 测试用索引前缀
        retention_days: 测试用 ILM 保留天数

    返回:
        使用内存 Mock 传输层的 ElasticsearchTraceStorage 实例
    """
    storage = ElasticsearchTraceStorage(
        base_url="http://es-test:9200",
        index_prefix=index_prefix,
        retention_days=retention_days,
    )
    storage.set_client(
        httpx.AsyncClient(
            base_url="http://es-test:9200",
            transport=httpx.MockTransport(handler),
            headers={"Content-Type": "application/json"},
        )
    )
    return storage


def test_ensure_index_template_and_ilm_policy() -> None:
    """验证 ILM 定期清理策略与带 IK 分词器的 Composable Index Template 创建及幂等性"""
    recorded: list[tuple[str, str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else {}
        recorded.append((request.method, request.url.path, body))
        return httpx.Response(200, json={"acknowledged": True})

    async def _run() -> None:
        storage = _make_mock_storage(handler, retention_days=14)
        await storage.ensure_index_template()
        # 二次调用应直接命中内存标志位，不再发网络请求
        await storage.ensure_index_template()
        await storage.close()

    asyncio.run(_run())

    assert len(recorded) == 2
    ilm_method, ilm_path, ilm_body = recorded[0]
    assert ilm_method == "PUT"
    assert ilm_path == "/_ilm/policy/pandas-workflow-traces-policy"
    assert ilm_body["policy"]["phases"]["delete"]["min_age"] == "14d"

    tpl_method, tpl_path, tpl_body = recorded[1]
    assert tpl_method == "PUT"
    assert tpl_path == "/_index_template/pandas-workflow-traces-template"
    assert tpl_body["index_patterns"] == ["pandas-workflow-traces-*"]
    props = tpl_body["template"]["mappings"]["properties"]
    assert props["search_text"]["analyzer"] == "ik_max_word"
    assert props["search_text"]["search_analyzer"] == "ik_smart"
    assert props["error_message"]["analyzer"] == "ik_max_word"
    assert props["events"] == {"type": "object", "enabled": False}


def test_save_and_load_trace_roundtrip() -> None:
    """验证轨迹写入 ES8 与按 trace_object_key 做 O(1) 读取的完整闭环"""
    docs: dict[tuple[str, str], dict[str, Any]] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith(("/_ilm/", "/_index_template/")):
            return httpx.Response(200, json={"acknowledged": True})
        if request.method == "PUT" and "/_doc/" in path:
            index_name, doc_id = path.lstrip("/").split("/_doc/", 1)
            docs[(index_name, doc_id)] = json.loads(request.content.decode("utf-8"))
            return httpx.Response(201, json={"result": "created"})
        if request.method == "GET" and "/_doc/" in path:
            index_name, doc_id = path.lstrip("/").split("/_doc/", 1)
            doc = docs.get((index_name, doc_id))
            if doc is None:
                return httpx.Response(404, json={"found": False})
            return httpx.Response(200, json={"found": True, "_source": doc})
        return httpx.Response(400, json={"error": f"unexpected {request.method} {path}"})

    sample_events = [
        {
            "event": "node_started",
            "ts": 1798500000,
            "data": {"run_id": "run-1", "node_id": "start_1", "node_type": "start"},
        },
        {
            "event": "node_finished",
            "ts": 1798500001,
            "data": {
                "run_id": "run-1",
                "node_id": "llm_1",
                "node_type": "llm",
                "outputs": {"text": "你好，这是中文工作流测试输出"},
                "duration_ms": 320,
            },
        },
    ]

    async def _run() -> None:
        storage = _make_mock_storage(handler)
        trace_key = await storage.save_trace(
            run_id="run-1",
            workspace_id="ws-1",
            workflow_id="wf-1",
            status="succeeded",
            events=sample_events,
            duration_ms=450,
            total_steps=2,
            total_tokens_in=50,
            total_tokens_out=80,
        )
        assert trace_key.endswith("/run-1")
        assert trace_key.startswith("pandas-workflow-traces-")

        # 校验写入 ES8 的结构化与全文检索字段
        index_name, doc_id = trace_key.rsplit("/", 1)
        stored = docs[(index_name, doc_id)]
        assert stored["node_ids"] == ["start_1", "llm_1"]
        assert stored["node_types"] == ["start", "llm"]
        assert "中文工作流测试输出" in stored["search_text"]
        assert stored["duration_ms"] == 450

        # 校验 O(1) 读取返回前端兼容结构
        loaded = await storage.load_trace(trace_key)
        assert loaded == {"run_id": "run-1", "events": sample_events}

        # 不存在的文档返回 None
        missing = await storage.load_trace(f"{index_name}/not-exist")
        assert missing is None
        await storage.close()

    asyncio.run(_run())


def test_search_traces_builds_filter_and_ik_query() -> None:
    """验证跨月检索 DSL：租户 filter + 时间范围 + 中文关键词 multi_match + 排除大字段"""
    captured_query: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_query
        if request.method == "POST" and request.url.path == "/pandas-workflow-traces-*/_search":
            captured_query = json.loads(request.content.decode("utf-8"))
            return httpx.Response(
                200,
                json={
                    "hits": {
                        "hits": [
                            {
                                "_source": {
                                    "run_id": "run-err",
                                    "status": "failed",
                                    "duration_ms": 120,
                                    "error_message": "上游接口超时",
                                }
                            }
                        ]
                    }
                },
            )
        return httpx.Response(404, json={})

    async def _run() -> None:
        storage = _make_mock_storage(handler)
        start = datetime.datetime(2026, 12, 1, tzinfo=datetime.UTC)
        end = datetime.datetime(2026, 12, 29, tzinfo=datetime.UTC)
        hits = await storage.search_traces(
            workspace_id="ws-1",
            workflow_id="wf-1",
            keyword="接口超时",
            status="failed",
            start_time=start,
            end_time=end,
            size=10,
        )
        assert len(hits) == 1
        assert hits[0]["run_id"] == "run-err"
        await storage.close()

    asyncio.run(_run())

    assert captured_query["_source"] == {"excludes": ["events", "search_text"]}
    bool_q = captured_query["query"]["bool"]
    assert {"term": {"workspace_id": "ws-1"}} in bool_q["filter"]
    assert {"term": {"workflow_id": "wf-1"}} in bool_q["filter"]
    assert {"term": {"status": "failed"}} in bool_q["filter"]
    assert bool_q["must"][0]["multi_match"]["query"] == "接口超时"


def test_runner_persist_trace_masks_sensitive_and_handles_failure() -> None:
    """验证 runner._persist_trace_to_es 会脱敏敏感请求头，且 ES 故障时优雅降级返回 None"""
    saved_docs: list[dict[str, Any]] = []

    def ok_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith(("/_ilm/", "/_index_template/")):
            return httpx.Response(200, json={"acknowledged": True})
        if request.method == "PUT" and "/_doc/" in request.url.path:
            saved_docs.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(201, json={"result": "created"})
        return httpx.Response(400, json={})

    def fail_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="es down")

    original_storage = runner.es_trace_storage
    try:
        runner.es_trace_storage = _make_mock_storage(ok_handler)
        trace_key = asyncio.run(
            runner._persist_trace_to_es(
                run_id="run-sec",
                workspace_id="ws-1",
                workflow_id="wf-1",
                status="succeeded",
                trace_events=[
                    {
                        "event": "node_finished",
                        "ts": 1798500001,
                        "data": {
                            "node_id": "http_1",
                            "outputs": {
                                "headers": {
                                    "Authorization": "Bearer secret-token",
                                    "X-API-Key": "sk-123456",
                                    "Content-Type": "application/json",
                                }
                            },
                        },
                    }
                ],
                duration_ms=88,
            )
        )
        assert trace_key is not None and trace_key.endswith("/run-sec")
        headers = saved_docs[0]["events"][0]["data"]["outputs"]["headers"]
        assert headers["Authorization"] == "***"
        assert headers["X-API-Key"] == "***"
        assert headers["Content-Type"] == "application/json"

        # 模拟 ES 不可用：不抛异常，安全返回 None
        runner.es_trace_storage = _make_mock_storage(fail_handler)
        failed_key = asyncio.run(
            runner._persist_trace_to_es(
                run_id="run-down",
                workspace_id="ws-1",
                workflow_id="wf-1",
                status="failed",
                trace_events=[],
                duration_ms=10,
                error_message="node boom",
            )
        )
        assert failed_key is None
    finally:
        runner.es_trace_storage = original_storage
