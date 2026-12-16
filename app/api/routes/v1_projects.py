"""Project discovery using the caller's own Dropbox connection."""

from fastapi import APIRouter, Depends, Request, Response

from app.auth.deps import CurrentUser, get_api_user
from app.auth.errors import ProviderNotConnected
from app.auth.provider_clients import user_dropbox_storage
from app.errors import FileNotFoundError
from app.workflows.review import PROJECT_KEY

router = APIRouter(prefix="/v1", tags=["projects"])


@router.get("/projects")
def list_projects(
    request: Request, response: Response, user: CurrentUser = Depends(get_api_user)
) -> dict[str, list[str]]:
    store = getattr(request.app.state, "user_connection_store", None)
    if store is None:
        raise ProviderNotConnected()
    storage = user_dropbox_storage(store, user.id)
    try:
        entries = storage.list_files("/projects")
    except FileNotFoundError:
        entries = []
    response.headers["Cache-Control"] = "no-store"
    return {
        "projects": sorted({
            entry.name for entry in entries if entry.type == "folder" and PROJECT_KEY.fullmatch(entry.name)
        })
    }
