"""Allow players to read and add pins on newly uploaded maps when player pins are enabled.

Revision ID: d9a4b2c5e318
Revises: c8f3a1b4d207
Create Date: 2026-12-16

"""
from alembic import op


revision = 'd9a4b2c5e318'
down_revision = 'c8f3a1b4d207'
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != 'postgresql':
        return

    op.execute("""
        CREATE OR REPLACE FUNCTION public.app_can_read_map_data(target_map_id integer) RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$ SELECT public.app_is_map_gm(target_map_id) OR (
            public.app_has_map_access(target_map_id)
            AND (
                public.app_player_pins_enabled(target_map_id)
                OR EXISTS (
                    SELECT 1 FROM public.map m
                    WHERE m.id = target_map_id
                      AND m.markers_configured IS TRUE
                )
            )
        ) $$;
    """)


def downgrade():
    if op.get_bind().dialect.name != 'postgresql':
        return

    op.execute("""
        CREATE OR REPLACE FUNCTION public.app_can_read_map_data(target_map_id integer) RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$ SELECT public.app_is_map_gm(target_map_id) OR EXISTS (
            SELECT 1 FROM public.map m
            WHERE m.id = target_map_id
              AND m.markers_configured IS TRUE
              AND public.app_has_map_access(target_map_id)
        ) $$;
    """)
