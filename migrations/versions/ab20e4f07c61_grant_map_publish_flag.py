"""Allow GM-scoped updates to the map publication flag.

Revision ID: ab20e4f07c61
Revises: 5c8e0146ad31
Create Date: 2026-12-03

"""
from alembic import op


revision = 'ab20e4f07c61'
down_revision = '5c8e0146ad31'
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name == 'postgresql':
        op.execute('GRANT UPDATE(markers_configured) ON public.map TO dnd_map_app_runtime')


def downgrade():
    if op.get_bind().dialect.name == 'postgresql':
        op.execute('REVOKE UPDATE(markers_configured) ON public.map FROM dnd_map_app_runtime')