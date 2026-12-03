"""Allow creators to read newly inserted campaign and map rows.

Revision ID: 4ca1e77d9a06
Revises: eb47c5d1a063
Create Date: 2026-12-03

"""
from alembic import op


revision = '4ca1e77d9a06'
down_revision = 'eb47c5d1a063'
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != 'postgresql':
        return
    op.execute('DROP POLICY campaign_select_scoped ON public.campaign')
    op.execute(
        'CREATE POLICY campaign_select_scoped ON public.campaign FOR SELECT '
        'USING (public.app_can_view_campaign(id) OR created_by_id = public.app_current_user_id())'
    )
    op.execute('DROP POLICY map_select_scoped ON public.map')
    op.execute(
        'CREATE POLICY map_select_scoped ON public.map FOR SELECT '
        'USING (public.app_can_view_map(id) OR created_by_id = public.app_current_user_id())'
    )


def downgrade():
    if op.get_bind().dialect.name != 'postgresql':
        return
    op.execute('DROP POLICY campaign_select_scoped ON public.campaign')
    op.execute(
        'CREATE POLICY campaign_select_scoped ON public.campaign FOR SELECT '
        'USING (public.app_can_view_campaign(id))'
    )
    op.execute('DROP POLICY map_select_scoped ON public.map')
    op.execute(
        'CREATE POLICY map_select_scoped ON public.map FOR SELECT '
        'USING (public.app_can_view_map(id))'
    )