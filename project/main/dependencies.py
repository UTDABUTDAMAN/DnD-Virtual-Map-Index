from fastapi import Depends, HTTPException, status
from sqlalchemy.orm import Session

from project.database import get_db
from project.auth.dependencies import get_current_user
from project.main.models import User, Campaign, Map, ROLE_GAMEMASTER
from project.main.services import get_campaign_role, get_effective_map_role


def require_campaign_member(
    campaign_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> tuple[Campaign, str]:
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")

    role = get_campaign_role(db, user.id, campaign_id)
    if role is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You do not have access to this campaign.")
    return campaign, role


def require_campaign_gm(
    campaign_and_role: tuple[Campaign, str] = Depends(require_campaign_member),
) -> Campaign:
    campaign, role = campaign_and_role
    if role != ROLE_GAMEMASTER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only a Game Master can perform this action in this campaign.",
        )
    return campaign


def require_map_member(
    map_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> tuple[Map, str]:
    map_obj = db.get(Map, map_id)
    if map_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Map not found")

    role = get_effective_map_role(db, user.id, map_obj)
    if role is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You do not have access to this map.")
    return map_obj, role


def require_map_gm(
    map_and_role: tuple[Map, str] = Depends(require_map_member),
) -> Map:
    map_obj, role = map_and_role
    if role != ROLE_GAMEMASTER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only a Game Master can perform this action on this map.",
        )
    return map_obj
