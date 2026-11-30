"""
    Who the caller is, according to the API's own sign-in check.

    The agent service calls this with the user's token to learn which user
    it is acting for. It never decodes tokens itself, and it never takes a
    user id from a request body or from the model.
"""

from fastapi import APIRouter, Depends

from app.api.responses import error_responses
from app.auth.deps import CurrentUser, get_current_user

router = APIRouter(prefix="/v1", tags=["identity"])


@router.get("/whoami", responses=error_responses(401))
def whoami(user: CurrentUser = Depends(get_current_user)) -> dict[str, str]:
    return {"id": user.id}
