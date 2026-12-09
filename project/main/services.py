import os
import uuid
from typing import Optional
from fastapi import UploadFile
from sqlalchemy import select, func, or_
from sqlalchemy.orm import Session
from werkzeug.utils import secure_filename

from project.config import settings
from project.database import set_rls_auth_mode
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
)

ROLE_RANK = {
    ROLE_PLAYER: 1,
    ROLE_GAMEMASTER: 2,
}


def find_user_by_identifier(db: Session, identifier: str) -> Optional[User]:
    """Look up a User account by exact username or email (case-insensitive)."""
    clean = identifier.strip()
    if not clean:
        return None
    set_rls_auth_mode(db, 'lookup')
    try:
        stmt = select(User).where(
            or_(
                func.lower(User.username) == clean.lower(),
                func.lower(User.email) == clean.lower(),
            )
        )
        return db.execute(stmt).scalar_one_or_none()
    finally:
        set_rls_auth_mode(db, 'off')




def get_campaign_membership(db: Session, user_id: int, campaign_id: int) -> Optional[CampaignMembership]:
    stmt = select(CampaignMembership).where(
        CampaignMembership.campaign_id == campaign_id,
        CampaignMembership.user_id == user_id,
    )
    return db.execute(stmt).scalar_one_or_none()


def get_map_membership(db: Session, user_id: int, map_id: int) -> Optional[MapMembership]:
    stmt = select(MapMembership).where(
        MapMembership.map_id == map_id,
        MapMembership.user_id == user_id,
    )
    return db.execute(stmt).scalar_one_or_none()


def delete_uploaded_pdf(pdf_filename: str, upload_folder: str) -> None:
    """Remove an uploaded PDF from upload_folder if it exists."""
    if not pdf_filename:
        return
    path = os.path.join(upload_folder, pdf_filename)
    if os.path.isfile(path):
        os.remove(path)


def delete_map_and_assets(db: Session, map_obj: Map, upload_folder: str) -> None:
    """Delete a Map, its cascaded locations/memberships, and its uploaded PDF."""
    pdf_filename = map_obj.pdf_filename
    db.delete(map_obj)
    db.commit()
    delete_uploaded_pdf(pdf_filename, upload_folder)


def delete_campaign_and_assets(db: Session, campaign_obj: Campaign, upload_folder: str) -> None:
    """Delete a Campaign, all its Maps/locations/memberships, and their uploaded PDFs."""
    pdf_filenames = [m.pdf_filename for m in campaign_obj.maps]
    for m in list(campaign_obj.maps):
        db.delete(m)
    db.delete(campaign_obj)
    db.commit()
    for fname in pdf_filenames:
        delete_uploaded_pdf(fname, upload_folder)


def reindex_locations_after_delete(db: Session, map_id: int) -> None:
    """Compact the remaining marker IDs on a map while preserving their order."""
    locations = db.execute(
        select(Location)
        .where(Location.map_id == map_id)
        .order_by(Location.location_id.asc(), Location.id.asc())
    ).scalars().all()

    for location in locations:
        location.location_id = -location.location_id
    db.flush()

    for marker_id, location in enumerate(locations, start=1):
        location.location_id = marker_id
    db.flush()


def get_campaign_role(db: Session, user_id: int, campaign_id: int) -> Optional[str]:
    """Return active role ('gamemaster' or 'player') for user in campaign, or None."""
    mem = get_campaign_membership(db, user_id, campaign_id)
    if mem and mem.status == STATUS_ACTIVE:
        return mem.role
    return None


def get_effective_map_role(db: Session, user_id: int, map_obj: Map) -> Optional[str]:
    """
    Resolve a user's effective active role on a map.
    Active campaign members automatically inherit access to all maps in the campaign.
    If both map and campaign memberships are active, highest privilege wins.
    """
    roles = []
    map_mem = get_map_membership(db, user_id, map_obj.id)
    if map_mem and map_mem.status == STATUS_ACTIVE:
        roles.append(map_mem.role)

    if map_obj.campaign_id is not None:
        camp_role = get_campaign_role(db, user_id, map_obj.campaign_id)
        if camp_role:
            roles.append(camp_role)

    if not roles:
        return None
    return max(roles, key=lambda r: ROLE_RANK.get(r, 0))


def player_pins_enabled(db: Session, map_obj: Map) -> bool:
    """Return whether players may modify pins under both campaign and map settings."""
    if db.get_bind().dialect.name == 'postgresql':
        return bool(db.execute(select(func.app_player_pins_enabled(map_obj.id))).scalar_one())

    if not map_obj.allow_player_pins:
        return False
    if map_obj.campaign_id is None:
        return True
    campaign = db.get(Campaign, map_obj.campaign_id)
    return bool(campaign and campaign.allow_player_pins)


def get_effective_player_name(db: Session, user: User, map_obj: Map) -> str:
    """Return the user's non-unique display/player name for this map context."""
    map_mem = get_map_membership(db, user.id, map_obj.id)
    if map_mem and map_mem.status == STATUS_ACTIVE and map_mem.player_name:
        return map_mem.player_name

    if map_obj.campaign_id is not None:
        camp_mem = get_campaign_membership(db, user.id, map_obj.campaign_id)
        if camp_mem and camp_mem.status == STATUS_ACTIVE and camp_mem.player_name:
            return camp_mem.player_name

    return user.username


def get_public_username(
    db: Session,
    user_id: int,
    campaign_id: Optional[int] = None,
    map_id: Optional[int] = None,
) -> str:
    if db.get_bind().dialect.name == 'postgresql':
        return db.execute(
            select(func.app_public_username(user_id, campaign_id, map_id))
        ).scalar_one_or_none() or ''

    user = db.get(User, user_id)
    return user.username if user is not None else ''


def get_active_members_for_map(db: Session, map_obj: Map) -> list[dict]:
    """
    Return deduplicated active members for a map (by user_id), combining direct
    MapMembership entries with inherited CampaignMembership entries if linked to a campaign.
    """
    merged: dict[int, dict] = {}

    if map_obj.campaign_id is not None:
        camp_members = db.execute(
            select(CampaignMembership)
            .where(
                CampaignMembership.campaign_id == map_obj.campaign_id,
                CampaignMembership.status == STATUS_ACTIVE,
            )
            .order_by(CampaignMembership.created_at.asc())
        ).scalars().all()

        for cm in camp_members:
            merged[cm.user_id] = {
                'user_id': cm.user_id,
                'username': get_public_username(db, cm.user_id, map_id=map_obj.id),
                'role': cm.role,
                'player_name': cm.player_name,
                'source': 'campaign',
            }

    map_members = db.execute(
        select(MapMembership)
        .where(
            MapMembership.map_id == map_obj.id,
            MapMembership.status == STATUS_ACTIVE,
        )
        .order_by(MapMembership.created_at.asc())
    ).scalars().all()

    for mm in map_members:
        existing = merged.get(mm.user_id)
        if existing is None:
            merged[mm.user_id] = {
                'user_id': mm.user_id,
                'username': get_public_username(db, mm.user_id, map_id=map_obj.id),
                'role': mm.role,
                'player_name': mm.player_name,
                'source': 'map',
            }
        else:
            if ROLE_RANK.get(mm.role, 0) > ROLE_RANK.get(existing['role'], 0):
                existing['role'] = mm.role
            if mm.player_name:
                existing['player_name'] = mm.player_name
            existing['source'] = 'both'

    return sorted(
        merged.values(),
        key=lambda item: (-ROLE_RANK.get(item['role'], 0), item['player_name'].lower()),
    )


def get_active_players_for_map(db: Session, map_obj: Map) -> list[dict]:
    """Return deduplicated active players (role == 'player') for a map."""
    return [m for m in get_active_members_for_map(db, map_obj) if m['role'] == ROLE_PLAYER]


def attach_map_to_campaign(
    db: Session,
    map_obj: Map,
    campaign_obj: Campaign,
    actor_user_id: int,
) -> tuple[bool, str]:
    """
    Attach a standalone map to an existing campaign and merge the map's members
    into the campaign membership list without creating duplicate users.
    """
    if map_obj.campaign_id is not None:
        return False, 'This map already belongs to a campaign.'

    if get_effective_map_role(db, actor_user_id, map_obj) != ROLE_GAMEMASTER:
        return False, 'You must be a Game Master of the standalone map.'

    if get_campaign_role(db, actor_user_id, campaign_obj.id) != ROLE_GAMEMASTER:
        return False, 'You must be a Game Master of the target campaign.'

    map_obj.campaign_id = campaign_obj.id

    map_members = db.execute(
        select(MapMembership).where(
            MapMembership.map_id == map_obj.id,
            MapMembership.status.in_([STATUS_ACTIVE, STATUS_INVITED]),
        )
    ).scalars().all()

    for mm in map_members:
        existing = get_campaign_membership(db, mm.user_id, campaign_obj.id)
        if existing is None:
            db.add(
                CampaignMembership(
                    campaign_id=campaign_obj.id,
                    user_id=mm.user_id,
                    role=ROLE_PLAYER,
                    status=mm.status,
                    player_name=mm.player_name,
                    invited_by_id=mm.invited_by_id or actor_user_id,
                )
            )
        else:
            if mm.status == STATUS_ACTIVE and existing.status != STATUS_ACTIVE:
                existing.status = STATUS_ACTIVE
            if not existing.player_name and mm.player_name:
                existing.player_name = mm.player_name

    db.commit()
    return True, f'Map "{map_obj.name}" added to "{campaign_obj.name}" and players merged.'


def invite_user_to_campaign(
    db: Session,
    campaign_obj: Campaign,
    identifier: str,
    inviter_id: int,
    player_name: Optional[str] = None,
) -> tuple[bool, str]:
    target_user = find_user_by_identifier(db, identifier)
    if target_user is None:
        return False, f'No user found with username or email "{identifier}".'

    target_username = target_user.username
    display_name = (player_name or '').strip() or target_username
    existing = get_campaign_membership(db, target_user.id, campaign_obj.id)

    if existing:
        if existing.status == STATUS_ACTIVE:
            return False, f'{target_username} is already an active member of this campaign.'
        if existing.status == STATUS_INVITED:
            return False, f'{target_username} already has a pending invitation.'
        db.delete(existing)
        db.flush()

    db.add(
        CampaignMembership(
            campaign_id=campaign_obj.id,
            user_id=target_user.id,
            role=ROLE_PLAYER,
            status=STATUS_INVITED,
            player_name=display_name,
            invited_by_id=inviter_id,
        )
    )

    db.commit()
    return True, f'Invited {target_username} (as "{display_name}") to {campaign_obj.name}.'


def invite_user_to_map(
    db: Session,
    map_obj: Map,
    identifier: str,
    inviter_id: int,
    role: str = ROLE_PLAYER,
    player_name: Optional[str] = None,
) -> tuple[bool, str]:
    if role not in VALID_ROLES:
        return False, 'Invalid role specified.'

    target_user = find_user_by_identifier(db, identifier)
    if target_user is None:
        return False, f'No user found with username or email "{identifier}".'
    target_username = target_user.username

    if map_obj.campaign_id is not None:
        camp_mem = get_campaign_membership(db, target_user.id, map_obj.campaign_id)
        if camp_mem and camp_mem.status == STATUS_ACTIVE:
            return False, f'{target_username} already has access via the campaign.'

    display_name = (player_name or '').strip() or target_username
    existing = get_map_membership(db, target_user.id, map_obj.id)

    if existing:
        if existing.status == STATUS_ACTIVE:
            return False, f'{target_username} is already an active member of this map.'
        if existing.status == STATUS_INVITED:
            return False, f'{target_username} already has a pending invitation.'
        db.delete(existing)
        db.flush()

    db.add(
        MapMembership(
            map_id=map_obj.id,
            user_id=target_user.id,
            role=role,
            status=STATUS_INVITED,
            player_name=display_name,
            invited_by_id=inviter_id,
        )
    )

    db.commit()
    return True, f'Invited {target_username} (as "{display_name}") to {map_obj.name}.'


def save_uploaded_pdf(
    upload_file: Optional[UploadFile],
    upload_folder: str,
    max_bytes: int = settings.MAX_UPLOAD_BYTES,
) -> tuple[Optional[str], Optional[str]]:
    """Validate and save an uploaded PDF file. Returns (stored_filename, error_message)."""
    if not upload_file or not upload_file.filename:
        return None, 'Please select a PDF map file to upload.'

    original = secure_filename(upload_file.filename)
    if not original.lower().endswith('.pdf'):
        return None, 'Uploaded map must be a .pdf file.'

    upload_file.file.seek(0)
    content = upload_file.file.read(max_bytes + 1)
    if len(content) > max_bytes:
        return None, 'Uploaded PDF exceeds the maximum allowed size (32 MB).'
    if not content.startswith(b'%PDF-'):
        return None, 'Uploaded file does not appear to be a valid PDF.'

    os.makedirs(upload_folder, exist_ok=True)
    stored_name = f'{uuid.uuid4().hex}_{original}'
    dest_path = os.path.join(upload_folder, stored_name)
    with open(dest_path, 'wb') as f:
        f.write(content)

    return stored_name, None


