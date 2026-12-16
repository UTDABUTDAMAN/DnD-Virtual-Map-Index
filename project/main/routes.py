import asyncio
import json
import os
import math
from typing import Any
from types import SimpleNamespace
from typing import Optional
from urllib.parse import urlparse
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect, status
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel
from sqlalchemy import and_, or_, select, func, text
from sqlalchemy.orm import Session

from project.config import settings
from project.database import get_db, set_rls_user
from project.templating import templates, flash
from project.auth.dependencies import get_optional_user, get_current_user, resolve_user_from_token
from project.main.dependencies import (
    require_campaign_member,
    require_campaign_gm,
    require_map_member,
    require_map_gm,
)
from project.main.models import (
    User,
    Campaign,
    Map,
    Location,
    CampaignMembership,
    MapMembership,
    LocationSecret,
    ROLE_GAMEMASTER,
    ROLE_PLAYER,
    VALID_ROLES,
    STATUS_INVITED,
    STATUS_ACTIVE,
    STATUS_DECLINED,
)
from project.main.services import (
    get_campaign_membership,
    get_effective_player_name,
    get_active_members_for_map,
    get_public_username,
    attach_map_to_campaign,
    invite_user_to_campaign,
    invite_user_to_map,
    save_uploaded_map_asset,
    sanitize_rich_text,
    delete_map_and_assets,
    delete_campaign_and_assets,
    reindex_locations_after_delete,
    get_effective_map_role,
    player_pins_enabled,
)

router = APIRouter()


@router.get("/", name="index")
def index(request: Request, current_user: Optional[User] = Depends(get_optional_user)):
    if current_user is None:
        return RedirectResponse(url=request.url_for("login"), status_code=status.HTTP_303_SEE_OTHER)
    return RedirectResponse(url=request.url_for("dashboard"), status_code=status.HTTP_303_SEE_OTHER)


@router.get("/Wickermoor_Village_Map", name="legacy_wickermoor_redirect")
def legacy_wickermoor_redirect(request: Request, current_user: User = Depends(get_current_user)):
    return RedirectResponse(url=request.url_for("dashboard"), status_code=status.HTTP_303_SEE_OTHER)


@router.get("/dashboard", name="dashboard")
def dashboard(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    campaign_memberships = db.execute(
        select(CampaignMembership)
        .where(
            CampaignMembership.user_id == user.id,
            CampaignMembership.status == STATUS_ACTIVE,
        )
        .order_by(CampaignMembership.created_at.desc())
    ).scalars().all()

    standalone_memberships = db.execute(
        select(MapMembership)
        .join(Map, MapMembership.map_id == Map.id)
        .where(
            MapMembership.user_id == user.id,
            MapMembership.status == STATUS_ACTIVE,
            Map.campaign_id.is_(None),
        )
        .order_by(func.lower(Map.name).asc(), Map.name.asc())
    ).scalars().all()

    pending_campaign_invites = db.execute(
        select(CampaignMembership)
        .where(
            CampaignMembership.user_id == user.id,
            CampaignMembership.status == STATUS_INVITED,
        )
        .order_by(CampaignMembership.created_at.desc())
    ).scalars().all()

    pending_map_invites = db.execute(
        select(MapMembership)
        .where(
            MapMembership.user_id == user.id,
            MapMembership.status == STATUS_INVITED,
        )
        .order_by(MapMembership.created_at.desc())
    ).scalars().all()

    gm_campaigns = [cm.campaign for cm in campaign_memberships if cm.role == ROLE_GAMEMASTER]
    campaign_ids = {membership.campaign_id for membership in campaign_memberships}
    campaign_card_members: dict[int, list[dict]] = {campaign_id: [] for campaign_id in campaign_ids}
    if campaign_ids:
        members = db.execute(
            select(CampaignMembership)
            .where(
                CampaignMembership.campaign_id.in_(campaign_ids),
                CampaignMembership.status.in_([STATUS_ACTIVE, STATUS_INVITED]),
            )
            .order_by(CampaignMembership.created_at.asc())
        ).scalars().all()
        for member in members:
            campaign_card_members[member.campaign_id].append({
                "player_name": member.player_name,
                "public_username": get_public_username(
                    db, member.user_id, campaign_id=member.campaign_id
                ),
                "status": member.status,
            })

    standalone_map_ids = {membership.map_id for membership in standalone_memberships}
    standalone_card_members: dict[int, list[dict]] = {map_id: [] for map_id in standalone_map_ids}
    if standalone_map_ids:
        members = db.execute(
            select(MapMembership)
            .where(
                MapMembership.map_id.in_(standalone_map_ids),
                MapMembership.status.in_([STATUS_ACTIVE, STATUS_INVITED]),
            )
            .order_by(MapMembership.created_at.asc())
        ).scalars().all()
        for member in members:
            standalone_card_members[member.map_id].append({
                "player_name": member.player_name,
                "public_username": get_public_username(db, member.user_id, map_id=member.map_id),
                "status": member.status,
            })

    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "current_user": user,
            "campaign_memberships": campaign_memberships,
            "standalone_memberships": standalone_memberships,
            "pending_campaign_invites": pending_campaign_invites,
            "pending_map_invites": pending_map_invites,
            "gm_campaigns": gm_campaigns,
            "campaign_card_members": campaign_card_members,
            "standalone_card_members": standalone_card_members,
        },
    )


@router.post("/campaigns/create", name="create_campaign")
def create_campaign(
    request: Request,
    name: str = Form(""),
    description: str = Form(""),
    player_name: str = Form(""),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    clean_name = name.strip()
    if not clean_name:
        flash(request, "Campaign name is required.", "error")
        return RedirectResponse(url=request.url_for("dashboard"), status_code=status.HTTP_303_SEE_OTHER)

    campaign = Campaign(
        name=clean_name,
        description=description.strip() or None,
        created_by_id=user.id,
    )
    db.add(campaign)
    db.flush()

    db.add(
        CampaignMembership(
            campaign_id=campaign.id,
            user_id=user.id,
            role=ROLE_GAMEMASTER,
            status=STATUS_ACTIVE,
            player_name=player_name.strip() or user.username,
            invited_by_id=user.id,
        )
    )
    db.commit()

    flash(request, f'Campaign "{campaign.name}" created!', "success")
    return RedirectResponse(
        url=request.url_for("campaign_detail", campaign_id=campaign.id),
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/campaigns/{campaign_id}", name="campaign_detail")
def campaign_detail(
    request: Request,
    campaign_and_role: tuple[Campaign, str] = Depends(require_campaign_member),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    campaign, role = campaign_and_role
    my_membership = get_campaign_membership(db, user.id, campaign.id)

    active_memberships = db.execute(
        select(CampaignMembership)
        .where(
            CampaignMembership.campaign_id == campaign.id,
            CampaignMembership.status == STATUS_ACTIVE,
        )
        .order_by(CampaignMembership.created_at.asc())
    ).scalars().all()
    active_members = [
        SimpleNamespace(
            id=member.id,
            user_id=member.user_id,
            role=member.role,
            player_name=member.player_name,
            public_username=get_public_username(db, member.user_id, campaign_id=campaign.id),
        )
        for member in active_memberships
    ]

    pending_memberships = db.execute(
        select(CampaignMembership)
        .where(
            CampaignMembership.campaign_id == campaign.id,
            CampaignMembership.status == STATUS_INVITED,
        )
        .order_by(CampaignMembership.created_at.asc())
    ).scalars().all()
    pending_invites = [
        SimpleNamespace(
            id=invitation.id,
            user_id=invitation.user_id,
            role=invitation.role,
            player_name=invitation.player_name,
            public_username=get_public_username(db, invitation.user_id, campaign_id=campaign.id),
        )
        for invitation in pending_memberships
    ]

    maps = db.execute(
        select(Map)
        .where(Map.campaign_id == campaign.id)
        .order_by(func.lower(Map.name).asc(), Map.name.asc())
    ).scalars().all()

    attachable_maps = []
    if role == ROLE_GAMEMASTER:
        attachable_maps = db.execute(
            select(Map)
            .join(MapMembership, MapMembership.map_id == Map.id)
            .where(
                Map.campaign_id.is_(None),
                MapMembership.user_id == user.id,
                MapMembership.role == ROLE_GAMEMASTER,
                MapMembership.status == STATUS_ACTIVE,
            )
            .order_by(Map.created_at.desc())
        ).scalars().all()

    return templates.TemplateResponse(
        request,
        "campaign_detail.html",
        {
            "current_user": user,
            "campaign": campaign,
            "current_role": role,
            "my_membership": my_membership,
            "active_members": active_members,
            "pending_invites": pending_invites,
            "maps": maps,
            "attachable_maps": attachable_maps,
        },
    )


@router.post("/campaigns/{campaign_id}/settings/player-pins", name="toggle_campaign_player_pins")
def toggle_campaign_player_pins(
    request: Request,
    campaign: Campaign = Depends(require_campaign_gm),
    db: Session = Depends(get_db),
):
    campaign.allow_player_pins = not campaign.allow_player_pins
    db.commit()
    state_label = "enabled" if campaign.allow_player_pins else "disabled"
    flash(request, f"Player pin editing {state_label} for all maps in this campaign.", "info")
    return RedirectResponse(
        url=request.url_for("campaign_detail", campaign_id=campaign.id),
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/campaigns/{campaign_id}/maps/create", name="create_campaign_map")
def create_campaign_map(
    request: Request,
    name: str = Form(""),
    description: str = Form(""),
    pdf_file: UploadFile = File(...),
    campaign: Campaign = Depends(require_campaign_gm),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    clean_name = name.strip()
    if not clean_name:
        flash(request, "Map name is required.", "error")
        return RedirectResponse(
            url=request.url_for("campaign_detail", campaign_id=campaign.id),
            status_code=status.HTTP_303_SEE_OTHER,
        )

    stored_filename, err = save_uploaded_map_asset(
        pdf_file,
        request.app.state.upload_folder,
        request.app.state.max_upload_bytes,
    )
    if err:
        flash(request, err, "error")
        return RedirectResponse(
            url=request.url_for("campaign_detail", campaign_id=campaign.id),
            status_code=status.HTTP_303_SEE_OTHER,
        )

    new_map = Map(
        campaign_id=campaign.id,
        name=clean_name,
        description=description.strip() or None,
        pdf_filename=stored_filename,
        created_by_id=user.id,
    )
    db.add(new_map)
    db.commit()
    db.refresh(new_map)

    flash(request, f'Map "{new_map.name}" created in "{campaign.name}" with an empty location list.', "success")
    return RedirectResponse(
        url=request.url_for("view_map", map_id=new_map.id),
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/maps/create", name="create_standalone_map")
def create_standalone_map(
    request: Request,
    name: str = Form(""),
    description: str = Form(""),
    player_name: str = Form(""),
    pdf_file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    clean_name = name.strip()
    if not clean_name:
        flash(request, "Map name is required.", "error")
        return RedirectResponse(url=request.url_for("dashboard"), status_code=status.HTTP_303_SEE_OTHER)

    stored_filename, err = save_uploaded_map_asset(
        pdf_file,
        request.app.state.upload_folder,
        request.app.state.max_upload_bytes,
    )
    if err:
        flash(request, err, "error")
        return RedirectResponse(url=request.url_for("dashboard"), status_code=status.HTTP_303_SEE_OTHER)

    new_map = Map(
        campaign_id=None,
        name=clean_name,
        description=description.strip() or None,
        pdf_filename=stored_filename,
        created_by_id=user.id,
    )
    db.add(new_map)
    db.flush()

    db.add(
        MapMembership(
            map_id=new_map.id,
            user_id=user.id,
            role=ROLE_GAMEMASTER,
            status=STATUS_ACTIVE,
            player_name=player_name.strip() or user.username,
            invited_by_id=user.id,
        )
    )
    db.commit()
    db.refresh(new_map)

    flash(request, f'Standalone map "{new_map.name}" created!', "success")
    return RedirectResponse(
        url=request.url_for("view_map", map_id=new_map.id),
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/maps/{map_id}/attach", name="attach_map")
def attach_map(
    request: Request,
    campaign_id: str = Form(""),
    map_obj: Map = Depends(require_map_gm),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    raw_campaign_id = campaign_id.strip()
    if not raw_campaign_id.isdigit():
        flash(request, "Please select a valid target campaign.", "error")
        return RedirectResponse(
            url=request.url_for("view_map", map_id=map_obj.id),
            status_code=status.HTTP_303_SEE_OTHER,
        )

    campaign_obj = db.get(Campaign, int(raw_campaign_id))
    if campaign_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")

    ok, msg = attach_map_to_campaign(db, map_obj, campaign_obj, user.id)
    flash(request, msg, "success" if ok else "error")
    if ok:
        return RedirectResponse(
            url=request.url_for("campaign_detail", campaign_id=campaign_obj.id),
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        url=request.url_for("view_map", map_id=map_obj.id),
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/maps/{map_id}", name="view_map")
def view_map(
    request: Request,
    map_and_role: tuple[Map, str] = Depends(require_map_member),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    map_obj, effective_role = map_and_role
    can_players_modify_pins = player_pins_enabled(db, map_obj)
    active_members = get_active_members_for_map(db, map_obj)

    pending_map_invites = []
    if effective_role == ROLE_GAMEMASTER:
        pending_map_memberships = db.execute(
            select(MapMembership)
            .where(
                MapMembership.map_id == map_obj.id,
                MapMembership.status == STATUS_INVITED,
            )
            .order_by(MapMembership.created_at.asc())
        ).scalars().all()
        pending_map_invites = [
            SimpleNamespace(
                id=invitation.id,
                user_id=invitation.user_id,
                role=invitation.role,
                player_name=invitation.player_name,
                public_username=get_public_username(db, invitation.user_id, map_id=map_obj.id),
            )
            for invitation in pending_map_memberships
        ]

    gm_campaigns = []
    if map_obj.campaign_id is None and effective_role == ROLE_GAMEMASTER:
        gm_campaigns = db.execute(
            select(Campaign)
            .join(CampaignMembership, CampaignMembership.campaign_id == Campaign.id)
            .where(
                CampaignMembership.user_id == user.id,
                CampaignMembership.role == ROLE_GAMEMASTER,
                CampaignMembership.status == STATUS_ACTIVE,
            )
            .order_by(Campaign.name.asc())
        ).scalars().all()

    locations_count = db.execute(
        select(func.count(Location.id)).where(Location.map_id == map_obj.id)
    ).scalar() or 0
    markers = db.execute(
        select(Location)
        .where(
            Location.map_id == map_obj.id,
            Location.x.is_not(None),
            Location.y.is_not(None),
        )
        .order_by(Location.location_id.asc())
    ).scalars().all()

    standalone_map_members = []
    if map_obj.campaign_id is None and effective_role == ROLE_GAMEMASTER:
        standalone_map_members = db.execute(
            select(MapMembership)
            .where(
                MapMembership.map_id == map_obj.id,
                MapMembership.status == STATUS_ACTIVE,
            )
            .order_by(MapMembership.created_at.asc())
        ).scalars().all()

    return templates.TemplateResponse(
        request,
        "map_viewer.html",
        {
            "current_user": user,
            "map_obj": map_obj,
            "map_asset_type": os.path.splitext(map_obj.pdf_filename)[1].lower().lstrip("."),
            "current_role": effective_role,
            "player_pins_enabled": can_players_modify_pins,
            "player_name": get_effective_player_name(db, user, map_obj),
            "active_members": active_members,
            "standalone_map_members": standalone_map_members,
            "pending_map_invites": pending_map_invites,
            "gm_campaigns": gm_campaigns,
            "locations_count": locations_count,
            "markers_json": _serialize_markers(db, map_obj.id),
            "markers": [
                {"record_id": marker.id, "marker_id": marker.location_id, "x": marker.x, "y": marker.y}
                for marker in markers
            ],
            "map_ready": True,
        },
    )


def _can_player_access_map(db: Session, map_obj: Map, effective_role: str) -> bool:
    """Return True if the user can view/interact with the map PDF and markers."""
    return (
        effective_role == ROLE_GAMEMASTER
        or map_obj.markers_configured
        or player_pins_enabled(db, map_obj)
    )


@router.get("/maps/{map_id}/pdf", name="get_map_pdf")
def get_map_pdf(
    request: Request,
    map_and_role: tuple[Map, str] = Depends(require_map_member),
    db: Session = Depends(get_db),
):
    map_obj, effective_role = map_and_role
    if not _can_player_access_map(db, map_obj, effective_role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This map is not available yet.")
    extension = os.path.splitext(map_obj.pdf_filename)[1].lower()
    media_types = {
        ".pdf": "application/pdf",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".svg": "image/svg+xml",
    }
    media_type = media_types.get(extension)
    if media_type is None:
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail="Unsupported map file type.")
    upload_path = os.path.join(request.app.state.upload_folder, map_obj.pdf_filename)
    docs_path = os.path.join(request.app.state.documents_folder, map_obj.pdf_filename)
    headers = {"X-Content-Type-Options": "nosniff"}
    if extension == ".svg":
        headers["Content-Security-Policy"] = "default-src 'none'; sandbox"

    if os.path.exists(upload_path):
        return FileResponse(
            upload_path,
            media_type=media_type,
            headers=headers,
            content_disposition_type="inline",
        )
    if os.path.exists(docs_path):
        return FileResponse(
            docs_path,
            media_type=media_type,
            headers=headers,
            content_disposition_type="inline",
        )

    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Map file not found.")


@router.post("/maps/{map_id}/markers", name="save_markers")
async def save_markers(
    request: Request,
    map_obj: Map = Depends(require_map_gm),
    db: Session = Depends(get_db),
):
    try:
        payload = await request.json()
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON payload.")

    if not isinstance(payload, list) or not payload:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Add at least one marker.")

    marker_ids = set()
    record_ids = set()
    validated = []
    for item in payload:
        if not isinstance(item, dict):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Invalid marker data.")
        marker_id = item.get("marker_id")
        record_id = item.get("record_id")
        x = item.get("x")
        y = item.get("y")
        if isinstance(marker_id, bool) or not isinstance(marker_id, int) or marker_id < 1:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Marker IDs must be positive integers.")
        if marker_id in marker_ids:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Marker IDs must be unique.")
        if record_id is not None and (isinstance(record_id, bool) or not isinstance(record_id, int) or record_id < 1):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Invalid marker record.")
        if record_id is not None and record_id in record_ids:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Marker records must be unique.")
        if any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in (x, y)):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Marker coordinates must be numbers.")
        if not math.isfinite(x) or not math.isfinite(y) or not (0 <= x <= 1 and 0 <= y <= 1):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Marker coordinates must be between 0 and 1.")
        marker_ids.add(marker_id)
        if record_id is not None:
            record_ids.add(record_id)
        validated.append({"record_id": record_id, "marker_id": marker_id, "x": float(x), "y": float(y)})

    all_locations = db.execute(select(Location).where(Location.map_id == map_obj.id)).scalars().all()
    placed_locations = {location.id: location for location in all_locations if location.x is not None and location.y is not None}
    all_locations_by_id = {location.id: location for location in all_locations}
    legacy_locations_by_marker_id = {
        location.location_id: location
        for location in all_locations
        if location.x is None or location.y is None
    }
    for marker in validated:
        if marker["record_id"] is None and marker["marker_id"] in legacy_locations_by_marker_id:
            legacy_location = legacy_locations_by_marker_id[marker["marker_id"]]
            marker["record_id"] = legacy_location.id
            record_ids.add(legacy_location.id)
    if not record_ids.issubset(all_locations_by_id):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="A marker does not belong to this map.")
    retained_record_ids = record_ids
    unplaced_legacy_ids = {
        location.location_id
        for location in legacy_locations_by_marker_id.values()
        if location.id not in retained_record_ids
    }
    if marker_ids.intersection(unplaced_legacy_ids):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="A marker ID is already used by an unplaced location.")

    for record_id, location in placed_locations.items():
        if record_id not in retained_record_ids:
            db.delete(location)
    is_postgresql = db.get_bind().dialect.name == "postgresql"
    if is_postgresql:
        db.flush()
        db.execute(
            text("SELECT public.app_stage_marker_ids(:map_id, CAST(:ids AS integer[]))"),
            {"map_id": map_obj.id, "ids": list(retained_record_ids)},
        )
    else:
        for record_id in retained_record_ids:
            location = all_locations_by_id.get(record_id)
            if location is not None:
                location.location_id = -location.id
    db.flush()

    for marker in validated:
        location = all_locations_by_id.get(marker["record_id"]) if marker["record_id"] is not None else None
        if location is None:
            location = Location(
                map_id=map_obj.id,
                location_id=marker["marker_id"],
                name=f"Marker {marker['marker_id']}",
                description=None,
                x=marker["x"],
                y=marker["y"],
            )
            db.add(location)
        elif is_postgresql:
            db.execute(
                text(
                    "SELECT public.app_update_marker_position(" 
                    ":map_id, :location_id, :marker_id, :x, :y)"
                ),
                {
                    "map_id": map_obj.id,
                    "location_id": marker["record_id"],
                    "marker_id": marker["marker_id"],
                    "x": marker["x"],
                    "y": marker["y"],
                },
            )
        else:
            location.location_id = marker["marker_id"]
            location.x = marker["x"]
            location.y = marker["y"]

    map_obj.markers_configured = True
    db.commit()
    saved_markers = db.execute(
        select(Location)
        .where(
            Location.map_id == map_obj.id,
            Location.x.is_not(None),
            Location.y.is_not(None),
        )
        .order_by(Location.location_id.asc())
    ).scalars().all()
    return JSONResponse(
        {
            "markers": [
                {"record_id": marker.id, "marker_id": marker.location_id, "x": marker.x, "y": marker.y}
                for marker in saved_markers
            ],
            "markers_configured": map_obj.markers_configured,
        }
    )


def _get_positioned_location(db: Session, map_id: int, marker_id: int) -> Optional[Location]:
    """Fetch a location on a map that has either percentage or legacy fractional coordinates."""
    return db.execute(
        select(Location).where(
            Location.map_id == map_id,
            Location.location_id == marker_id,
            or_(
                and_(Location.x_pct.is_not(None), Location.y_pct.is_not(None)),
                and_(Location.x.is_not(None), Location.y.is_not(None)),
            ),
        )
    ).scalar_one_or_none()


@router.get("/maps/{map_id}/locations/{marker_id}", name="get_location")
def get_location(
    request: Request,
    marker_id: int,
    map_and_role: tuple[Map, str] = Depends(require_map_member),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    map_obj, effective_role = map_and_role
    if not _can_player_access_map(db, map_obj, effective_role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This map is not available yet.")
    can_players_modify_pins = player_pins_enabled(db, map_obj)
    location = _get_positioned_location(db, map_obj.id, marker_id)
    if location is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Marker not found.")
    location_notes = None
    if effective_role == ROLE_GAMEMASTER:
        secret = db.get(LocationSecret, location.id)
        location_notes = secret.notes if secret is not None else None

    return templates.TemplateResponse(
        request,
        "partials/location_card.html",
        {
            "current_user": user,
            "map_obj": map_obj,
            "location": location,
            "location_description_html": sanitize_rich_text(location.description),
            "label": str(marker_id),
            "current_role": effective_role,
            "player_pins_enabled": can_players_modify_pins,
            "location_notes": location_notes,
        },
    )


@router.post("/maps/{map_id}/locations/{marker_id}/save", name="save_location")
def save_location(
    request: Request,
    marker_id: int,
    loc_name: str = Form("", alias="name"),
    description: str = Form(""),
    notes: Optional[str] = Form(None),
    map_and_role: tuple[Map, str] = Depends(require_map_member),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    map_obj, effective_role = map_and_role
    if not _can_player_access_map(db, map_obj, effective_role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This map is not available yet.")
    if effective_role != ROLE_GAMEMASTER and not player_pins_enabled(db, map_obj):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="The Game Master has disabled player pin editing.")
    new_name = loc_name.strip() or f"Marker {marker_id}"
    clean_desc = sanitize_rich_text(description)
    location = _get_positioned_location(db, map_obj.id, marker_id)
    if location is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Marker not found.")

    location.name = new_name
    location.description = clean_desc
    location_notes = None
    if effective_role == ROLE_GAMEMASTER and notes is not None:
        secret = db.get(LocationSecret, location.id)
        if secret is None:
            secret = LocationSecret(location_id=location.id, notes=notes.strip())
            db.add(secret)
        else:
            secret.notes = notes.strip()
        location_notes = secret.notes

    db.commit()
    db.refresh(location)
    if effective_role == ROLE_GAMEMASTER and notes is None:
        secret = db.get(LocationSecret, location.id)
        location_notes = secret.notes if secret is not None else None
    return templates.TemplateResponse(
        request,
        "partials/location_card.html",
        {
            "current_user": user,
            "map_obj": map_obj,
            "location": location,
            "location_description_html": clean_desc,
            "label": str(marker_id),
            "current_role": effective_role,
            "player_pins_enabled": effective_role == ROLE_GAMEMASTER or player_pins_enabled(db, map_obj),
            "location_notes": location_notes,
        },
    )


def _render_general_notes(
    request: Request,
    map_obj: Map,
    location: Location,
    current_role: str,
    can_edit: bool,
) -> Any:
    return templates.TemplateResponse(
        request,
        "partials/general_notes.html",
        {
            "map_obj": map_obj,
            "location": location,
            "current_role": current_role,
            "can_edit": can_edit,
            "general_notes_html": sanitize_rich_text(location.general_notes),
        },
    )


@router.get(
    "/maps/{map_id}/locations/{marker_id}/notes",
    name="get_location_general_notes",
)
def get_location_general_notes(
    request: Request,
    marker_id: int,
    map_and_role: tuple[Map, str] = Depends(require_map_member),
    db: Session = Depends(get_db),
) -> Any:
    map_obj, effective_role = map_and_role
    if not _can_player_access_map(db, map_obj, effective_role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This map is not available yet.")
    location = _get_positioned_location(db, map_obj.id, marker_id)
    if location is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Marker not found.")
    can_edit = effective_role == ROLE_GAMEMASTER or player_pins_enabled(db, map_obj)
    return _render_general_notes(request, map_obj, location, effective_role, can_edit)


@router.post(
    "/maps/{map_id}/locations/{marker_id}/notes",
    name="save_location_general_notes",
)
def save_location_general_notes(
    request: Request,
    marker_id: int,
    general_notes: str = Form(""),
    map_and_role: tuple[Map, str] = Depends(require_map_member),
    db: Session = Depends(get_db),
) -> Any:
    map_obj, effective_role = map_and_role
    if not _can_player_access_map(db, map_obj, effective_role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This map is not available yet.")
    can_edit = effective_role == ROLE_GAMEMASTER or player_pins_enabled(db, map_obj)
    if not can_edit:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="The Game Master has disabled player pin editing.")
    location = _get_positioned_location(db, map_obj.id, marker_id)
    if location is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Marker not found.")
    location.general_notes = sanitize_rich_text(general_notes)
    db.commit()
    db.refresh(location)
    return _render_general_notes(request, map_obj, location, effective_role, can_edit)


@router.post("/campaigns/{campaign_id}/invite", name="invite_to_campaign")
def invite_to_campaign(
    request: Request,
    identifier: str = Form(""),
    player_name: str = Form(""),
    campaign: Campaign = Depends(require_campaign_gm),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ok, msg = invite_user_to_campaign(
        db,
        campaign,
        identifier.strip(),
        user.id,
        player_name=player_name.strip() or None,
    )
    flash(request, msg, "success" if ok else "error")
    return RedirectResponse(
        url=request.url_for("campaign_detail", campaign_id=campaign.id),
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post(
    "/campaigns/{campaign_id}/members/{membership_id}/transfer-ownership",
    name="transfer_campaign_ownership",
)
def transfer_campaign_ownership(
    request: Request,
    membership_id: int,
    user: User = Depends(get_current_user),
    campaign: Campaign = Depends(require_campaign_gm),
    db: Session = Depends(get_db),
):
    target = db.get(CampaignMembership, membership_id)
    if target is None or target.campaign_id != campaign.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)

    if target.status != STATUS_ACTIVE or target.role != ROLE_PLAYER or target.user_id == user.id:
        flash(request, "Ownership can only be transferred to an active campaign player.", "error")
        return RedirectResponse(
            url=request.url_for("campaign_detail", campaign_id=campaign.id),
            status_code=status.HTTP_303_SEE_OTHER,
        )

    if db.get_bind().dialect.name == "postgresql":
        transferred = db.execute(
            select(func.app_transfer_campaign_ownership(campaign.id, target.id))
        ).scalar_one()
    else:
        active_gamemasters = db.execute(
            select(CampaignMembership).where(
                CampaignMembership.campaign_id == campaign.id,
                CampaignMembership.status == STATUS_ACTIVE,
                CampaignMembership.role == ROLE_GAMEMASTER,
            )
        ).scalars().all()
        for membership in active_gamemasters:
            membership.role = ROLE_PLAYER
        target.role = ROLE_GAMEMASTER
        transferred = True
    if not transferred:
        flash(request, "Ownership can only be transferred to an active campaign player.", "error")
        return RedirectResponse(
            url=request.url_for("campaign_detail", campaign_id=campaign.id),
            status_code=status.HTTP_303_SEE_OTHER,
        )
    db.commit()
    flash(
        request,
        f'Campaign ownership transferred to {get_public_username(db, target.user_id, campaign_id=campaign.id)}. You are now a player.',
        "success",
    )
    return RedirectResponse(
        url=request.url_for("campaign_detail", campaign_id=campaign.id),
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/maps/{map_id}/invite", name="invite_to_map")
def invite_to_map(
    request: Request,
    identifier: str = Form(""),
    player_name: str = Form(""),
    map_obj: Map = Depends(require_map_gm),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    clean_role = ROLE_PLAYER

    ok, msg = invite_user_to_map(
        db,
        map_obj,
        identifier.strip(),
        user.id,
        role=clean_role,
        player_name=player_name.strip() or None,
    )
    flash(request, msg, "success" if ok else "error")
    return RedirectResponse(
        url=request.url_for("view_map", map_id=map_obj.id),
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/invitations/campaign/{membership_id}/respond", name="respond_campaign_invite")
def respond_campaign_invite(
    request: Request,
    membership_id: int,
    action: str = Form(""),
    player_name: str = Form(""),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    membership = db.get(CampaignMembership, membership_id)
    if membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    if membership.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN)

    clean_action = action.strip().lower()
    custom_name = player_name.strip()
    if clean_action == "accept":
        membership.status = STATUS_ACTIVE
        if custom_name:
            membership.player_name = custom_name
        db.commit()
        flash(request, f'You joined "{membership.campaign.name}"!', "success")
    elif clean_action == "decline":
        membership.status = STATUS_DECLINED
        db.commit()
        flash(request, f'Declined invitation to "{membership.campaign.name}".', "info")
    else:
        flash(request, "Invalid invitation action.", "error")

    return RedirectResponse(url=request.url_for("dashboard"), status_code=status.HTTP_303_SEE_OTHER)


@router.post("/invitations/map/{membership_id}/respond", name="respond_map_invite")
def respond_map_invite(
    request: Request,
    membership_id: int,
    action: str = Form(""),
    player_name: str = Form(""),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    membership = db.get(MapMembership, membership_id)
    if membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    if membership.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN)

    clean_action = action.strip().lower()
    custom_name = player_name.strip()
    if clean_action == "accept":
        membership.status = STATUS_ACTIVE
        if custom_name:
            membership.player_name = custom_name
        db.commit()
        flash(request, f'You joined map "{membership.map.name}"!', "success")
    elif clean_action == "decline":
        membership.status = STATUS_DECLINED
        db.commit()
        flash(request, f'Declined invitation to "{membership.map.name}".', "info")
    else:
        flash(request, "Invalid invitation action.", "error")

    return RedirectResponse(url=request.url_for("dashboard"), status_code=status.HTTP_303_SEE_OTHER)


@router.post("/campaigns/{campaign_id}/player-name", name="update_campaign_player_name")
def update_campaign_player_name(
    request: Request,
    player_name: str = Form(""),
    campaign_and_role: tuple[Campaign, str] = Depends(require_campaign_member),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    campaign, _ = campaign_and_role
    membership = get_campaign_membership(db, user.id, campaign.id)
    new_name = player_name.strip()
    if not new_name or len(new_name) > 80:
        flash(request, "Player name must be between 1 and 80 characters.", "error")
    else:
        membership.player_name = new_name
        db.commit()
        flash(request, "Campaign player name updated.", "success")

    return RedirectResponse(
        url=request.url_for("campaign_detail", campaign_id=campaign.id),
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/campaigns/{campaign_id}/members/{membership_id}/remove", name="remove_campaign_member")
def remove_campaign_member(
    request: Request,
    membership_id: int,
    campaign: Campaign = Depends(require_campaign_gm),
    db: Session = Depends(get_db),
):
    target = db.get(CampaignMembership, membership_id)
    if target is None or target.campaign_id != campaign.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)

    if target.role == ROLE_GAMEMASTER and target.status == STATUS_ACTIVE:
        gm_count = db.execute(
            select(func.count(CampaignMembership.id)).where(
                CampaignMembership.campaign_id == campaign.id,
                CampaignMembership.role == ROLE_GAMEMASTER,
                CampaignMembership.status == STATUS_ACTIVE,
            )
        ).scalar() or 0
        if gm_count <= 1:
            flash(request, "Cannot remove the last active Game Master from a campaign.", "error")
            return RedirectResponse(
                url=request.url_for("campaign_detail", campaign_id=campaign.id),
                status_code=status.HTTP_303_SEE_OTHER,
            )

    db.delete(target)
    db.commit()
    flash(request, "Member removed from campaign.", "info")
    return RedirectResponse(
        url=request.url_for("campaign_detail", campaign_id=campaign.id),
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/maps/{map_id}/members/{membership_id}/remove", name="remove_map_member")
def remove_map_member(
    request: Request,
    membership_id: int,
    map_obj: Map = Depends(require_map_gm),
    db: Session = Depends(get_db),
):
    target = db.get(MapMembership, membership_id)
    if target is None or target.map_id != map_obj.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)

    if map_obj.campaign_id is None and target.role == ROLE_GAMEMASTER and target.status == STATUS_ACTIVE:
        gm_count = db.execute(
            select(func.count(MapMembership.id)).where(
                MapMembership.map_id == map_obj.id,
                MapMembership.role == ROLE_GAMEMASTER,
                MapMembership.status == STATUS_ACTIVE,
            )
        ).scalar() or 0
        if gm_count <= 1:
            flash(request, "Cannot remove the last active Game Master from a standalone map.", "error")
            return RedirectResponse(
                url=request.url_for("view_map", map_id=map_obj.id),
                status_code=status.HTTP_303_SEE_OTHER,
            )

    db.delete(target)
    db.commit()
    flash(request, "Member removed from map.", "info")
    return RedirectResponse(
        url=request.url_for("view_map", map_id=map_obj.id),
        status_code=status.HTTP_303_SEE_OTHER,
    )


class MarkerPayload(BaseModel):
    location_id: int
    x_pct: Optional[float] = None
    y_pct: Optional[float] = None
    name: Optional[str] = None
    description: Optional[str] = None


class SaveMarkersRequest(BaseModel):
    markers: list[MarkerPayload]


PRESENCE_HEARTBEAT_INTERVAL_SECONDS = 30
PRESENCE_HEARTBEAT_TIMEOUT_SECONDS = 5


class PresenceHeartbeatTimeout(Exception):
    pass


class MapPresenceManager:
    """In-memory WebSocket presence registry per map_id."""

    def __init__(self):
        self.active: dict[int, dict[WebSocket, dict]] = {}

    async def connect(self, map_id: int, websocket: WebSocket, user_info: dict) -> None:
        await websocket.accept()
        self.active.setdefault(map_id, {})[websocket] = user_info
        await self.broadcast(map_id)

    async def disconnect(self, map_id: int, websocket: WebSocket) -> None:
        conns = self.active.get(map_id)
        if conns and websocket in conns:
            conns.pop(websocket, None)
            if not conns:
                self.active.pop(map_id, None)
        await self.broadcast(map_id)

    def get_online_users(self, map_id: int) -> list[dict]:
        conns = self.active.get(map_id, {})
        unique: dict[int, dict] = {}
        for info in conns.values():
            unique[info["user_id"]] = info
        return sorted(unique.values(), key=lambda u: (0 if u["role"] == ROLE_GAMEMASTER else 1, u["player_name"].lower()))

    async def broadcast(self, map_id: int) -> None:
        conns = self.active.get(map_id)
        if not conns:
            return
        while conns:
            payload = {"type": "presence", "users": self.get_online_users(map_id)}
            dead = []
            for ws in list(conns.keys()):
                try:
                    await ws.send_json(payload)
                except Exception:
                    dead.append(ws)
            if not dead:
                break
            for ws in dead:
                conns.pop(ws, None)
        if not conns:
            self.active.pop(map_id, None)


presence_manager = MapPresenceManager()


async def _run_presence_heartbeat(
    websocket: WebSocket,
    heartbeat_state: dict,
) -> None:
    sequence = 0
    while True:
        await asyncio.sleep(PRESENCE_HEARTBEAT_INTERVAL_SECONDS)
        sequence += 1
        heartbeat_state["sequence"] = sequence
        heartbeat_state["pong"].clear()
        await websocket.send_json({"type": "ping", "seq": sequence})
        try:
            await asyncio.wait_for(
                heartbeat_state["pong"].wait(),
                timeout=PRESENCE_HEARTBEAT_TIMEOUT_SECONDS,
            )
        except TimeoutError as exc:
            raise PresenceHeartbeatTimeout from exc


async def _receive_presence_messages(
    websocket: WebSocket,
    heartbeat_state: dict,
) -> None:
    while True:
        text = await websocket.receive_text()
        try:
            message = json.loads(text)
        except json.JSONDecodeError:
            continue
        if (
            isinstance(message, dict)
            and message.get("type") == "pong"
            and message.get("seq") == heartbeat_state["sequence"]
        ):
            heartbeat_state["pong"].set()


def _is_trusted_ws_origin(websocket: WebSocket) -> bool:
    """Validate WebSocket Origin against trusted origins or the request Host."""
    origin = websocket.headers.get("origin")
    if not origin:
        return True
    normalized = origin.strip().rstrip("/")
    if normalized in settings.TRUSTED_ORIGINS:
        return True
    parsed = urlparse(normalized)
    host = websocket.headers.get("host", "")
    return parsed.scheme in ("http", "https") and bool(host) and parsed.netloc == host


@router.websocket("/ws/maps/{map_id}")
async def map_presence_ws(
    websocket: WebSocket,
    map_id: int,
    db: Session = Depends(get_db),
):
    if not _is_trusted_ws_origin(websocket):
        await websocket.close(code=1008)
        return

    token = websocket.cookies.get(settings.ACCESS_TOKEN_COOKIE_NAME)
    user = resolve_user_from_token(db, token)
    map_obj = db.get(Map, map_id)
    if user is None or map_obj is None:
        await websocket.close(code=1008)
        return

    role = get_effective_map_role(db, user.id, map_obj)
    if role is None:
        await websocket.close(code=1008)
        return

    user_info = {
        "user_id": user.id,
        "player_name": get_effective_player_name(db, user, map_obj),
        "role": role,
    }
    await presence_manager.connect(map_id, websocket, user_info)
    heartbeat_state = {
        "sequence": 0,
        "pong": asyncio.Event(),
    }
    receive_task = asyncio.create_task(
        _receive_presence_messages(websocket, heartbeat_state)
    )
    heartbeat_task = asyncio.create_task(
        _run_presence_heartbeat(websocket, heartbeat_state)
    )
    try:
        done, _ = await asyncio.wait(
            (receive_task, heartbeat_task),
            return_when=asyncio.FIRST_COMPLETED,
        )
        await next(iter(done))
    except PresenceHeartbeatTimeout:
        try:
            await websocket.close(code=1001)
        except (WebSocketDisconnect, RuntimeError):
            pass
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        for task in (receive_task, heartbeat_task):
            if not task.done():
                task.cancel()
        await asyncio.gather(receive_task, heartbeat_task, return_exceptions=True)
        await presence_manager.disconnect(map_id, websocket)


@router.post("/campaigns/{campaign_id}/delete", name="delete_campaign")
def delete_campaign(
    request: Request,
    campaign: Campaign = Depends(require_campaign_gm),
    db: Session = Depends(get_db),
):
    camp_name = campaign.name
    delete_campaign_and_assets(db, campaign, request.app.state.upload_folder)
    flash(request, f'Campaign "{camp_name}" deleted.', "info")
    return RedirectResponse(url=request.url_for("dashboard"), status_code=status.HTTP_303_SEE_OTHER)


@router.post("/maps/{map_id}/delete", name="delete_map")
def delete_map(
    request: Request,
    map_obj: Map = Depends(require_map_gm),
    db: Session = Depends(get_db),
):
    campaign_id = map_obj.campaign_id
    map_name = map_obj.name
    delete_map_and_assets(db, map_obj, request.app.state.upload_folder)
    flash(request, f'Map "{map_name}" deleted.', "info")
    if campaign_id is not None:
        return RedirectResponse(
            url=request.url_for("campaign_detail", campaign_id=campaign_id),
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(url=request.url_for("dashboard"), status_code=status.HTTP_303_SEE_OTHER)


@router.post("/maps/{map_id}/settings/player-pins", name="toggle_player_pins")
def toggle_player_pins(
    request: Request,
    map_obj: Map = Depends(require_map_gm),
    db: Session = Depends(get_db),
):
    map_obj.allow_player_pins = not map_obj.allow_player_pins
    db.commit()
    state_label = "enabled" if map_obj.allow_player_pins else "disabled"
    flash(request, f"Player pin creation/deletion {state_label}.", "info")
    return RedirectResponse(
        url=request.url_for("view_map", map_id=map_obj.id),
        status_code=status.HTTP_303_SEE_OTHER,
    )


def _serialize_markers(db: Session, map_id: int) -> list[dict]:
    locs = db.execute(
        select(Location)
        .where(Location.map_id == map_id)
        .order_by(Location.location_id.asc())
    ).scalars().all()
    return [
        {
            "id": loc.id,
            "location_id": loc.location_id,
            "name": loc.name,
            "description": loc.description or "",
            "x_pct": loc.x_pct if loc.x_pct is not None else (
                loc.x * 100 if loc.x is not None else None
            ),
            "y_pct": loc.y_pct if loc.y_pct is not None else (
                loc.y * 100 if loc.y is not None else None
            ),
        }
        for loc in locs
    ]


@router.get("/maps/{map_id}/markers", name="list_markers")
def list_markers(
    map_and_role: tuple[Map, str] = Depends(require_map_member),
    db: Session = Depends(get_db),
):
    map_obj, _ = map_and_role
    return JSONResponse({"markers": _serialize_markers(db, map_obj.id)})


@router.post("/maps/{map_id}/markers/save", name="save_markers")
def save_markers(
    body: SaveMarkersRequest,
    map_and_role: tuple[Map, str] = Depends(require_map_member),
    db: Session = Depends(get_db),
):
    map_obj, effective_role = map_and_role
    if effective_role != ROLE_GAMEMASTER and not player_pins_enabled(db, map_obj):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The Game Master has disabled player pin editing.",
        )

    for item in body.markers:
        loc = db.execute(
            select(Location).where(
                Location.map_id == map_obj.id,
                Location.location_id == item.location_id,
            )
        ).scalar_one_or_none()
        if loc:
            if item.x_pct is not None:
                loc.x_pct = item.x_pct
            if item.y_pct is not None:
                loc.y_pct = item.y_pct
            if item.name is not None and item.name.strip():
                loc.name = item.name.strip()
            if item.description is not None:
                loc.description = item.description.strip()
        else:
            db.add(
                Location(
                    map_id=map_obj.id,
                    location_id=item.location_id,
                    x_pct=item.x_pct,
                    y_pct=item.y_pct,
                    name=(item.name or "").strip() or f"Location {item.location_id}",
                    description=(item.description or "").strip() or None,
                )
            )

    if effective_role == ROLE_GAMEMASTER and body.markers:
        map_obj.markers_configured = True

    db.commit()
    return JSONResponse({"ok": True, "markers": _serialize_markers(db, map_obj.id)})


@router.delete("/maps/{map_id}/locations/{location_id}", name="delete_marker")
def delete_marker(
    location_id: int,
    map_and_role: tuple[Map, str] = Depends(require_map_member),
    db: Session = Depends(get_db),
):
    map_obj, effective_role = map_and_role
    if effective_role != ROLE_GAMEMASTER and not player_pins_enabled(db, map_obj):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The Game Master has disabled player pin editing.",
        )

    loc = db.execute(
        select(Location).where(
            Location.map_id == map_obj.id,
            Location.location_id == location_id,
        )
    ).scalar_one_or_none()
    if loc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Marker not found.")

    if db.get_bind().dialect.name == "postgresql":
        deleted = db.execute(
            select(func.app_delete_location_and_reindex(map_obj.id, location_id))
        ).scalar_one()
        if not deleted:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Marker not found.")
    else:
        db.delete(loc)
        db.flush()
        reindex_locations_after_delete(db, map_obj.id)
    db.commit()

    return JSONResponse({
        "ok": True,
        "deleted_location_id": location_id,
        "markers": _serialize_markers(db, map_obj.id),
    })
