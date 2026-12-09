"""Admin-only management of the CC&C / DATR business profiles stored in Hermes."""
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException
from app.api.categorization_evaluation_models import UserProfile, UserProfileGrant
from app.api.deps import AppContext, context
from app.core import categorization_workflow as store
from app.services.auth.security import CurrentUser, Role, _admin_emails, get_current_user
def require_admin(user: Annotated[CurrentUser, Depends(get_current_user)]) -> CurrentUser:
    """403 unless the session user's email is listed (case-insensitively) in data/admins.json.
    Fails closed: a missing or unreadable list, or a user without email, is refused.
    """
    admins = _admin_emails()
    email = (user.email or "").strip().lower()
    if not email or admins is None or email not in admins:
        raise HTTPException(403, detail={"code": "ADMIN_REQUIRED"})
    return user
router = APIRouter(prefix="/api/admin/user-profiles", tags=["profils metier"], dependencies=[Depends(require_admin)])
Context = Annotated[AppContext, Depends(context)]
def admin(user: Annotated[CurrentUser, Depends(get_current_user)]) -> CurrentUser:
    if user.role != Role.admin:
        raise HTTPException(403, detail={"code": "ADMIN_REQUIRED"})
    return user
Admin = Annotated[CurrentUser, Depends(admin)]
@router.get("", response_model=list[UserProfile])
def list_profiles(ctx: Context, user: Admin):
    return store.list_profiles(ctx.db_path)
@router.put("", response_model=UserProfile, status_code=201)
def grant_profile(payload: UserProfileGrant, ctx: Context, user: Admin):
    try:
        return store.grant_profile(ctx.db_path, payload.email, payload.profile, str(user.get("sub")))
    except store.ProfileConflict:
        raise HTTPException(409, detail={"code": "profile_already_granted"}) from None
    except ValueError:
        raise HTTPException(422, detail={"code": "user_profile_invalid"}) from None
@router.delete("/{profile_id}", status_code=204)
def revoke_profile(profile_id: int, ctx: Context, user: Admin):
    if not store.revoke_profile(ctx.db_path, profile_id):
        raise HTTPException(404, detail={"code": "user_profile_not_found"})
