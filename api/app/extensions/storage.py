"""
对象存储封装：
WorkflowFileStorage：工作流上传附件存储（优先 MinIO S3 兼容协议 + 自动配置 Bucket Lifecycle 到期自动删除；
当本地开发未启动 MinIO 容器时，优雅降级到本地 api/.uploads/ 并按 expires_at 自动清理过期文件）。

注：节点运行轨迹日志（Trace）已全面迁移至 Elasticsearch 8，见 app/extensions/elasticsearch.py。
"""

import base64
import datetime
import hashlib
import hmac
import time
from urllib.parse import quote

import httpx

from app.configs.settings import BASE_DIR, settings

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

    async def download_file(
        self,
        object_key: str,
        storage: str | None = None,
    ) -> bytes:
        """
        从对象存储读取已上传附件的原始二进制字节流（用于 HTTP 节点的 form-data file 与 binary 请求体）。

        读取策略：
        - 当 storage != "local" 时优先使用 AWS Signature V4 签名向 MinIO 发起 GET 请求；
        - 若 storage == "local" 或 MinIO 读取失败，则回退到本地 .uploads/ 目录读取，并校验路径防穿越。

        参数:
            object_key: 附件对象键（如 "uploads/{ws}/{wf}/{uuid}_{name}"）
            storage: 上传时记录的存储介质（"minio" | "local" | None）

        返回:
            文件的原始 bytes 字节流

        异常:
            ValueError: object_key 存在路径穿越风险
            FileNotFoundError: MinIO 与本地存储均未找到该附件（可能已过期清理）
        """
        bucket = settings.MINIO_BUCKET
        encoded_key = quote(object_key, safe="/")
        canonical_uri = f"/{bucket}/{encoded_key}"

        # 1. 若非明确指定 local，优先尝试从 MinIO 读取（GET 请求的 payload 为空字节 b""）
        if storage != "local":
            try:
                async with httpx.AsyncClient(timeout=15.0) as client:
                    headers = _s3_sign_headers(
                        "GET",
                        settings.MINIO_ENDPOINT,
                        canonical_uri,
                        "",
                        b"",
                        settings.MINIO_ACCESS_KEY,
                        settings.MINIO_SECRET_KEY,
                    )
                    resp = await client.get(
                        f"{self._base_url()}{canonical_uri}",
                        headers=headers,
                    )
                    if resp.status_code == 200:
                        return resp.content
            except Exception:  # noqa: BLE001, S110
                # 本地开发未启动 MinIO 或网络不可达时继续尝试本地兜底目录
                pass

        # 2. 本地降级读取：使用 resolve() + is_relative_to() 防止 "../" 路径穿越攻击
        target = (self._local_root / object_key).resolve()
        if not target.is_relative_to(self._local_root):
            raise ValueError(f"非法的附件路径: {object_key}")
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"附件不存在或已过期: {object_key}")
        return target.read_bytes()


# 全局默认附件存储实例
workflow_file_storage = WorkflowFileStorage()
