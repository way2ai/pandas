# ipaddress：Python 标准库，专门判断 IP 是否属于内网/回环/保留网段
import ipaddress
import json

# socket：用于将域名解析为真实 IP 地址（DNS 解析）
import socket
from typing import Any, Literal

# urlparse：标准库 URL 解析工具
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, Field, field_validator

from app.extensions.storage import workflow_file_storage
from app.modules.workflow.engine.template import render_template, render_value

from .base_node import BaseNode


class HttpKeyValueItem(BaseModel):
    """
    HTTP 通用键值对条目（用于 HEADERS、PARAMS、x-www-form-urlencoded 请求体）。
    使用列表而非 dict 存储的好处：保留用户输入顺序、允许同名 Query 参数（如 ?tag=a&tag=b）、
    且键名本身也支持 {{node.field}} 模板变量渲染。
    """

    key: str = ""
    value: str = ""


class HttpFormDataItem(BaseModel):
    """
    HTTP multipart/form-data 单行字段配置：
    - type == "text"：普通文本字段，value 支持 {{...}} 变量插值；
    - type == "file"：文件上传字段，value 只能引用输出为文件类型的变量（如 {{startinput.files}}）。
    """

    key: str = ""
    # Literal 充当轻量枚举：限定字段类型只能是 "text" 或 "file"，非法值会被 Pydantic 直接拦截
    type: Literal["text", "file"] = "text"
    value: str = ""


class HttpNodeConfig(BaseModel):
    """
    HTTP 请求节点配置模型（参考 Dify HTTP 节点，同时向下兼容历史 dict 格式的 headers / query_params）。
    """

    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"] = "GET"
    url: str = Field(..., min_length=1)
    # 兼容新格式 list[HttpKeyValueItem] 与旧格式 dict[str, str]（校验器会自动归一化为 list）
    headers: list[HttpKeyValueItem] = Field(default_factory=list)
    query_params: list[HttpKeyValueItem] = Field(default_factory=list)
    body_type: Literal[
        "none", "form-data", "x-www-form-urlencoded", "json", "raw", "binary"
    ] = "none"
    # body 形态随 body_type 变化：
    # - none: None
    # - form-data: list[HttpFormDataItem]（或兼容 dict）
    # - x-www-form-urlencoded: list[HttpKeyValueItem]（或兼容 dict）
    # - json / raw: str（支持 {{...}} 模板）
    # - binary: str（单文件变量引用模板，如 "{{startinput.files}}"）
    body: Any = Field(default=None)
    # 是否校验证书（对应 Dify 面板底部的「验证 SSL 证书」开关，默认开启保证安全）
    verify_ssl: bool = True
    timeout_sec: int = Field(default=30, ge=1, le=120)

    @field_validator("headers", "query_params", mode="before")
    @classmethod
    def _normalize_kv_list(cls, v: Any) -> list[dict[str, str]]:
        """
        向后兼容归一化器（mode="before" 表示在 Pydantic 类型检查之前先转换输入）：
        - 若历史工作流 DSL 存的是 dict[str, str]（如 {"Authorization": "Bearer xxx"}），
          自动转为 [{"key": "Authorization", "value": "Bearer xxx"}]；
        - 若为空/None，返回空列表。

        参数:
            v: 原始 headers 或 query_params 字段值

        返回:
            归一化后的键值对列表
        """
        if v is None:
            return []
        if isinstance(v, dict):
            return [{"key": str(k), "value": str(val)} for k, val in v.items()]
        return v


MAX_REDIRECTS = 3


def _validate_url_ssrf(url: str) -> None:
    """
    校验目标 URL 是否安全，防止 SSRF（服务端请求伪造）攻击内网与云元数据服务。

    参数:
        url: 待请求的完整 URL 字符串

    异常:
        ValueError: 协议非法、域名无法解析、或解析出内网/回环/链路本地等受限 IP 时抛出
    """
    parsed = urlparse(url)
    # 1. 只允许 http 和 https 协议（拦截 file://、ftp://、gopher:// 等）
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"非法的 HTTP URL: {url}")

    # 2. 解析域名对应的所有 IP（兼容 IPv4 和 IPv6）
    try:
        # getaddrinfo 返回五元组列表，其中 item[4][0] 是解析出来的 IP 字符串
        addr_infos = socket.getaddrinfo(parsed.hostname, parsed.port or 80)
    except socket.gaierror as exc:
        raise ValueError(f"无法解析目标域名: {parsed.hostname}") from exc

    # 3. 逐个检查解析出的 IP，只要有一个落在受限网段就直接拦截！
    for info in addr_infos:
        ip_str = info[4][0]
        ip = ipaddress.ip_address(ip_str)
        # 一键覆盖 127.0.0.0/8, 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.169.254, ::1
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise ValueError(f"禁止访问内网或受限地址: {parsed.hostname} ({ip_str})")


def _stringify_rendered(val: Any) -> str:
    """
    将模板渲染结果安全转换为字符串（用于 Header、Query Param、Form 文本字段）。

    参数:
        val: render_template 返回的任意值

    返回:
        适合放进 HTTP 头或表单字段的字符串
    """
    if val is None:
        return ""
    if isinstance(val, (dict, list)):
        return json.dumps(val, ensure_ascii=False)
    return str(val)


def _extract_file_dicts(resolved: Any) -> list[dict[str, Any]]:
    """
    将文件变量渲染结果统一提取为文件元数据字典列表（兼容单文件 dict 与文件列表 list[dict]）。

    参数:
        resolved: 变量渲染后的值（如 startinput.files 返回的列表，或单个 UploadedWorkflowFile 字典）

    返回:
        包含有效 object_key 的文件元数据字典列表
    """
    if isinstance(resolved, dict) and resolved.get("object_key"):
        return [resolved]
    if isinstance(resolved, list):
        return [
            item
            for item in resolved
            if isinstance(item, dict) and item.get("object_key")
        ]
    return []


class HttpNode(BaseNode):
    """HTTP 请求节点：支持自定义 Headers / Params、6 种请求体及文件附件上传，并内置 SSRF 防护。"""

    def __init__(self, node_id: str, config: dict[str, Any]) -> None:
        super().__init__(node_id, config)
        self.cfg = HttpNodeConfig.model_validate(config)

    async def execute(self, state: dict[str, Any], ctx: Any) -> dict[str, Any]:
        """
        渲染配置中的模板变量并发起异步 HTTP 请求。

        参数:
            state: 工作流全局状态（从 state["node_outputs"] 读取上游与内置变量）
            ctx: 节点运行上下文

        返回:
            包含 status_code、body、headers、files 的响应输出字典
        """
        outputs = state["node_outputs"]
        url = _stringify_rendered(render_template(self.cfg.url, outputs)).strip()

        # 1. 渲染自定义 HEADERS（键和值都支持 {{...}} 模板变量，跳过空键行）
        headers: dict[str, str] = {}
        for item in self.cfg.headers:
            k = _stringify_rendered(render_template(item.key, outputs)).strip()
            if not k:
                continue
            v = _stringify_rendered(render_template(item.value, outputs))
            headers[k] = v

        # 2. 渲染自定义 PARAMS（使用二元组列表以支持同名多值查询参数，如 ?tag=a&tag=b）
        query_params: list[tuple[str, str]] = []
        for item in self.cfg.query_params:
            k = _stringify_rendered(render_template(item.key, outputs)).strip()
            if not k:
                continue
            v = _stringify_rendered(render_template(item.value, outputs))
            query_params.append((k, v))

        req_kwargs: dict[str, Any] = {
            "headers": headers,
            "params": query_params,
        }

        # 3. 按 body_type 构造对应格式的请求体
        await self._build_request_body(req_kwargs, headers, outputs)

        # 4. SSRF 安全校验并发起请求（verify 参数对应「验证 SSL 证书」开关）
        _validate_url_ssrf(url)
        async with httpx.AsyncClient(
            timeout=self.cfg.timeout_sec,
            follow_redirects=False,
            verify=self.cfg.verify_ssl,
        ) as client:
            resp = await client.request(self.cfg.method, url, **req_kwargs)

        return {
            "status_code": resp.status_code,
            "body": resp.text,
            "headers": dict(resp.headers),
            "files": [],
        }

    async def _build_request_body(
        self,
        req_kwargs: dict[str, Any],
        headers: dict[str, str],
        outputs: dict[str, Any],
    ) -> None:
        """
        根据 self.cfg.body_type 组装 httpx 请求参数（json / data / files / content）。

        参数:
            req_kwargs: 即将传给 client.request 的关键字参数字典（原地填充）
            headers: 已渲染的请求头字典（binary 模式未显式设置 Content-Type 时自动补全）
            outputs: 所有上游与内置节点的输出字典
        """
        body_type = self.cfg.body_type
        raw_body = self.cfg.body

        if body_type == "none" or raw_body is None:
            return

        if body_type == "json":
            rendered = render_value(raw_body, outputs)
            if isinstance(rendered, str):
                text = rendered.strip()
                if not text:
                    return
                try:
                    req_kwargs["json"] = json.loads(text)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"HTTP 请求体 JSON 格式非法: {exc.msg}") from exc
            else:
                req_kwargs["json"] = rendered
            return

        if body_type == "x-www-form-urlencoded":
            # 同时兼容新格式 list[dict]（每项含 key/value）与旧格式 dict / str
            pairs: list[tuple[str, str]] = []
            if isinstance(raw_body, list):
                for row in raw_body:
                    if not isinstance(row, dict):
                        continue
                    k = _stringify_rendered(
                        render_template(str(row.get("key", "")), outputs)
                    ).strip()
                    if not k:
                        continue
                    v = _stringify_rendered(
                        render_template(str(row.get("value", "")), outputs)
                    )
                    pairs.append((k, v))
            elif isinstance(raw_body, dict):
                for raw_k, raw_v in raw_body.items():
                    k = _stringify_rendered(
                        render_template(str(raw_k), outputs)
                    ).strip()
                    if not k:
                        continue
                    v = _stringify_rendered(render_value(raw_v, outputs))
                    pairs.append((k, v))
            elif isinstance(raw_body, str) and raw_body.strip():
                req_kwargs["content"] = _stringify_rendered(
                    render_template(raw_body, outputs)
                ).encode("utf-8")
                return
            if pairs:
                req_kwargs["data"] = pairs
            return

        if body_type == "form-data":
            # multipart/form-data：文本项进 data，文件项从对象存储读取字节流进 files
            form_text: list[tuple[str, str]] = []
            form_files: list[tuple[str, tuple[str, bytes, str]]] = []
            rows = (
                raw_body
                if isinstance(raw_body, list)
                else [
                    {"key": str(k), "type": "text", "value": str(v)}
                    for k, v in raw_body.items()
                ]
                if isinstance(raw_body, dict)
                else []
            )
            for row in rows:
                if not isinstance(row, dict):
                    continue
                k = _stringify_rendered(
                    render_template(str(row.get("key", "")), outputs)
                ).strip()
                if not k:
                    continue
                field_type = row.get("type", "text")
                raw_val = str(row.get("value", ""))
                if field_type == "file":
                    # 纯变量引用（如 "{{startinput.files}}"）会保留原始 list/dict 结构
                    resolved = render_template(raw_val, outputs)
                    for file_meta in _extract_file_dicts(resolved):
                        content_bytes = await workflow_file_storage.download_file(
                            object_key=file_meta["object_key"],
                            storage=file_meta.get("storage"),
                        )
                        filename = str(file_meta.get("filename") or "file")
                        content_type = str(
                            file_meta.get("content_type") or "application/octet-stream"
                        )
                        form_files.append((k, (filename, content_bytes, content_type)))
                else:
                    v = _stringify_rendered(render_template(raw_val, outputs))
                    form_text.append((k, v))
            if form_text:
                req_kwargs["data"] = form_text
            if form_files:
                req_kwargs["files"] = form_files
            return

        if body_type == "raw":
            rendered = render_value(raw_body, outputs)
            req_kwargs["content"] = _stringify_rendered(rendered).encode("utf-8")
            return

        if body_type == "binary":
            # binary 模式只允许引用文件类型变量；若为文件列表（如 Array[File]），取第一个文件发送
            resolved = render_value(raw_body, outputs)
            file_list = _extract_file_dicts(resolved)
            if not file_list:
                raise ValueError("HTTP binary 请求体引用的文件变量为空，请先上传或提供有效文件")
            file_meta = file_list[0]
            content_bytes = await workflow_file_storage.download_file(
                object_key=file_meta["object_key"],
                storage=file_meta.get("storage"),
            )
            req_kwargs["content"] = content_bytes
            # 若用户未手动设置 Content-Type 头，则自动按文件 MIME 类型补齐（大小写不敏感判断）
            has_content_type = any(k.lower() == "content-type" for k in headers)
            if not has_content_type:
                headers["Content-Type"] = str(
                    file_meta.get("content_type") or "application/octet-stream"
                )
