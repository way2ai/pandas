from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import security
from .response import BusinessError, business_error_handler
from .routers import auth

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
    security.load_or_create_key_pair()


app.include_router(auth.router, prefix="/api")
