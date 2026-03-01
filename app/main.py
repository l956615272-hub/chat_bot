from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from app.core.config import settings
from app.core.logging_config import setup_logging
from app.db.session import engine, Base, SessionLocal
from app.models import models # 导入模型以将其注册到 Base

import uvicorn
import os

setup_logging()

from app.api import auth, chats

app = FastAPI(title=settings.PROJECT_NAME, openapi_url=f"{settings.API_V1_STR}/openapi.json")

# CORS 设置
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], # 在生产环境中请限制来源
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 包含路由
app.include_router(auth.router, prefix=f"{settings.API_V1_STR}/auth", tags=["auth"])
app.include_router(chats.router, prefix=f"{settings.API_V1_STR}", tags=["chats"])

@app.on_event("startup")
async def startup():
    # 注意：数据库表创建现由外部 SQL 脚本 (schema.sql) 处理
    pass

# 挂载前端静态文件
static_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "frontend")
if os.path.exists(static_dir):
    app.mount("/", StaticFiles(directory=static_dir, html=True), name="frontend")

@app.get("/api/health")
async def health_check():
    return {"status": "ok"}

if __name__ == "__main__":
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=True)
