"""业务路由汇总：专用路由优先注册，避免被通用 /api/{module} 动态路径截获。"""
from __future__ import annotations

from app.routers import loading, resource

ROUTERS = [loading, resource]
