"""Main API router - combines all endpoint routers"""
from fastapi import APIRouter
from app.api.v1.endpoints import analysis, tables, sql, health, user, admin


api_router = APIRouter()

api_router.include_router(health.router, tags=["health"])
api_router.include_router(analysis.router, prefix="/analysis", tags=["analysis"])
api_router.include_router(tables.router, prefix="/tables", tags=["tables"])
api_router.include_router(sql.router, prefix="/sql", tags=["sql"])
api_router.include_router(user.router, prefix="/user", tags=["user"])
api_router.include_router(admin.router, prefix="/admin", tags=["admin"])