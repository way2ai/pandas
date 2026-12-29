"""
Pandas API 主入口

FastAPI 应用工厂 + lifespan 启动/关闭管理
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core import security
from app.core.response import BusinessError, business_error_handler
from app.extensions import cache, checkpointer, database, elasticsearch, rabbitmq
from app.modules.agent.router import router as agent_router
from app.modules.auth.router import router as auth_router
from app.modules.workflow.engine.cron_scheduler import cron_scheduler
from app.modules.workflow.router import hooks_router as workflow_hooks_router
from app.modules.workflow.router import router as workflow_router
from app.modules.workspace.router import router as workspace_router


# @asynccontextmanager 是装饰器语法：
# 让 lifespan 可以配合 async with 使用
#
# FastAPI 在启动时会执行 yield 之前的代码，
# 关闭时会执行 yield 之后的代码
@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    FastAPI 应用生命周期管理器：启动时初始化密钥与数据库，关闭时释放数据库与 Redis 连接池。

    参数:
        app: FastAPI 应用实例（由框架自动传入）

    返回:
        AsyncGenerator: 在 yield 处将控制权交给应用运行阶段
    """
    # 参数名前加下划线 _app 是 Python 约定，表示“框架要求接这个参数，但函数体内用不到它”

    # -- yield 之前的代码（应用启动时执行）--
    # 加载或创建 RSA 密钥对
    security.load_or_create_key_pair()
    # 加载或创建数据库
    # load_or_create_database 现在是协程函数，必须 await 才会真正建表！
    # （如果不写 await，Python 只会返回一个 coroutine 对象并报 RuntimeWarning，表根本不会创建）
    await database.load_or_create_database()
    # 初始化 LangGraph PostgreSQL Checkpointer（自动建 checkpoints 等内部表）
    await checkpointer.init_checkpointer()
    # 初始化 Elasticsearch 8 轨迹日志索引模板（IK 中文分词 + ILM 定期清理策略）
    await elasticsearch.init_elasticsearch()
    # 初始化 RabbitMQ 连接并启动工作流异步后台消费者（统一承接 API async / Webhook / Cron）
    await rabbitmq.init_rabbitmq()
    # 启动 Cron 定时触发器后台调度协程（到点后投递 RabbitMQ 异步队列）
    cron_scheduler.start()
    yield

    # -- yield 之后的代码（应用关闭时执行）--
    # 异步引擎的 dispose() 也是协程方法，关闭时优雅释放 Cron 调度器、RabbitMQ、PG、Checkpointer、ES8 和 Redis 连接池
    await cron_scheduler.stop()
    await rabbitmq.close_rabbitmq()
    await checkpointer.close_checkpointer()
    await elasticsearch.close_elasticsearch()
    await database.engine.dispose()
    await cache.close_redis()


# 应用工厂模式（Application Factory）：用函数创建 app 实例，
# 方便测试和多环境配置（Flask 也是这个思想）
def create_app() -> FastAPI:
    """
    应用工厂函数：创建并配置 FastAPI 实例（注册生命周期、异常处理器、CORS 中间件和业务路由）。

    返回:
        配置完成的 FastAPI 应用实例
    """
    # 通过 lifespan 参数注入生命周期管理，替代已废弃的 @app.on_event("startup")
    application = FastAPI(title="pandas api", lifespan=lifespan)

    # 注册全局业务异常处理器：代码里任意位置 raise BusinessError 都会被统一转为 JSON 响应
    application.add_exception_handler(BusinessError, business_error_handler)

    # 注册 CORS 中间件，允许前端 Vite 开发服务器跨域调用
    application.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173"],  # vite 默认端口
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # 统一挂载各个业务模块的路由，未来新增模块只需在这里加一行 include_router
    application.include_router(agent_router, prefix="/api")
    application.include_router(auth_router, prefix="/api")
    application.include_router(workflow_router, prefix="/api")
    application.include_router(workflow_hooks_router, prefix="/api")
    application.include_router(workspace_router, prefix="/api")

    return application


# 模块级变量 app，供 uvicorn app.main:app 加载启动
app = create_app()
