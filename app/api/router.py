from fastapi import APIRouter

from app.api.routes.docs_page import router as docs_page_router
from app.api.routes.delete import router as delete_router
from app.api.routes.health import router as health_router
from app.api.routes.ready import router as ready_router
from app.api.routes.list import router as list_router
from app.api.routes.read import router as read_router
from app.api.routes.replace import router as replace_router
from app.api.routes.root import router as root_router
from app.api.routes.update import router as update_router
from app.api.routes.upload import router as upload_router
from app.api.routes.download import router as download_router
from app.api.routes.check_health import router as check_health_router
from app.api.routes.workflows import router as workflows_router
from app.api.routes.v1_workflows import router as v1_workflows_router
from app.api.routes.v1_identity import router as v1_identity_router
from app.api.routes.v1_projects import router as v1_projects_router
from app.api.routes.metrics import router as metrics_router


api_router = APIRouter()

api_router.include_router(root_router)
api_router.include_router(docs_page_router)
api_router.include_router(health_router)
api_router.include_router(ready_router)
api_router.include_router(upload_router)
api_router.include_router(list_router)
api_router.include_router(replace_router)
api_router.include_router(read_router)
api_router.include_router(update_router)
api_router.include_router(delete_router)
api_router.include_router(download_router)
api_router.include_router(check_health_router)
api_router.include_router(workflows_router)
api_router.include_router(v1_workflows_router)
api_router.include_router(v1_identity_router)
api_router.include_router(v1_projects_router)
api_router.include_router(metrics_router)
