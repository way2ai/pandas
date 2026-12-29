from pathlib import Path  # Path 是面向对象的文件路径工具，比拼接字符串路径更安全跨平台

from pydantic_settings import (  # BaseSettings 自动从环境变量和 .env 加载配置
    BaseSettings,
    SettingsConfigDict,
)

# __file__ 是当前文件路径；resolve() 转绝对路径；连续 .parent 向上找目录
# settings.py -> configs -> app -> api (BASE_DIR) -> pandas 项目根目录 (ROOT_DIR)
BASE_DIR = Path(__file__).resolve().parent.parent.parent
ROOT_DIR = BASE_DIR.parent


# 继承 BaseSettings：类属性会自动匹配 .env 里同名的环境变量（默认不区分大小写）
class Settings(BaseSettings):
    # model_config 是 Pydantic v2 的配置字典
    model_config = SettingsConfigDict(
        env_file=ROOT_DIR / ".env",  # 指定要读取的 .env 文件路径（项目根目录）
        env_file_encoding="utf-8",  # 防止中文注释乱码
        extra="ignore",  # 重要！.env 里有 POSTGRES_USER 等只给 Docker 用的字段，忽略多余字段不报错
    )

    # ---- 安全与认证配置（有默认值，也可以在 .env 覆盖）----
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    JWT_KEY: str = "dev-secret-change-in-prod"  # 建议写进 .env 覆盖
    VERIFY_CODE_TTL_SECONDS: int = 300

    # ---- 数据库与 Redis（必填或给本地默认值，对应 .env 里的同名键）----
    DATABASE_URL: str = "postgresql+asyncpg://pandas:123@localhost:5432/pandas"
    REDIS_URL: str = "redis://:123@localhost:6379/0"

    # ---- LLM 默认配置（从 .env 读取，别再把真实 Key 写死在代码里）----
    LLM_API_KEY: str = ""
    LLM_BASE_URL: str = "https://api.moonshot.cn/v1"
    LLM_DEFAULT_MODEL: str = "kimi-k3"

    # ---- MinIO 对象存储 & 附件上传限流配置 ----
    MINIO_ENDPOINT: str = "localhost:9000"
    MINIO_ACCESS_KEY: str = "pandas"
    MINIO_SECRET_KEY: str = "12345678"
    MINIO_BUCKET: str = "pandas-workflow-files"
    MINIO_SECURE: bool = False
    # 附件有效期（天）：通过 MinIO Bucket Lifecycle 规则与本地 TTL 兜底到期自动删除
    FILE_EXPIRE_DAYS: int = 7
    # 单用户每分钟最大上传文件数（防刷盘与带宽打满）
    FILE_UPLOAD_RATE_LIMIT_PER_MIN: int = 10

    # ---- Elasticsearch 8 配置（节点运行轨迹日志 / 全文检索 / 定期清理）----
    ES_URL: str = "http://localhost:9200"
    # 生产环境开启 xpack.security.enabled=true 时填写；本地开发留空即可
    ES_USERNAME: str = ""
    ES_PASSWORD: str = ""
    # 节点运行轨迹索引前缀，按月滚动建索引（例如 pandas-workflow-traces-2026.12）
    ES_TRACE_INDEX_PREFIX: str = "pandas-workflow-traces"
    # 轨迹日志保留天数：通过 ES8 ILM（Index Lifecycle Management）到期自动删除
    ES_TRACE_RETENTION_DAYS: int = 30
    # 单次 ES HTTP 请求超时时间（秒）
    ES_TIMEOUT_SECONDS: float = 5.0

    # ---- RabbitMQ 异步消息队列配置（对应 docker-compose.yml 中的 pandas-rabbitmq）----
    # AMQP 连接串格式：amqp://用户名:密码@主机:端口/虚拟主机
    RABBITMQ_URL: str = "amqp://pandas:123456@localhost:5672/"
    # 工作流 async 模式专用持久化队列名
    RABBITMQ_WORKFLOW_QUEUE: str = "pandas.workflow.async_runs"
    # RabbitMQ 消费者单节点并发预取数（QoS prefetch_count，防止单进程一次拉太多任务打爆内存）
    RABBITMQ_PREFETCH_COUNT: int = 8

    # ---- 工作流 API 运行模式控制配置 ----
    # blocking（非流式同步等待）默认超时上限（秒）；超过建议调用方改用 async 模式
    WORKFLOW_BLOCKING_TIMEOUT_SECONDS: int = 120
    # idempotency_key 幂等键在 Redis 中的保留时长（秒，默认 24 小时）
    WORKFLOW_IDEMPOTENCY_TTL_SECONDS: int = 24 * 3600
    # async 模式 Webhook 回调单次 HTTP 请求超时时间（秒）
    WORKFLOW_CALLBACK_TIMEOUT_SECONDS: float = 10.0

    # ---- Cron 定时触发器调度配置 ----
    # 后台调度协程扫描到期触发器的间隔（秒）
    CRON_POLL_INTERVAL_SECONDS: float = 15.0
    # Cron 表达式默认解释时区（用户填写 "0 9 * * *" 默认按北京时间早 9 点触发）
    CRON_DEFAULT_TIMEZONE: str = "Asia/Shanghai"

    # @property 装饰器：把方法伪装成只读属性，访问 settings.KEYS_DIR 时动态计算，不用加括号 ()
    @property
    def KEYS_DIR(self) -> Path:
        """
        获取 RSA 密钥文件的存放目录路径。

        返回:
            密钥目录的 Path 对象（api/.keys）
        """
        return BASE_DIR / ".keys"

    # PRIVATE_KEY_PATH (私钥文件路径)
    @property
    def PRIVATE_KEY_PATH(self) -> Path:
        """
        获取 RSA 私钥文件的完整路径。

        返回:
            私钥文件的 Path 对象（api/.keys/private_key.pem）
        """
        return self.KEYS_DIR / "private_key.pem"

    # PUBLIC_KEY_PATH (公钥文件路径)
    @property
    def PUBLIC_KEY_PATH(self) -> Path:
        """
        获取 RSA 公钥文件的完整路径。

        返回:
            公钥文件的 Path 对象（api/.keys/public_key.pem）
        """
        return self.KEYS_DIR / "public_key.pem"


# 实例化全局唯一的配置对象（单例思想：启动时读一次 .env，全项目共用）
settings = Settings()
