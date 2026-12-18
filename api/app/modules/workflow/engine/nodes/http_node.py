# ipaddress：Python 标准库，专门判断 IP 是否属于内网/回环/保留网段
import ipaddress
import json

# socket：用于将域名解析为真实 IP 地址（DNS 解析）
import socket
from typing import Any, Literal

# urlparse / urljoin：标准库 URL 解析与拼接工具
from urllib.parse import urljoin, urlparse

import httpx
from app.modules.workflow.engine.state import WorkflowState
from app.modules.workflow.engine.template import render_template, render_value
from pydantic import BaseModel, Field

from .base_node import BaseNode, NodeContext


class HttpNodeConfig(BaseModel):
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "GET"
    url: str = Field(..., min_length=1)
    headers: dict[str, str] = Field(default_factory=dict)
    params: dict[str, str] = Field(default_factory=dict)
    body_type: Literal[
        "none", "form-data", "x-www-form-urlencoded", "json", "raw", "binary"
    ] = "none"
    body: Any = Field(default=None)
    timeout_sec: int = Field(default=30, ge=1, le=120)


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


class HttpNode(BaseNode):
    def __init__(self, node_id, config):
        super().__init__(node_id, config)
        self.cfg = HttpNodeConfig.model_validate(config)

    async def execute(self, state, ctx):
        outputs = state["node_outputs"]
        url = str(render_template(self.cfg.url, outputs) or "")
        headers = render_value(self.cfg.headers, outputs)
        params = render_value(self.cfg.params, outputs)
        body = render_value(self.cfg.body, outputs)

        req_kwargs: dict[str, Any] = {}
        req_kwargs["headers"] = headers
        req_kwargs["params"] = params
        if self.cfg.body_type == "json":
            req_kwargs["json"] = json.loads(body)
        elif (
            self.cfg.body_type == "x-www-form-urlencoded"
            or self.cfg.body_type == "form-data"
        ):
            req_kwargs["data"] = body
        elif self.cfg.body_type == "raw" or self.cfg.body_type == "binary":
            if body is not None:
                req_kwargs["content"] = str(body).encode("utf-8")

        async with httpx.AsyncClient(
            timeout=self.cfg.timeout_sec, follow_redirects=False
        ) as client:
            _validate_url_ssrf(url)
            resp = await client.request(self.cfg.method, url, **req_kwargs)
        return {
            "status_code": resp.status_code,
            "body": resp.text,
            "headers": dict(resp.headers),
            "files": [],
        }
