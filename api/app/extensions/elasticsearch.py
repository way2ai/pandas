"""
Elasticsearch 8 异步扩展封装（节点运行轨迹 Trace 日志存储与检索）

核心架构设计要点：
1. 共享 httpx.AsyncClient 连接池：全原生 async/await 非阻塞 I/O，无需 asyncio.to_thread，
   复用了现有依赖（零新增第三方 SDK），在 FastAPI lifespan 启动时初始化、关闭时优雅释放；
2. 索引模板（Composable Index Template）+ 按月滚动索引（pandas-workflow-traces-YYYY.MM）：
   - 写多读少场景按月切分索引，单分片 0 副本适配单机开发，生产只需调整副本数；
   - 绑定 ILM（Index Lifecycle Management）策略，超过保留天数后由 ES 自动整索引删除，
     比逐条 DELETE 性能高出几个数量级且不会产生大量墓碑文档（tombstone）；
3. 中文分词（IK 插件）+ 防动态 Mapping 爆炸：
   - error_message / search_text 使用 ik_max_word（写入细粒度分词提高召回）+ ik_smart（查询粗粒度提高精准度）；
   - events 原始轨迹数组显式声明 {"type": "object", "enabled": false}：原样存入 _source 供详情页回放，
     但绝不对其内部任意用户 JSON 字段建倒排索引，彻底规避 ES 动态字段超限（mapping explosion）；
4. O(1) 主键直查：
   - PG 的 workflow_runs.trace_object_key 存 "{index_name}/{run_id}"；
   - 查看单次运行明细时直接 GET /{index_name}/_doc/{run_id}，走 _id 哈希路由直达分片，时间复杂度 O(1)。
"""

import datetime
import json
import logging
from typing import Any
from urllib.parse import quote

import httpx

from app.configs.settings import settings

logger = logging.getLogger(__name__)

# 全文检索提取文本上限（64KB）：避免超大节点输出把倒排索引撑爆，同时保留原始完整数据在 events 中
MAX_SEARCH_TEXT_LEN = 65536


def _extract_node_metadata(
    events: list[dict[str, Any]],
) -> tuple[list[str], list[str]]:
    """
    从轨迹事件列表中提取去重后的节点 ID 与节点类型列表（保持首次出现顺序）。

    参数:
        events: 节点运行轨迹事件列表（每项形如 {"event": ..., "ts": ..., "data": {...}}）

    返回:
        (node_ids, node_types) 二元组
    """
    node_ids: list[str] = []
    node_types: list[str] = []
    for item in events:
        data = item.get("data")
        if not isinstance(data, dict):
            continue
        node_id = data.get("node_id")
        if isinstance(node_id, str) and node_id:
            node_ids.append(node_id)
        node_type = data.get("node_type")
        if isinstance(node_type, str) and node_type:
            node_types.append(node_type)

    # Python 3.7+ dict 保证插入顺序，dict.fromkeys() 是 O(N) 保序去重的惯用写法
    return list(dict.fromkeys(node_ids)), list(dict.fromkeys(node_types))


def _extract_searchable_text(
    events: list[dict[str, Any]],
    error_message: str | None = None,
) -> str:
    """
    汇总节点输出与错误信息为纯文本，写入 ES 的 search_text 字段供 IK 中文分词器建立倒排索引。

    参数:
        events: 已脱敏的节点运行轨迹事件列表
        error_message: 工作流级别的错误信息（可选）

    返回:
        拼接并截断到 MAX_SEARCH_TEXT_LEN 以内的纯文本字符串
    """
    chunks: list[str] = []
    if error_message:
        chunks.append(error_message)

    for item in events:
        data = item.get("data")
        if not isinstance(data, dict):
            continue
        node_id = data.get("node_id")
        if isinstance(node_id, str) and node_id:
            chunks.append(node_id)
        err = data.get("error")
        if isinstance(err, str) and err:
            chunks.append(err)
        outputs = data.get("outputs")
        if outputs is not None:
            # ensure_ascii=False 保留中文原字，否则会被转义成 \u4e2d\u6587 导致 IK 分词器无法识别中文！
            chunks.append(json.dumps(outputs, ensure_ascii=False, default=str))

    merged = "\n".join(chunks)
    return merged[:MAX_SEARCH_TEXT_LEN]


class ElasticsearchTraceStorage:
    """
    基于 Elasticsearch 8 REST API 的工作流节点轨迹日志存储引擎。

    职责：
    - 启动时幂等初始化 ILM 自动清理策略与 IK 中文分词索引模板；
    - 运行结束/挂起/失败时异步写入结构化 Trace 文档；
    - 按 trace_object_key（"{index}/{run_id}"）O(1) 拉取轨迹明细；
    - 支持按工作空间、工作流、状态、时间区间与中文关键词检索轨迹。
    """

    def __init__(
        self,
        *,
        base_url: str | None = None,
        username: str | None = None,
        password: str | None = None,
        index_prefix: str | None = None,
        retention_days: int | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        """
        初始化 ES8 轨迹存储配置（延迟创建连接池，便于单测注入自定义 base_url 或 transport）。

        参数:
            base_url: ES8 服务地址，默认取 settings.ES_URL
            username: Basic Auth 用户名（开启安全认证时使用）
            password: Basic Auth 密码
            index_prefix: 索引前缀，默认取 settings.ES_TRACE_INDEX_PREFIX
            retention_days: ILM 日志保留天数，默认取 settings.ES_TRACE_RETENTION_DAYS
            timeout_seconds: HTTP 请求超时秒数，默认取 settings.ES_TIMEOUT_SECONDS
        """
        self._base_url = (base_url or settings.ES_URL).rstrip("/")
        self._username = settings.ES_USERNAME if username is None else username
        self._password = settings.ES_PASSWORD if password is None else password
        self._index_prefix = index_prefix or settings.ES_TRACE_INDEX_PREFIX
        self._retention_days = max(
            1,
            settings.ES_TRACE_RETENTION_DAYS
            if retention_days is None
            else retention_days,
        )
        self._timeout = (
            settings.ES_TIMEOUT_SECONDS if timeout_seconds is None else timeout_seconds
        )
        self._client: httpx.AsyncClient | None = None
        self._template_initialized = False

    def _get_client(self) -> httpx.AsyncClient:
        """
        获取或惰性创建共享的 httpx.AsyncClient（复用底层 TCP 连接池，避免每次请求重复三次握手）。

        返回:
            已配置 base_url、超时与可选认证信息的 httpx.AsyncClient 实例
        """
        if self._client is None or self._client.is_closed:
            auth = (
                httpx.BasicAuth(self._username, self._password)
                if self._username
                else None
            )
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                auth=auth,
                timeout=self._timeout,
                headers={"Content-Type": "application/json"},
            )
        return self._client

    def set_client(self, client: httpx.AsyncClient) -> None:
        """
        注入自定义 httpx.AsyncClient（主要用于单元测试注入 httpx.MockTransport）。

        参数:
            client: 自定义异步 HTTP 客户端实例
        """
        self._client = client

    async def close(self) -> None:
        """关闭底层 HTTP 连接池，在 FastAPI lifespan 退出阶段调用。"""
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    @property
    def ilm_policy_name(self) -> str:
        """返回 ILM 生命周期策略名称。"""
        return f"{self._index_prefix}-policy"

    @property
    def index_template_name(self) -> str:
        """返回 ES8 Composable Index Template 名称。"""
        return f"{self._index_prefix}-template"

    def build_index_name(self, now: datetime.datetime | None = None) -> str:
        """
        按当前 UTC 年月生成滚动索引名（例如 pandas-workflow-traces-2026.12）。

        参数:
            now: 指定 UTC 时间，默认取当前时间

        返回:
            按月滚动的 ES 索引名称
        """
        ts = now or datetime.datetime.now(datetime.UTC)
        return f"{self._index_prefix}-{ts.strftime('%Y.%m')}"

    def build_trace_key(
        self, run_id: str, now: datetime.datetime | None = None
    ) -> str:
        """
        生成存入 PG workflow_runs.trace_object_key 的定位键（格式："{index_name}/{run_id}"）。

        参数:
            run_id: 工作流运行 ID（同时作为 ES 文档 _id）
            now: 指定 UTC 时间，默认取当前时间

        返回:
            由索引名与文档 ID 组成的复合键
        """
        return f"{self.build_index_name(now)}/{run_id}"

    async def ensure_index_template(self) -> None:
        """
        幂等创建 ES8 ILM 自动过期策略与带 IK 中文分词的 Composable Index Template。
        若已初始化过则直接跳过（O(1) 布尔判断）。
        """
        if self._template_initialized:
            return

        client = self._get_client()

        # 1. 创建/更新 ILM 策略：写满或创建时间达到 retention_days 后自动整索引删除
        ilm_body = {
            "policy": {
                "phases": {
                    "hot": {"actions": {}},
                    "delete": {
                        "min_age": f"{self._retention_days}d",
                        "actions": {"delete": {}},
                    },
                }
            }
        }
        ilm_resp = await client.put(
            f"/_ilm/policy/{quote(self.ilm_policy_name, safe='')}",
            json=ilm_body,
        )
        if ilm_resp.status_code >= 400:
            raise RuntimeError(
                f"ES8 创建 ILM 策略失败: HTTP {ilm_resp.status_code} {ilm_resp.text}"
            )

        # 2. 创建/更新 Composable Index Template：匹配 pandas-workflow-traces-*
        template_body = {
            "index_patterns": [f"{self._index_prefix}-*"],
            "priority": 100,
            "template": {
                "settings": {
                    # 单节点开发 1 主分片 0 副本，集群健康状态保持 green
                    "number_of_shards": 1,
                    "number_of_replicas": 0,
                    "index.lifecycle.name": self.ilm_policy_name,
                },
                "mappings": {
                    "properties": {
                        # 精确匹配与聚合字段使用 keyword（不分词、走 doc_values 极速聚合）
                        "run_id": {"type": "keyword"},
                        "workspace_id": {"type": "keyword"},
                        "workflow_id": {"type": "keyword"},
                        "status": {"type": "keyword"},
                        "failed_node_id": {"type": "keyword"},
                        "node_ids": {"type": "keyword"},
                        "node_types": {"type": "keyword"},
                        # 耗时与 Token 统计字段使用 integer，支持范围筛选与 avg/percentile 聚合
                        "duration_ms": {"type": "integer"},
                        "total_steps": {"type": "integer"},
                        "total_tokens_in": {"type": "integer"},
                        "total_tokens_out": {"type": "integer"},
                        # 中文全文检索字段：写入用 ik_max_word 细粒度分词提高召回，搜索用 ik_smart 提高精准度
                        "error_message": {
                            "type": "text",
                            "analyzer": "ik_max_word",
                            "search_analyzer": "ik_smart",
                        },
                        "search_text": {
                            "type": "text",
                            "analyzer": "ik_max_word",
                            "search_analyzer": "ik_smart",
                        },
                        # 关键防坑！events 内含各节点任意结构的 outputs JSON：
                        # enabled: false 表示仅原样存在 _source 供详情查询返回，绝不建倒排索引，防止 mapping 爆炸
                        "events": {"type": "object", "enabled": False},
                        "created_at": {"type": "date"},
                        "updated_at": {"type": "date"},
                    }
                },
            },
        }
        tpl_resp = await client.put(
            f"/_index_template/{quote(self.index_template_name, safe='')}",
            json=template_body,
        )
        if tpl_resp.status_code >= 400:
            raise RuntimeError(
                f"ES8 创建索引模板失败: HTTP {tpl_resp.status_code} {tpl_resp.text}"
            )

        self._template_initialized = True

    async def save_trace(
        self,
        *,
        run_id: str,
        workspace_id: str,
        workflow_id: str,
        status: str,
        events: list[dict[str, Any]],
        duration_ms: int = 0,
        total_steps: int = 0,
        total_tokens_in: int = 0,
        total_tokens_out: int = 0,
        failed_node_id: str | None = None,
        error_message: str | None = None,
        trace_key: str | None = None,
    ) -> str:
        """
        将单次工作流运行的节点轨迹文档幂等写入（Upsert）ES8。

        参数:
            run_id: 运行实例 UUID 字符串（作为 ES 文档 _id，支持挂起恢复/失败重试幂等覆盖）
            workspace_id: 所属工作空间 ID（多租户隔离过滤键）
            workflow_id: 所属工作流 ID
            status: 运行状态（succeeded / failed / waiting_human / cancelled）
            events: 已脱敏的节点轨迹事件列表
            duration_ms: 本次执行耗时（毫秒）
            total_steps: 总执行步数
            total_tokens_in: 总输入 Token 数
            total_tokens_out: 总输出 Token 数
            failed_node_id: 失败节点 ID（成功时为 None）
            error_message: 异常信息（成功时为 None）
            trace_key: 可选既有定位键 "{index}/{run_id}"，不传则按当前年月生成

        返回:
            写入后的定位键 "{index_name}/{run_id}"，用于回写 PG workflow_runs.trace_object_key
        """
        await self.ensure_index_template()

        now = datetime.datetime.now(datetime.UTC)
        now_iso = now.isoformat()
        if trace_key and "/" in trace_key:
            index_name, doc_id = trace_key.rsplit("/", 1)
        else:
            index_name = self.build_index_name(now)
            doc_id = run_id

        node_ids, node_types = _extract_node_metadata(events)
        doc = {
            "run_id": run_id,
            "workspace_id": workspace_id,
            "workflow_id": workflow_id,
            "status": status,
            "duration_ms": duration_ms,
            "total_steps": total_steps,
            "total_tokens_in": total_tokens_in,
            "total_tokens_out": total_tokens_out,
            "failed_node_id": failed_node_id,
            "error_message": error_message,
            "node_ids": node_ids,
            "node_types": node_types,
            "search_text": _extract_searchable_text(events, error_message),
            "events": events,
            "created_at": now_iso,
            "updated_at": now_iso,
        }

        client = self._get_client()
        resp = await client.put(
            f"/{quote(index_name, safe='')}/_doc/{quote(doc_id, safe='')}",
            json=doc,
        )
        if resp.status_code not in (200, 201):
            raise RuntimeError(
                f"ES8 写入运行轨迹失败: HTTP {resp.status_code} {resp.text}"
            )
        return f"{index_name}/{doc_id}"

    async def load_trace(self, trace_key: str) -> dict[str, Any] | None:
        """
        按 trace_object_key（"{index_name}/{run_id}"）从 ES8 做 O(1) 主键直查，返回前端所需的轨迹结构。

        参数:
            trace_key: PG 中保存的 ES 定位键，格式为 "{index_name}/{run_id}"

        返回:
            形如 {"run_id": ..., "events": [...]} 的字典；若文档不存在或已被 ILM 清理则返回 None
        """
        if not trace_key or "/" not in trace_key:
            return None

        index_name, doc_id = trace_key.rsplit("/", 1)
        client = self._get_client()
        resp = await client.get(
            f"/{quote(index_name, safe='')}/_doc/{quote(doc_id, safe='')}",
        )
        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            raise RuntimeError(
                f"ES8 读取运行轨迹失败: HTTP {resp.status_code} {resp.text}"
            )

        payload = resp.json()
        if not payload.get("found"):
            return None
        source = payload.get("_source") or {}
        return {
            "run_id": source.get("run_id", doc_id),
            "events": source.get("events", []),
        }

    async def search_traces(
        self,
        *,
        workspace_id: str,
        workflow_id: str | None = None,
        keyword: str | None = None,
        status: str | None = None,
        start_time: datetime.datetime | None = None,
        end_time: datetime.datetime | None = None,
        size: int = 20,
    ) -> list[dict[str, Any]]:
        """
        跨月检索工作流运行轨迹（支持 IK 中文关键词全文检索 + 多条件精确过滤 + 时间倒序）。

        参数:
            workspace_id: 工作空间 ID（必填，强制租户隔离）
            workflow_id: 可选工作流 ID
            keyword: 可选中文/英文搜索关键词（命中 search_text 或 error_message）
            status: 可选运行状态过滤
            start_time: 可选起始时间（UTC）
            end_time: 可选截止时间（UTC）
            size: 返回条数上限（默认 20，最大 100）

        返回:
            命中的轨迹摘要列表（自动剔除大字段 events 与 search_text 防止 OOM）
        """
        filters: list[dict[str, Any]] = [{"term": {"workspace_id": workspace_id}}]
        if workflow_id:
            filters.append({"term": {"workflow_id": workflow_id}})
        if status:
            filters.append({"term": {"status": status}})
        if start_time is not None or end_time is not None:
            time_range: dict[str, str] = {}
            if start_time is not None:
                time_range["gte"] = start_time.isoformat()
            if end_time is not None:
                time_range["lte"] = end_time.isoformat()
            filters.append({"range": {"created_at": time_range}})

        # filter 上下文不算相关性分（BM25）且会被 ES 自动缓存；must 上下文才算关键词相关性
        bool_query: dict[str, Any] = {"filter": filters}
        if keyword and keyword.strip():
            bool_query["must"] = [
                {
                    "multi_match": {
                        "query": keyword.strip(),
                        "fields": ["error_message^2", "search_text"],
                    }
                }
            ]

        body = {
            "size": max(1, min(size, 100)),
            "_source": {"excludes": ["events", "search_text"]},
            "query": {"bool": bool_query},
            "sort": [{"created_at": {"order": "desc"}}],
        }

        client = self._get_client()
        resp = await client.post(
            f"/{quote(self._index_prefix, safe='')}-*/_search",
            json=body,
        )
        # 尚未写入任何轨迹索引时，通配符检索可能返回 404 index_not_found_exception，返回空列表即可
        if resp.status_code == 404:
            return []
        if resp.status_code >= 400:
            raise RuntimeError(
                f"ES8 检索运行轨迹失败: HTTP {resp.status_code} {resp.text}"
            )

        hits = resp.json().get("hits", {}).get("hits", [])
        return [hit.get("_source", {}) for hit in hits]


# 全局单例 ES8 轨迹存储实例
es_trace_storage = ElasticsearchTraceStorage()


async def init_elasticsearch() -> None:
    """
    在 FastAPI 启动阶段初始化 ES8 连接池并幂等确保 ILM 策略与索引模板就绪。
    若本地开发阶段 ES8 容器尚未启动，仅记录警告日志而不阻断整个 API 启动，首次写入时会再尝试初始化。
    """
    try:
        await es_trace_storage.ensure_index_template()
        logger.info(
            "Elasticsearch 8 轨迹索引模板与 ILM 策略已就绪: prefix=%s retention=%dd",
            settings.ES_TRACE_INDEX_PREFIX,
            settings.ES_TRACE_RETENTION_DAYS,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Elasticsearch 8 启动初始化失败（将在首次写入轨迹时重试）: %s", exc
        )


async def close_elasticsearch() -> None:
    """在 FastAPI 关闭阶段释放 ES8 底层 HTTP 连接池。"""
    await es_trace_storage.close()
