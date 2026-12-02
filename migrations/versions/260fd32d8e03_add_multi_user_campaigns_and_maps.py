"""Add multi-user campaigns and maps

Revision ID: 260fd32d8e03
Revises: ab42a0110f31
Create Date: 2026-12-02 15:50:08.116377

"""
from datetime import datetime, timezone
import os
from alembic import op
import sqlalchemy as sa
from werkzeug.security import generate_password_hash


# revision identifiers, used by Alembic.
revision = '260fd32d8e03'
down_revision = 'ab42a0110f31'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'user',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('username', sa.String(length=80), nullable=False),
        sa.Column('email', sa.String(length=255), nullable=False),
        sa.Column('password_hash', sa.String(length=255), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('user', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_user_email'), ['email'], unique=True)
        batch_op.create_index(batch_op.f('ix_user_username'), ['username'], unique=True)

    op.create_table(
        'campaign',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('created_by_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['created_by_id'], ['user.id'], name='fk_campaign_created_by_id'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_table(
        'campaign_membership',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('campaign_id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('role', sa.String(length=20), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('player_name', sa.String(length=80), nullable=False),
        sa.Column('invited_by_id', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['campaign_id'], ['campaign.id'], name='fk_campaign_membership_campaign_id'),
        sa.ForeignKeyConstraint(['invited_by_id'], ['user.id'], name='fk_campaign_membership_invited_by_id'),
        sa.ForeignKeyConstraint(['user_id'], ['user.id'], name='fk_campaign_membership_user_id'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('campaign_id', 'user_id', name='uq_campaign_user'),
    )
    with op.batch_alter_table('campaign_membership', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_campaign_membership_campaign_id'), ['campaign_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_campaign_membership_user_id'), ['user_id'], unique=False)

    op.create_table(
        'map',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('campaign_id', sa.Integer(), nullable=True),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('pdf_filename', sa.String(length=255), nullable=False),
        sa.Column('marker_pattern', sa.String(length=100), nullable=False),
        sa.Column('created_by_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['campaign_id'], ['campaign.id'], name='fk_map_campaign_id'),
        sa.ForeignKeyConstraint(['created_by_id'], ['user.id'], name='fk_map_created_by_id'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('map', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_map_campaign_id'), ['campaign_id'], unique=False)

    op.create_table(
        'map_membership',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('map_id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('role', sa.String(length=20), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('player_name', sa.String(length=80), nullable=False),
        sa.Column('invited_by_id', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['invited_by_id'], ['user.id'], name='fk_map_membership_invited_by_id'),
        sa.ForeignKeyConstraint(['map_id'], ['map.id'], name='fk_map_membership_map_id'),
        sa.ForeignKeyConstraint(['user_id'], ['user.id'], name='fk_map_membership_user_id'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('map_id', 'user_id', name='uq_map_user'),
    )
    with op.batch_alter_table('map_membership', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_map_membership_map_id'), ['map_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_map_membership_user_id'), ['user_id'], unique=False)

    # Seed existing Wickermoor data if legacy location rows exist
    bind = op.get_bind()
    existing_count = bind.execute(sa.text('SELECT COUNT(*) FROM location')).scalar() or 0
    seeded_map_id = None
    if existing_count > 0:
        now = datetime.now(timezone.utc)
        gm_hash = os.environ.get('GM_PASSWORD_HASH') or generate_password_hash('gamemaster')

        bind.execute(
            sa.text(
                'INSERT INTO user (username, email, password_hash, created_at) '
                'VALUES (:username, :email, :password_hash, :created_at)'
            ),
            {
                'username': 'gamemaster',
                'email': 'gamemaster@wickermoor.local',
                'password_hash': gm_hash,
                'created_at': now,
            },
        )
        gm_user_id = bind.execute(
            sa.text("SELECT id FROM user WHERE username = 'gamemaster'")
        ).scalar_one()

        bind.execute(
            sa.text(
                'INSERT INTO campaign (name, description, created_by_id, created_at) '
                'VALUES (:name, :description, :created_by_id, :created_at)'
            ),
            {
                'name': 'Wickermoor Village Campaign',
                'description': 'Default campaign migrated from the original Wickermoor Village setup.',
                'created_by_id': gm_user_id,
                'created_at': now,
            },
        )
        campaign_id = bind.execute(
            sa.text("SELECT id FROM campaign WHERE name = 'Wickermoor Village Campaign'")
        ).scalar_one()

        bind.execute(
            sa.text(
                'INSERT INTO campaign_membership '
                '(campaign_id, user_id, role, status, player_name, invited_by_id, created_at) '
                'VALUES (:campaign_id, :user_id, :role, :status, :player_name, :invited_by_id, :created_at)'
            ),
            {
                'campaign_id': campaign_id,
                'user_id': gm_user_id,
                'role': 'gamemaster',
                'status': 'active',
                'player_name': 'gamemaster',
                'invited_by_id': gm_user_id,
                'created_at': now,
            },
        )

        bind.execute(
            sa.text(
                'INSERT INTO map '
                '(campaign_id, name, description, pdf_filename, marker_pattern, created_by_id, created_at) '
                'VALUES (:campaign_id, :name, :description, :pdf_filename, :marker_pattern, :created_by_id, :created_at)'
            ),
            {
                'campaign_id': campaign_id,
                'name': 'Wickermoor Village Map',
                'description': 'Original Wickermoor Village PDF map.',
                'pdf_filename': 'Wickermoor_Village_Map.pdf',
                'marker_pattern': r'^V\d+$',
                'created_by_id': gm_user_id,
                'created_at': now,
            },
        )
        seeded_map_id = bind.execute(
            sa.text("SELECT id FROM map WHERE name = 'Wickermoor Village Map'")
        ).scalar_one()

    # Rebuild location table with map_id FK and per-map uniqueness (dropping global UNIQUE(location_id))
    op.create_table(
        'location_new',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('map_id', sa.Integer(), nullable=False),
        sa.Column('location_id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.Column('description', sa.String(length=1000), nullable=True),
        sa.Column('notes', sa.String(length=1000), nullable=True),
        sa.ForeignKeyConstraint(['map_id'], ['map.id'], name='fk_location_map_id'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('map_id', 'location_id', name='uq_location_map_marker'),
    )
    if seeded_map_id is not None:
        bind.execute(
            sa.text(
                'INSERT INTO location_new (id, map_id, location_id, name, description, notes) '
                'SELECT id, :map_id, location_id, name, description, notes FROM location'
            ),
            {'map_id': seeded_map_id},
        )

    op.drop_table('location')
    op.rename_table('location_new', 'location')
    with op.batch_alter_table('location', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_location_map_id'), ['map_id'], unique=False)


def downgrade():
    op.create_table(
        'location_old',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('location_id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.Column('description', sa.String(length=1000), nullable=True),
        sa.Column('notes', sa.String(length=1000), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('location_id'),
    )
    op.drop_table('location')
    op.rename_table('location_old', 'location')

    with op.batch_alter_table('map_membership', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_map_membership_user_id'))
        batch_op.drop_index(batch_op.f('ix_map_membership_map_id'))
    op.drop_table('map_membership')

    with op.batch_alter_table('map', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_map_campaign_id'))
    op.drop_table('map')

    with op.batch_alter_table('campaign_membership', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_campaign_membership_user_id'))
        batch_op.drop_index(batch_op.f('ix_campaign_membership_campaign_id'))
    op.drop_table('campaign_membership')

    op.drop_table('campaign')

    with op.batch_alter_table('user', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_user_username'))
        batch_op.drop_index(batch_op.f('ix_user_email'))
    op.drop_table('user')
