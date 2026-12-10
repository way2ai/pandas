from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .response import BusinessError, business_error_handler
from .routers import agent, auth
from .src.api import database, security

app = FastAPI(title="pandas api")
app.add_exception_handler(BusinessError, business_error_handler)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],  # vite 默认端口
    allow_methods=["*"],
    allow_headers=["*"],
)


# WARNING：新写法是加入 lifespan 事件管理生命周期
@app.on_event("startup")
def on_startup():
    # 加载或创建 RSA 密钥对
    security.load_or_create_key_pair()
    # 加载或创建数据库
    database.load_or_create_database()


app.include_router(auth.router, prefix="/api")
app.include_router(agent.router, prefix="/api")
