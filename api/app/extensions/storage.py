# TODO：对象存储封装
#
# S3/OSS/MinIO 封装
import json
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from app.configs.settings import BASE_DIR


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
        # is_relative_to() 是 Python 3.9+ Path 方法，拦截类似 "../../etc/passwd" 的恶意 key
        if not target.is_relative_to(self._root):
            raise ValueError(f"非法的存储路径: {key}")
        return target

    def save_json(self, key: str, data: dict[str, Any]) -> None:
        """
        保存json

        """
        path = self._safe_path(key)
        # 自动建多级父目录
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8"
        )

    def load_json(self, key: str) -> dict[str, Any] | None:
        """
        读取json
        """
        path = self._safe_path(key)
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))


# 全局默认存储实例（未来换 MinIO 时只需改这一行）
trace_storage: BaseTraceStorage = LocalTraceStorage()
