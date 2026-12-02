import os
from typing import Optional
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from project.database import get_db
from project.templating import templates, flash
from project.auth.dependencies import get_optional_user, get_current_user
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
    attach_map_to_campaign,
    invite_user_to_campaign,
    invite_user_to_map,
    save_uploaded_pdf,
    parse_marker_id,
    find_location_for_map,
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
        .order_by(Map.created_at.desc())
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

    active_members = db.execute(
        select(CampaignMembership)
        .where(
            CampaignMembership.campaign_id == campaign.id,
            CampaignMembership.status == STATUS_ACTIVE,
        )
        .order_by(CampaignMembership.created_at.asc())
    ).scalars().all()

    pending_invites = db.execute(
        select(CampaignMembership)
        .where(
            CampaignMembership.campaign_id == campaign.id,
            CampaignMembership.status == STATUS_INVITED,
        )
        .order_by(CampaignMembership.created_at.asc())
    ).scalars().all()

    maps = db.execute(
        select(Map)
        .where(Map.campaign_id == campaign.id)
        .order_by(Map.created_at.desc())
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


@router.post("/campaigns/{campaign_id}/maps/create", name="create_campaign_map")
def create_campaign_map(
    request: Request,
    name: str = Form(""),
    description: str = Form(""),
    marker_pattern: str = Form(r"^V\d+$"),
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

    stored_filename, err = save_uploaded_pdf(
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
        marker_pattern=marker_pattern.strip() or r"^V\d+$",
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
    marker_pattern: str = Form(r"^V\d+$"),
    player_name: str = Form(""),
    pdf_file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    clean_name = name.strip()
    if not clean_name:
        flash(request, "Map name is required.", "error")
        return RedirectResponse(url=request.url_for("dashboard"), status_code=status.HTTP_303_SEE_OTHER)

    stored_filename, err = save_uploaded_pdf(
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
        marker_pattern=marker_pattern.strip() or r"^V\d+$",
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
    active_members = get_active_members_for_map(db, map_obj)

    pending_map_invites = []
    if effective_role == ROLE_GAMEMASTER:
        pending_map_invites = db.execute(
            select(MapMembership)
            .where(
                MapMembership.map_id == map_obj.id,
                MapMembership.status == STATUS_INVITED,
            )
            .order_by(MapMembership.created_at.asc())
        ).scalars().all()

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

    return templates.TemplateResponse(
        request,
        "map_viewer.html",
        {
            "current_user": user,
            "map_obj": map_obj,
            "current_role": effective_role,
            "player_name": get_effective_player_name(db, user, map_obj),
            "active_members": active_members,
            "pending_map_invites": pending_map_invites,
            "gm_campaigns": gm_campaigns,
            "locations_count": locations_count,
        },
    )


@router.get("/maps/{map_id}/pdf", name="get_map_pdf")
def get_map_pdf(
    request: Request,
    map_and_role: tuple[Map, str] = Depends(require_map_member),
):
    map_obj, _ = map_and_role
    upload_path = os.path.join(request.app.state.upload_folder, map_obj.pdf_filename)
    docs_path = os.path.join(request.app.state.documents_folder, map_obj.pdf_filename)

    if os.path.exists(upload_path):
        return FileResponse(upload_path, media_type="application/pdf")
    if os.path.exists(docs_path):
        return FileResponse(docs_path, media_type="application/pdf")

    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Map PDF file not found.")


@router.get("/maps/{map_id}/locations/{name}", name="get_location")
def get_location(
    request: Request,
    name: str,
    map_and_role: tuple[Map, str] = Depends(require_map_member),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    map_obj, effective_role = map_and_role
    clean_name = name.strip()
    marker_id = parse_marker_id(clean_name, map_obj.marker_pattern)
    location = find_location_for_map(db, map_obj, clean_name, marker_id)

    return templates.TemplateResponse(
        request,
        "partials/location_card.html",
        {
            "current_user": user,
            "map_obj": map_obj,
            "location": location,
            "label": clean_name,
            "current_role": effective_role,
        },
    )


@router.post("/maps/{map_id}/locations/{name}/save", name="save_location")
def save_location(
    request: Request,
    name: str,
    loc_name: str = Form("", alias="name"),
    description: str = Form(""),
    notes: Optional[str] = Form(None),
    map_and_role: tuple[Map, str] = Depends(require_map_member),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    map_obj, effective_role = map_and_role
    clean_name = name.strip()
    new_name = loc_name.strip() or clean_name
    clean_desc = description.strip()
    marker_id = parse_marker_id(clean_name, map_obj.marker_pattern)

    location = find_location_for_map(db, map_obj, clean_name, marker_id)

    if location:
        location.name = new_name
        location.description = clean_desc
        # Only Gamemasters can update notes. Players preserve existing notes untouched.
        if effective_role == ROLE_GAMEMASTER and notes is not None:
            location.notes = notes.strip()
    else:
        if marker_id is not None:
            assigned_id = marker_id
        else:
            max_id_stmt = select(func.max(Location.location_id)).where(Location.map_id == map_obj.id)
            max_id = db.execute(max_id_stmt).scalar() or 0
            assigned_id = max_id + 1

        saved_notes = notes.strip() if (effective_role == ROLE_GAMEMASTER and notes is not None) else None

        location = Location(
            map_id=map_obj.id,
            location_id=assigned_id,
            name=new_name,
            description=clean_desc,
            notes=saved_notes,
        )
        db.add(location)

    db.commit()
    db.refresh(location)
    return templates.TemplateResponse(
        request,
        "partials/location_card.html",
        {
            "current_user": user,
            "map_obj": map_obj,
            "location": location,
            "label": clean_name,
            "current_role": effective_role,
        },
    )


@router.post("/campaigns/{campaign_id}/invite", name="invite_to_campaign")
def invite_to_campaign(
    request: Request,
    identifier: str = Form(""),
    player_name: str = Form(""),
    role: str = Form(ROLE_PLAYER),
    campaign: Campaign = Depends(require_campaign_gm),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    clean_role = role.strip().lower()
    if clean_role not in VALID_ROLES:
        clean_role = ROLE_PLAYER

    ok, msg = invite_user_to_campaign(
        db,
        campaign,
        identifier.strip(),
        user.id,
        role=clean_role,
        player_name=player_name.strip() or None,
    )
    flash(request, msg, "success" if ok else "error")
    return RedirectResponse(
        url=request.url_for("campaign_detail", campaign_id=campaign.id),
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/maps/{map_id}/invite", name="invite_to_map")
def invite_to_map(
    request: Request,
    identifier: str = Form(""),
    player_name: str = Form(""),
    role: str = Form(ROLE_PLAYER),
    map_obj: Map = Depends(require_map_gm),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    clean_role = role.strip().lower()
    if clean_role not in VALID_ROLES:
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
