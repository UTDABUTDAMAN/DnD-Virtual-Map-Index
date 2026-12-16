import os
import re
import uuid
import xml.etree.ElementTree as ET
from html import escape
from html.parser import HTMLParser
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


def delete_uploaded_map_asset(filename: str, upload_folder: str) -> None:
    """Remove an uploaded map asset from upload_folder if it exists."""
    if not filename:
        return
    path = os.path.join(upload_folder, filename)
    if os.path.isfile(path):
        os.remove(path)


def delete_map_and_assets(db: Session, map_obj: Map, upload_folder: str) -> None:
    """Delete a Map, its cascaded locations/memberships, and its uploaded asset."""
    filename = map_obj.pdf_filename
    if db.get_bind().dialect.name == "postgresql":
        db.execute(select(func.app_delete_map(map_obj.id)))
    else:
        db.delete(map_obj)
    db.commit()
    delete_uploaded_map_asset(filename, upload_folder)


def delete_campaign_and_assets(db: Session, campaign_obj: Campaign, upload_folder: str) -> None:
    """Delete a Campaign, all its Maps/locations/memberships, and uploaded assets."""
    map_ids = [m.id for m in campaign_obj.maps]
    pdf_filenames = [m.pdf_filename for m in campaign_obj.maps]

    if db.get_bind().dialect.name == "postgresql":
        db.execute(select(func.app_delete_campaign(campaign_obj.id)))
        db.commit()
    else:
        if map_ids:
            for mm in db.execute(select(MapMembership).where(MapMembership.map_id.in_(map_ids))).scalars().all():
                db.delete(mm)
        for cm in db.execute(
            select(CampaignMembership).where(CampaignMembership.campaign_id == campaign_obj.id)
        ).scalars().all():
            db.delete(cm)
        db.flush()

        for m in list(campaign_obj.maps):
            db.delete(m)
        db.delete(campaign_obj)
        db.commit()

    for fname in pdf_filenames:
        delete_uploaded_map_asset(fname, upload_folder)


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
        old_id = -location.location_id
        if location.name in (f"Location {old_id}", f"Marker {old_id}", ""):
            location.name = f"Location {marker_id}"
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


_RICH_TEXT_TAGS = {'p', 'strong', 'b', 'em', 'i', 'u', 'ul', 'li', 'label', 'input', 'br'}
_VOID_RICH_TEXT_TAGS = {'input', 'br'}


class _RichTextSanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.open_tags: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        if tag not in _RICH_TEXT_TAGS:
            return
        if tag == 'input':
            attributes = dict(attrs)
            if (attributes.get('type') or '').lower() != 'checkbox':
                return
            checked = ' checked' if 'checked' in attributes else ''
            self.parts.append(f'<input type="checkbox"{checked}>')
            return
        self.parts.append(f'<{tag}>')
        if tag not in _VOID_RICH_TEXT_TAGS:
            self.open_tags.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag not in self.open_tags:
            return
        index = len(self.open_tags) - 1 - self.open_tags[::-1].index(tag)
        for open_tag in reversed(self.open_tags[index:]):
            self.parts.append(f'</{open_tag}>')
        del self.open_tags[index:]

    def handle_data(self, data: str) -> None:
        self.parts.append(escape(data))

    def get_html(self) -> str:
        for tag in reversed(self.open_tags):
            self.parts.append(f'</{tag}>')
        self.open_tags.clear()
        return ''.join(self.parts)


def sanitize_rich_text(value: str | None) -> str:
    if not value:
        return ''
    sanitizer = _RichTextSanitizer()
    sanitizer.feed(value)
    sanitizer.close()
    return sanitizer.get_html()


_SVG_ELEMENTS = {
    'svg', 'g', 'path', 'rect', 'circle', 'ellipse', 'line', 'polyline',
    'polygon', 'text', 'tspan', 'defs', 'linearGradient', 'radialGradient',
    'stop', 'clipPath', 'mask', 'title', 'desc',
}
_SVG_ATTRIBUTES = {
    'viewBox', 'width', 'height', 'x', 'y', 'x1', 'x2', 'y1', 'y2',
    'cx', 'cy', 'r', 'rx', 'ry', 'd', 'points', 'fill', 'fill-rule',
    'fill-opacity', 'stroke', 'stroke-width', 'stroke-linecap',
    'stroke-linejoin', 'stroke-dasharray', 'stroke-dashoffset',
    'stroke-opacity', 'opacity', 'transform', 'font-size', 'font-family',
    'font-weight', 'text-anchor', 'dominant-baseline', 'offset', 'stop-color',
    'stop-opacity', 'clip-path', 'mask', 'id', 'preserveAspectRatio',
}


def _svg_local_name(name: str) -> str:
    return name.rsplit('}', 1)[-1]


def _sanitize_svg(content: bytes) -> bytes | None:
    lowered_content = content.lower()
    if b'<!doctype' in lowered_content or b'<!entity' in lowered_content:
        return None
    try:
        root = ET.fromstring(content)
    except ET.ParseError:
        return None

    if root.tag not in {'svg', '{http://www.w3.org/2000/svg}svg'}:
        return None

    def clean_element(element: ET.Element) -> None:
        for key, value in list(element.attrib.items()):
            name = _svg_local_name(key)
            if name == 'href':
                if not value.startswith('#'):
                    del element.attrib[key]
            elif name not in _SVG_ATTRIBUTES or name.lower().startswith('on'):
                del element.attrib[key]
            elif 'url(' in value.lower() and not re.fullmatch(
                r'\s*url\(\s*[\'"]?#[\w.-]+[\'"]?\s*\)\s*', value, re.IGNORECASE
            ):
                del element.attrib[key]

        for child in list(element):
            namespace = child.tag.rsplit('}', 1)[0].lstrip('{') if '}' in child.tag else ''
            if (
                namespace not in {'', 'http://www.w3.org/2000/svg'}
                or _svg_local_name(child.tag) not in _SVG_ELEMENTS
            ):
                element.remove(child)
            else:
                clean_element(child)

    clean_element(root)
    return ET.tostring(root, encoding='utf-8')


def save_uploaded_map_asset(
    upload_file: Optional[UploadFile],
    upload_folder: str,
    max_bytes: int = settings.MAX_UPLOAD_BYTES,
) -> tuple[Optional[str], Optional[str]]:
    """Validate and save a map PDF or image. Returns (stored_filename, error_message)."""
    if not upload_file or not upload_file.filename:
        return None, 'Please select a map file to upload.'

    original = secure_filename(upload_file.filename)
    extension = os.path.splitext(original)[1].lower()
    allowed_extensions = {'.pdf', '.jpg', '.jpeg', '.png', '.webp', '.svg'}
    if extension not in allowed_extensions:
        return None, 'Map must be a PDF, JPG, PNG, WebP, or SVG file.'

    upload_file.file.seek(0)
    content = upload_file.file.read(max_bytes + 1)
    if len(content) > max_bytes:
        return None, 'Uploaded map exceeds the maximum allowed size (32 MB).'

    valid_content = {
        '.pdf': content.startswith(b'%PDF-'),
        '.jpg': content.startswith(b'\xff\xd8\xff'),
        '.jpeg': content.startswith(b'\xff\xd8\xff'),
        '.png': content.startswith(b'\x89PNG\r\n\x1a\n'),
        '.webp': len(content) >= 12 and content.startswith(b'RIFF') and content[8:12] == b'WEBP',
    }
    if extension == '.svg':
        sanitized_svg = _sanitize_svg(content)
        if sanitized_svg is None:
            return None, 'Uploaded file does not appear to be a valid SVG.'
        content = sanitized_svg
    elif not valid_content[extension]:
        if extension == '.pdf':
            return None, 'Uploaded file does not appear to be a valid PDF.'
        return None, 'Uploaded file content does not match its file type.'

    os.makedirs(upload_folder, exist_ok=True)
    stored_name = f'{uuid.uuid4().hex}_{original}'
    dest_path = os.path.join(upload_folder, stored_name)
    with open(dest_path, 'wb') as f:
        f.write(content)

    return stored_name, None


