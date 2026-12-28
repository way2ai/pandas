"""
对象存储封装：
1. TraceStorage：工作流节点运行轨迹 JSON 存储（本地磁盘）；
2. WorkflowFileStorage：工作流上传附件存储（优先 MinIO S3 兼容协议 + 自动配置 Bucket Lifecycle 到期自动删除；
   当本地开发未启动 MinIO 容器时，优雅降级到本地 api/.uploads/ 并按 expires_at 自动清理过期文件）。
"""

import base64
import datetime
import hashlib
import hmac
import json
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from app.configs.settings import BASE_DIR, settings


class BaseTraceStorage(ABC):
    """Trace 存储抽象基类（Phase 1 用本地文件，生产可无缝切换 MinIO / S3 / ES）"""

    @abstractmethod
    def save_json(self, key: str, data: dict[str, Any]) -> None:
        """保存 JSON 数据到指定对象键"""
        ...

    @abstractmethod
    def load_json(self, key: str) -> dict[str, Any] | None:
        """按对象键读取 JSON 数据；不存在时返回 None"""
        ...


class LocalTraceStorage(BaseTraceStorage):
    """基于本地磁盘目录的 Trace 存储实现（存放在 api/.traces/ 下）"""

    def __init__(self, root_dir: Path | None = None) -> None:
        self._root = (root_dir or (BASE_DIR / ".traces")).resolve()

    def _safe_path(self, key: str) -> Path:
        """防路径穿越安全校验：确保拼接后的真实路径一定落在 root 目录内"""
        target = (self._root / key).resolve()
        if not target.is_relative_to(self._root):
            raise ValueError(f"非法的存储路径: {key}")
        return target

    def save_json(self, key: str, data: dict[str, Any]) -> None:
        path = self._safe_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8"
        )

    def load_json(self, key: str) -> dict[str, Any] | None:
        path = self._safe_path(key)
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))


# ---------------- MinIO (S3v4) + 生命周期自动过期附件存储 ----------------


def _s3_sign_headers(
    method: str,
    host: str,
    canonical_uri: str,
    canonical_query: str,
    payload: bytes,
    access_key: str,
    secret_key: str,
    extra_headers: dict[str, str] | None = None,
    region: str = "us-east-1",
) -> dict[str, str]:
    """
    纯标准库实现 AWS Signature V4 签名（兼容 MinIO / S3 / 阿里云 OSS S3 协议），
    零额外第三方 SDK 依赖即可完成桶创建、Lifecycle 过期策略配置与对象上传。
    """
    now = datetime.datetime.now(datetime.UTC)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")
    payload_hash = hashlib.sha256(payload).hexdigest()

    headers: dict[str, str] = {
        "host": host,
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
    }
    if extra_headers:
        for k, v in extra_headers.items():
            headers[k.lower()] = v

    sorted_keys = sorted(headers.keys())
    canonical_headers = "".join(f"{k}:{headers[k].strip()}\n" for k in sorted_keys)
    signed_headers = ";".join(sorted_keys)

    canonical_request = "\n".join(
        [
            method,
            canonical_uri,
            canonical_query,
            canonical_headers,
            signed_headers,
            payload_hash,
        ]
    )

    credential_scope = f"{date_stamp}/{region}/s3/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            credential_scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )

    def _sign(key_bytes: bytes, msg: str) -> bytes:
        return hmac.new(key_bytes, msg.encode("utf-8"), hashlib.sha256).digest()

    k_date = _sign(f"AWS4{secret_key}".encode("utf-8"), date_stamp)
    k_region = _sign(k_date, region)
    k_service = _sign(k_region, "s3")
    k_signing = _sign(k_service, "aws4_request")
    signature = hmac.new(
        k_signing, string_to_sign.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    headers["authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    return headers


class WorkflowFileStorage:
    """
    工作流附件对象存储（MinIO 优先 + 自动配置 N 天生命周期删除 + 本地 TTL 兜底）。
    """

    def __init__(self) -> None:
        self._local_root = (BASE_DIR / ".uploads").resolve()
        self._bucket_initialized = False

    def _base_url(self) -> str:
        scheme = "https" if settings.MINIO_SECURE else "http"
        return f"{scheme}://{settings.MINIO_ENDPOINT}"

    async def _ensure_minio_bucket_and_lifecycle(self, client: httpx.AsyncClient) -> None:
        """
        确保 MinIO Bucket 存在，并自动写入 S3 Lifecycle 过期规则：
        uploads/ 前缀下的所有附件在 FILE_EXPIRE_DAYS 天后由 MinIO 后台自动删除！
        """
        if self._bucket_initialized:
            return
        bucket = settings.MINIO_BUCKET
        host = settings.MINIO_ENDPOINT

        # 1. 创建 Bucket（已存在返回 409，均视为成功）
        create_uri = f"/{bucket}"
        create_headers = _s3_sign_headers(
            "PUT",
            host,
            create_uri,
            "",
            b"",
            settings.MINIO_ACCESS_KEY,
            settings.MINIO_SECRET_KEY,
        )
        resp = await client.put(f"{self._base_url()}{create_uri}", headers=create_headers)
        if resp.status_code not in (200, 204, 409):
            raise RuntimeError(f"MinIO 创建桶失败: HTTP {resp.status_code}")

        # 2. 配置 Bucket Lifecycle 自动过期删除规则（uploads/ 前缀 N 天后自动清理）
        expire_days = max(1, settings.FILE_EXPIRE_DAYS)
        lifecycle_xml = (
            "<LifecycleConfiguration>"
            "<Rule>"
            "<ID>expire-workflow-uploads</ID>"
            "<Filter><Prefix>uploads/</Prefix></Filter>"
            "<Status>Enabled</Status>"
            f"<Expiration><Days>{expire_days}</Days></Expiration>"
            "</Rule>"
            "</LifecycleConfiguration>"
        ).encode("utf-8")
        content_md5 = base64.b64encode(hashlib.md5(lifecycle_xml).digest()).decode(
            "ascii"
        )
        lc_headers = _s3_sign_headers(
            "PUT",
            host,
            create_uri,
            "lifecycle=",
            lifecycle_xml,
            settings.MINIO_ACCESS_KEY,
            settings.MINIO_SECRET_KEY,
            extra_headers={
                "content-type": "application/xml",
                "content-md5": content_md5,
            },
        )
        await client.put(
            f"{self._base_url()}{create_uri}?lifecycle=",
            content=lifecycle_xml,
            headers=lc_headers,
        )
        self._bucket_initialized = True

    def _cleanup_expired_local_files(self) -> None:
        """本地降级存储的惰性过期清理：删除超过 FILE_EXPIRE_DAYS 的旧附件"""
        if not self._local_root.exists():
            return
        cutoff = time.time() - max(1, settings.FILE_EXPIRE_DAYS) * 86400
        for p in self._local_root.rglob("*"):
            if p.is_file():
                try:
                    if p.stat().st_mtime < cutoff:
                        p.unlink(missing_ok=True)
                except OSError:
                    pass

    async def upload_file(
        self,
        object_key: str,
        content: bytes,
        content_type: str,
    ) -> str:
        """
        上传附件到 MinIO（若本地未启动 MinIO 则降级存本地 .uploads/ 并附带到期清理）。

        参数:
            object_key: 对象存储键（如 "uploads/{ws}/{wf}/{uuid}_{name}"）
            content: 文件二进制内容
            content_type: MIME 类型

        返回:
            实际落盘的存储介质名称（"minio" 或 "local"）
        """
        bucket = settings.MINIO_BUCKET
        encoded_key = quote(object_key, safe="/")
        canonical_uri = f"/{bucket}/{encoded_key}"

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await self._ensure_minio_bucket_and_lifecycle(client)
                headers = _s3_sign_headers(
                    "PUT",
                    settings.MINIO_ENDPOINT,
                    canonical_uri,
                    "",
                    content,
                    settings.MINIO_ACCESS_KEY,
                    settings.MINIO_SECRET_KEY,
                    extra_headers={"content-type": content_type},
                )
                resp = await client.put(
                    f"{self._base_url()}{canonical_uri}",
                    content=content,
                    headers=headers,
                )
                if resp.status_code in (200, 204):
                    return "minio"
        except Exception:  # noqa: BLE001
            # 本地开发未拉起 MinIO 容器时平滑降级到本地磁盘，不阻断开发调试
            pass

        self._cleanup_expired_local_files()
        target = (self._local_root / object_key).resolve()
        if not target.is_relative_to(self._local_root):
            raise ValueError(f"非法的上传路径: {object_key}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return "local"


# 全局默认存储实例
trace_storage: BaseTraceStorage = LocalTraceStorage()
workflow_file_storage = WorkflowFileStorage()
