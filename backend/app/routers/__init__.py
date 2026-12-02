"""业务路由汇总：班组锁定专用路由（连字符 + 下划线别名）先注册，通用资源路由兜底。"""
from app.routers import crew_lock, resource

ROUTERS = [crew_lock.router, crew_lock.alias_router, resource.router]
