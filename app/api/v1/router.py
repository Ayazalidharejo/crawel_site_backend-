from fastapi import APIRouter

# Import API endpoint modules directly.
from app.api.v1.endpoints.health import router as health_router
from app.api.v1.endpoints.auth import router as auth_router
from app.api.v1.endpoints.competitors import router as competitors_router
from app.api.v1.endpoints.analysis_comparison import (
    router as analysis_comparison_router,
)
from app.api.v1.endpoints.jobs import router as jobs_router
from app.api.v1.endpoints.websites import router as websites_router
from app.api.v1.endpoints.auto_discovery import router as auto_discovery_router
from app.api.v1.endpoints.monitoring import router as monitoring_router
from app.api.v1.endpoints.live_crawler import router as live_crawler_router
from app.api.v1.endpoints.agent import router as agent_router
from app.api.v1.endpoints.product_intelligence import router as product_intelligence_router
from app.api.v1.endpoints.opportunities import router as opportunities_router
from app.api.v1.endpoints.validation_lab import router as validation_lab_router
from app.api.v1.endpoints.blueprints import router as blueprints_router


# Main version 1 API router.
api_router = APIRouter()

# Register health and website management endpoints.
api_router.include_router(health_router)
api_router.include_router(auth_router)
api_router.include_router(analysis_comparison_router)
api_router.include_router(jobs_router)
api_router.include_router(websites_router)
api_router.include_router(competitors_router)
api_router.include_router(auto_discovery_router)
api_router.include_router(monitoring_router)
api_router.include_router(live_crawler_router)
api_router.include_router(agent_router)
api_router.include_router(product_intelligence_router)
api_router.include_router(opportunities_router)
api_router.include_router(validation_lab_router)
api_router.include_router(blueprints_router)