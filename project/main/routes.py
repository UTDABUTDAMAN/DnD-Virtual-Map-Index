import os
from flask import (
    Blueprint,
    render_template,
    request,
    redirect,
    url_for,
    send_from_directory,
    current_app,
    flash,
    abort,
)
from sqlalchemy import select, func
from project import db
from project.main.models import (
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
from project.auth.utils import login_required, get_current_user
from project.main.services import (
    get_campaign_membership,
    get_map_membership,
    get_campaign_role,
    get_effective_map_role,
    get_effective_player_name,
    get_active_members_for_map,
    attach_map_to_campaign,
    invite_user_to_campaign,
    invite_user_to_map,
    save_uploaded_pdf,
    parse_marker_id,
    find_location_for_map,
)
from . import main_bp


@main_bp.route('/')
def index():
    if get_current_user() is None:
        return redirect(url_for('auth.login'))
    return redirect(url_for('main.dashboard'))


@main_bp.route('/Wickermoor_Village_Map')
@login_required
def legacy_wickermoor_redirect():
    return redirect(url_for('main.dashboard'))


@main_bp.route('/dashboard')
@login_required
def dashboard():
    user = get_current_user()

    # Active campaign memberships
    campaign_memberships = db.session.execute(
        select(CampaignMembership)
        .where(
            CampaignMembership.user_id == user.id,
            CampaignMembership.status == STATUS_ACTIVE,
        )
        .order_by(CampaignMembership.created_at.desc())
    ).scalars().all()

    # Active standalone map memberships (maps with campaign_id IS NULL)
    standalone_memberships = db.session.execute(
        select(MapMembership)
        .join(Map, MapMembership.map_id == Map.id)
        .where(
            MapMembership.user_id == user.id,
            MapMembership.status == STATUS_ACTIVE,
            Map.campaign_id.is_(None),
        )
        .order_by(Map.created_at.desc())
    ).scalars().all()

    # Pending invitations
    pending_campaign_invites = db.session.execute(
        select(CampaignMembership)
        .where(
            CampaignMembership.user_id == user.id,
            CampaignMembership.status == STATUS_INVITED,
        )
        .order_by(CampaignMembership.created_at.desc())
    ).scalars().all()

    pending_map_invites = db.session.execute(
        select(MapMembership)
        .where(
            MapMembership.user_id == user.id,
            MapMembership.status == STATUS_INVITED,
        )
        .order_by(MapMembership.created_at.desc())
    ).scalars().all()

    gm_campaigns = [cm.campaign for cm in campaign_memberships if cm.role == ROLE_GAMEMASTER]

    return render_template(
        'dashboard.html',
        campaign_memberships=campaign_memberships,
        standalone_memberships=standalone_memberships,
        pending_campaign_invites=pending_campaign_invites,
        pending_map_invites=pending_map_invites,
        gm_campaigns=gm_campaigns,
    )


@main_bp.route('/campaigns/create', methods=['POST'])
@login_required
def create_campaign():
    user = get_current_user()
    name = request.form.get('name', '').strip()
    description = request.form.get('description', '').strip() or None
    player_name = request.form.get('player_name', '').strip() or user.username

    if not name:
        flash('Campaign name is required.', 'error')
        return redirect(url_for('main.dashboard'))

    campaign = Campaign(
        name=name,
        description=description,
        created_by_id=user.id,
    )
    db.session.add(campaign)
    db.session.flush()

    membership = CampaignMembership(
        campaign_id=campaign.id,
        user_id=user.id,
        role=ROLE_GAMEMASTER,
        status=STATUS_ACTIVE,
        player_name=player_name,
        invited_by_id=user.id,
    )
    db.session.add(membership)
    db.session.commit()

    flash(f'Campaign "{campaign.name}" created!', 'success')
    return redirect(url_for('main.campaign_detail', campaign_id=campaign.id))


@main_bp.route('/campaigns/<int:campaign_id>')
@login_required
def campaign_detail(campaign_id):
    user = get_current_user()
    campaign = db.session.get(Campaign, campaign_id)
    if campaign is None:
        abort(404)

    role = get_campaign_role(user.id, campaign_id)
    if role is None:
        abort(403, description='You do not have access to this campaign.')

    my_membership = get_campaign_membership(user.id, campaign_id)

    active_members = db.session.execute(
        select(CampaignMembership)
        .where(
            CampaignMembership.campaign_id == campaign_id,
            CampaignMembership.status == STATUS_ACTIVE,
        )
        .order_by(CampaignMembership.created_at.asc())
    ).scalars().all()

    pending_invites = db.session.execute(
        select(CampaignMembership)
        .where(
            CampaignMembership.campaign_id == campaign_id,
            CampaignMembership.status == STATUS_INVITED,
        )
        .order_by(CampaignMembership.created_at.asc())
    ).scalars().all()

    maps = db.session.execute(
        select(Map)
        .where(Map.campaign_id == campaign_id)
        .order_by(Map.created_at.desc())
    ).scalars().all()

    # Standalone maps where the current user is GM (for attaching to this campaign)
    attachable_maps = []
    if role == ROLE_GAMEMASTER:
        attachable_maps = db.session.execute(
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

    return render_template(
        'campaign_detail.html',
        campaign=campaign,
        current_role=role,
        my_membership=my_membership,
        active_members=active_members,
        pending_invites=pending_invites,
        maps=maps,
        attachable_maps=attachable_maps,
    )


@main_bp.route('/campaigns/<int:campaign_id>/maps/create', methods=['POST'])
@login_required
def create_campaign_map(campaign_id):
    user = get_current_user()
    campaign = db.session.get(Campaign, campaign_id)
    if campaign is None:
        abort(404)

    if get_campaign_role(user.id, campaign_id) != ROLE_GAMEMASTER:
        abort(403, description='Only a Game Master can create maps in this campaign.')

    name = request.form.get('name', '').strip()
    description = request.form.get('description', '').strip() or None
    marker_pattern = request.form.get('marker_pattern', '').strip() or r'^V\d+$'

    if not name:
        flash('Map name is required.', 'error')
        return redirect(url_for('main.campaign_detail', campaign_id=campaign_id))

    pdf_file = request.files.get('pdf_file')
    stored_filename, err = save_uploaded_pdf(pdf_file, current_app.config['UPLOAD_FOLDER'])
    if err:
        flash(err, 'error')
        return redirect(url_for('main.campaign_detail', campaign_id=campaign_id))

    new_map = Map(
        campaign_id=campaign.id,
        name=name,
        description=description,
        pdf_filename=stored_filename,
        marker_pattern=marker_pattern,
        created_by_id=user.id,
    )
    db.session.add(new_map)
    db.session.commit()

    flash(f'Map "{new_map.name}" created in "{campaign.name}" with an empty location list.', 'success')
    return redirect(url_for('main.view_map', map_id=new_map.id))


@main_bp.route('/maps/create', methods=['POST'])
@login_required
def create_standalone_map():
    user = get_current_user()
    name = request.form.get('name', '').strip()
    description = request.form.get('description', '').strip() or None
    marker_pattern = request.form.get('marker_pattern', '').strip() or r'^V\d+$'
    player_name = request.form.get('player_name', '').strip() or user.username

    if not name:
        flash('Map name is required.', 'error')
        return redirect(url_for('main.dashboard'))

    pdf_file = request.files.get('pdf_file')
    stored_filename, err = save_uploaded_pdf(pdf_file, current_app.config['UPLOAD_FOLDER'])
    if err:
        flash(err, 'error')
        return redirect(url_for('main.dashboard'))

    new_map = Map(
        campaign_id=None,
        name=name,
        description=description,
        pdf_filename=stored_filename,
        marker_pattern=marker_pattern,
        created_by_id=user.id,
    )
    db.session.add(new_map)
    db.session.flush()

    db.session.add(
        MapMembership(
            map_id=new_map.id,
            user_id=user.id,
            role=ROLE_GAMEMASTER,
            status=STATUS_ACTIVE,
            player_name=player_name,
            invited_by_id=user.id,
        )
    )
    db.session.commit()

    flash(f'Standalone map "{new_map.name}" created!', 'success')
    return redirect(url_for('main.view_map', map_id=new_map.id))


@main_bp.route('/maps/<int:map_id>/attach', methods=['POST'])
@login_required
def attach_map(map_id):
    user = get_current_user()
    map_obj = db.session.get(Map, map_id)
    if map_obj is None:
        abort(404)

    raw_campaign_id = request.form.get('campaign_id', '').strip()
    if not raw_campaign_id.isdigit():
        flash('Please select a valid target campaign.', 'error')
        return redirect(request.referrer or url_for('main.view_map', map_id=map_id))

    campaign_obj = db.session.get(Campaign, int(raw_campaign_id))
    if campaign_obj is None:
        abort(404)

    ok, msg = attach_map_to_campaign(map_obj, campaign_obj, user.id)
    flash(msg, 'success' if ok else 'error')
    if ok:
        return redirect(url_for('main.campaign_detail', campaign_id=campaign_obj.id))
    return redirect(request.referrer or url_for('main.view_map', map_id=map_id))


@main_bp.route('/maps/<int:map_id>')
@login_required
def view_map(map_id):
    user = get_current_user()
    map_obj = db.session.get(Map, map_id)
    if map_obj is None:
        abort(404)

    effective_role = get_effective_map_role(user.id, map_obj)
    if effective_role is None:
        abort(403, description='You do not have access to this map.')

    active_members = get_active_members_for_map(map_obj)
    pending_map_invites = []
    if effective_role == ROLE_GAMEMASTER:
        pending_map_invites = db.session.execute(
            select(MapMembership)
            .where(
                MapMembership.map_id == map_id,
                MapMembership.status == STATUS_INVITED,
            )
            .order_by(MapMembership.created_at.asc())
        ).scalars().all()

    gm_campaigns = []
    if map_obj.campaign_id is None and effective_role == ROLE_GAMEMASTER:
        gm_campaigns = db.session.execute(
            select(Campaign)
            .join(CampaignMembership, CampaignMembership.campaign_id == Campaign.id)
            .where(
                CampaignMembership.user_id == user.id,
                CampaignMembership.role == ROLE_GAMEMASTER,
                CampaignMembership.status == STATUS_ACTIVE,
            )
            .order_by(Campaign.name.asc())
        ).scalars().all()

    locations_count = db.session.execute(
        select(func.count(Location.id)).where(Location.map_id == map_id)
    ).scalar() or 0

    return render_template(
        'map_viewer.html',
        map_obj=map_obj,
        current_role=effective_role,
        player_name=get_effective_player_name(user, map_obj),
        active_members=active_members,
        pending_map_invites=pending_map_invites,
        gm_campaigns=gm_campaigns,
        locations_count=locations_count,
    )


@main_bp.route('/maps/<int:map_id>/pdf')
@login_required
def get_map_pdf(map_id):
    user = get_current_user()
    map_obj = db.session.get(Map, map_id)
    if map_obj is None:
        abort(404)

    if get_effective_map_role(user.id, map_obj) is None:
        abort(403, description='You do not have permission to view this map PDF.')

    upload_dir = current_app.config['UPLOAD_FOLDER']
    docs_dir = current_app.config['DOCUMENTS_FOLDER']

    if os.path.exists(os.path.join(upload_dir, map_obj.pdf_filename)):
        return send_from_directory(upload_dir, map_obj.pdf_filename)
    if os.path.exists(os.path.join(docs_dir, map_obj.pdf_filename)):
        return send_from_directory(docs_dir, map_obj.pdf_filename)

    abort(404, description='Map PDF file not found.')


@main_bp.route('/maps/<int:map_id>/locations/<name>')
@login_required
def get_location(map_id, name):
    user = get_current_user()
    map_obj = db.session.get(Map, map_id)
    if map_obj is None:
        abort(404)

    effective_role = get_effective_map_role(user.id, map_obj)
    if effective_role is None:
        abort(403, description='You do not have access to this map.')

    clean_name = name.strip()
    marker_id = parse_marker_id(clean_name, map_obj.marker_pattern)
    location = find_location_for_map(map_obj, clean_name, marker_id)

    return render_template(
        'partials/location_card.html',
        map_obj=map_obj,
        location=location,
        label=clean_name,
        current_role=effective_role,
    )


@main_bp.route('/maps/<int:map_id>/locations/<name>/save', methods=['POST'])
@login_required
def save_location(map_id, name):
    user = get_current_user()
    map_obj = db.session.get(Map, map_id)
    if map_obj is None:
        abort(404)

    effective_role = get_effective_map_role(user.id, map_obj)
    if effective_role is None:
        abort(403, description='You do not have access to this map.')

    clean_name = name.strip()
    new_name = request.form.get('name', '').strip() or clean_name
    description = request.form.get('description', '').strip()
    marker_id = parse_marker_id(clean_name, map_obj.marker_pattern)

    location = find_location_for_map(map_obj, clean_name, marker_id)

    if location:
        location.name = new_name
        location.description = description
        # Only Gamemasters can update notes. Players preserve existing notes untouched.
        if effective_role == ROLE_GAMEMASTER and 'notes' in request.form:
            location.notes = request.form.get('notes', '').strip()
    else:
        if marker_id is not None:
            assigned_id = marker_id
        else:
            max_id_stmt = select(func.max(Location.location_id)).where(Location.map_id == map_obj.id)
            max_id = db.session.execute(max_id_stmt).scalar() or 0
            assigned_id = max_id + 1

        notes = request.form.get('notes', '').strip() if effective_role == ROLE_GAMEMASTER else None

        location = Location(
            map_id=map_obj.id,
            location_id=assigned_id,
            name=new_name,
            description=description,
            notes=notes,
        )
        db.session.add(location)

    db.session.commit()
    return render_template(
        'partials/location_card.html',
        map_obj=map_obj,
        location=location,
        label=clean_name,
        current_role=effective_role,
    )


@main_bp.route('/campaigns/<int:campaign_id>/invite', methods=['POST'])
@login_required
def invite_to_campaign(campaign_id):
    user = get_current_user()
    campaign = db.session.get(Campaign, campaign_id)
    if campaign is None:
        abort(404)

    if get_campaign_role(user.id, campaign_id) != ROLE_GAMEMASTER:
        abort(403, description='Only a Game Master can invite players to this campaign.')

    identifier = request.form.get('identifier', '').strip()
    player_name = request.form.get('player_name', '').strip() or None
    role = request.form.get('role', ROLE_PLAYER).strip().lower()
    if role not in VALID_ROLES:
        role = ROLE_PLAYER

    ok, msg = invite_user_to_campaign(campaign, identifier, user.id, role=role, player_name=player_name)
    flash(msg, 'success' if ok else 'error')
    return redirect(url_for('main.campaign_detail', campaign_id=campaign_id))


@main_bp.route('/maps/<int:map_id>/invite', methods=['POST'])
@login_required
def invite_to_map(map_id):
    user = get_current_user()
    map_obj = db.session.get(Map, map_id)
    if map_obj is None:
        abort(404)

    if get_effective_map_role(user.id, map_obj) != ROLE_GAMEMASTER:
        abort(403, description='Only a Game Master can invite players to this map.')

    identifier = request.form.get('identifier', '').strip()
    player_name = request.form.get('player_name', '').strip() or None
    role = request.form.get('role', ROLE_PLAYER).strip().lower()
    if role not in VALID_ROLES:
        role = ROLE_PLAYER

    ok, msg = invite_user_to_map(map_obj, identifier, user.id, role=role, player_name=player_name)
    flash(msg, 'success' if ok else 'error')
    return redirect(url_for('main.view_map', map_id=map_id))


@main_bp.route('/invitations/campaign/<int:membership_id>/respond', methods=['POST'])
@login_required
def respond_campaign_invite(membership_id):
    user = get_current_user()
    membership = db.session.get(CampaignMembership, membership_id)
    if membership is None:
        abort(404)
    if membership.user_id != user.id:
        abort(403)

    action = request.form.get('action', '').strip().lower()
    custom_name = request.form.get('player_name', '').strip()
    if action == 'accept':
        membership.status = STATUS_ACTIVE
        if custom_name:
            membership.player_name = custom_name
        db.session.commit()
        flash(f'You joined "{membership.campaign.name}"!', 'success')
    elif action == 'decline':
        membership.status = STATUS_DECLINED
        db.session.commit()
        flash(f'Declined invitation to "{membership.campaign.name}".', 'info')
    else:
        flash('Invalid invitation action.', 'error')

    return redirect(url_for('main.dashboard'))


@main_bp.route('/invitations/map/<int:membership_id>/respond', methods=['POST'])
@login_required
def respond_map_invite(membership_id):
    user = get_current_user()
    membership = db.session.get(MapMembership, membership_id)
    if membership is None:
        abort(404)
    if membership.user_id != user.id:
        abort(403)

    action = request.form.get('action', '').strip().lower()
    custom_name = request.form.get('player_name', '').strip()
    if action == 'accept':
        membership.status = STATUS_ACTIVE
        if custom_name:
            membership.player_name = custom_name
        db.session.commit()
        flash(f'You joined map "{membership.map.name}"!', 'success')
    elif action == 'decline':
        membership.status = STATUS_DECLINED
        db.session.commit()
        flash(f'Declined invitation to "{membership.map.name}".', 'info')
    else:
        flash('Invalid invitation action.', 'error')

    return redirect(url_for('main.dashboard'))


@main_bp.route('/campaigns/<int:campaign_id>/player-name', methods=['POST'])
@login_required
def update_campaign_player_name(campaign_id):
    user = get_current_user()
    membership = get_campaign_membership(user.id, campaign_id)
    if not membership or membership.status != STATUS_ACTIVE:
        abort(403)

    new_name = request.form.get('player_name', '').strip()
    if not new_name or len(new_name) > 80:
        flash('Player name must be between 1 and 80 characters.', 'error')
    else:
        membership.player_name = new_name
        db.session.commit()
        flash('Campaign player name updated.', 'success')

    return redirect(url_for('main.campaign_detail', campaign_id=campaign_id))


@main_bp.route('/campaigns/<int:campaign_id>/members/<int:membership_id>/remove', methods=['POST'])
@login_required
def remove_campaign_member(campaign_id, membership_id):
    user = get_current_user()
    if get_campaign_role(user.id, campaign_id) != ROLE_GAMEMASTER:
        abort(403)

    target = db.session.get(CampaignMembership, membership_id)
    if target is None or target.campaign_id != campaign_id:
        abort(404)

    if target.role == ROLE_GAMEMASTER and target.status == STATUS_ACTIVE:
        gm_count = db.session.execute(
            select(func.count(CampaignMembership.id)).where(
                CampaignMembership.campaign_id == campaign_id,
                CampaignMembership.role == ROLE_GAMEMASTER,
                CampaignMembership.status == STATUS_ACTIVE,
            )
        ).scalar() or 0
        if gm_count <= 1:
            flash('Cannot remove the last active Game Master from a campaign.', 'error')
            return redirect(url_for('main.campaign_detail', campaign_id=campaign_id))

    db.session.delete(target)
    db.session.commit()
    flash('Member removed from campaign.', 'info')
    return redirect(url_for('main.campaign_detail', campaign_id=campaign_id))


@main_bp.route('/maps/<int:map_id>/members/<int:membership_id>/remove', methods=['POST'])
@login_required
def remove_map_member(map_id, membership_id):
    user = get_current_user()
    map_obj = db.session.get(Map, map_id)
    if map_obj is None:
        abort(404)

    if get_effective_map_role(user.id, map_obj) != ROLE_GAMEMASTER:
        abort(403)

    target = db.session.get(MapMembership, membership_id)
    if target is None or target.map_id != map_id:
        abort(404)

    if map_obj.campaign_id is None and target.role == ROLE_GAMEMASTER and target.status == STATUS_ACTIVE:
        gm_count = db.session.execute(
            select(func.count(MapMembership.id)).where(
                MapMembership.map_id == map_id,
                MapMembership.role == ROLE_GAMEMASTER,
                MapMembership.status == STATUS_ACTIVE,
            )
        ).scalar() or 0
        if gm_count <= 1:
            flash('Cannot remove the last active Game Master from a standalone map.', 'error')
            return redirect(url_for('main.view_map', map_id=map_id))

    db.session.delete(target)
    db.session.commit()
    flash('Member removed from map.', 'info')
    return redirect(url_for('main.view_map', map_id=map_id))
