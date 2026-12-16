"""Allow players to insert and update location rows when player pins are enabled.

Revision ID: ae6c1d4b2f05
Revises: 9d5f2c3a1b04
Create Date: 2026-12-16

"""
from alembic import op


revision = 'ae6c1d4b2f05'
down_revision = '9d5f2c3a1b04'
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != 'postgresql':
        return

    op.execute('GRANT UPDATE(x_pct, y_pct) ON public.location TO dnd_map_app_runtime')

    op.execute('DROP POLICY IF EXISTS location_insert_scoped ON public.location')
    op.execute("""
        CREATE POLICY location_insert_scoped ON public.location FOR INSERT
        WITH CHECK (
            public.app_is_map_gm(map_id)
            OR (public.app_can_read_map_data(map_id) AND public.app_player_pins_enabled(map_id))
        )
    """)

    op.execute('DROP POLICY IF EXISTS location_update_scoped ON public.location')
    op.execute("""
        CREATE POLICY location_update_scoped ON public.location FOR UPDATE
        USING (
            public.app_is_map_gm(map_id)
            OR (public.app_can_read_map_data(map_id) AND public.app_player_pins_enabled(map_id))
        )
        WITH CHECK (
            public.app_is_map_gm(map_id)
            OR (public.app_can_read_map_data(map_id) AND public.app_player_pins_enabled(map_id))
        )
    """)


def downgrade():
    if op.get_bind().dialect.name != 'postgresql':
        return

    op.execute('DROP POLICY IF EXISTS location_update_scoped ON public.location')
    op.execute("""
        CREATE POLICY location_update_scoped ON public.location FOR UPDATE
        USING (public.app_can_read_map_data(map_id))
        WITH CHECK (public.app_can_read_map_data(map_id))
    """)

    op.execute('DROP POLICY IF EXISTS location_insert_scoped ON public.location')
    op.execute("""
        CREATE POLICY location_insert_scoped ON public.location FOR INSERT
        WITH CHECK (public.app_is_map_gm(map_id))
    """)

    op.execute('REVOKE UPDATE(x_pct, y_pct) ON public.location FROM dnd_map_app_runtime')
