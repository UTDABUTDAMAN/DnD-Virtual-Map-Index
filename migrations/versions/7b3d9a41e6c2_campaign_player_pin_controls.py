"""Add campaign-level player pin controls.

Revision ID: 7b3d9a41e6c2
Revises: 4f21b9d8c6a3
Create Date: 2026-12-08

"""
from alembic import op
import sqlalchemy as sa


revision = '7b3d9a41e6c2'
down_revision = '4f21b9d8c6a3'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'campaign',
        sa.Column('allow_player_pins', sa.Boolean(), server_default='1', nullable=False),
    )

    if op.get_bind().dialect.name != 'postgresql':
        return

    op.execute('GRANT UPDATE(allow_player_pins) ON public.map TO dnd_map_app_runtime')
    op.execute('GRANT UPDATE(allow_player_pins) ON public.campaign TO dnd_map_app_runtime')
    op.execute("""
        CREATE FUNCTION public.app_player_pins_enabled(target_map_id integer) RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
            SELECT EXISTS (
                SELECT 1
                FROM public.map m
                LEFT JOIN public.campaign c ON c.id = m.campaign_id
                WHERE m.id = target_map_id
                  AND m.allow_player_pins IS TRUE
                  AND COALESCE(c.allow_player_pins, TRUE) IS TRUE
            )
        $$;
    """)
    op.execute("""
        CREATE OR REPLACE FUNCTION public.app_delete_location_and_reindex(
            p_map_id integer,
            p_location_id integer
        ) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
            target_location_id integer;
        BEGIN
            IF NOT public.app_can_read_map_data(p_map_id) THEN
                RAISE EXCEPTION 'User cannot delete markers on this map' USING ERRCODE = '42501';
            END IF;

            IF NOT public.app_is_map_gm(p_map_id)
               AND NOT public.app_player_pins_enabled(p_map_id) THEN
                RAISE EXCEPTION 'User cannot delete markers on this map' USING ERRCODE = '42501';
            END IF;

            PERFORM 1 FROM public.map WHERE id = p_map_id FOR UPDATE;
            IF NOT FOUND THEN
                RETURN FALSE;
            END IF;

            SELECT id INTO target_location_id
            FROM public.location
            WHERE map_id = p_map_id AND location_id = p_location_id
            FOR UPDATE;
            IF NOT FOUND THEN
                RETURN FALSE;
            END IF;

            DELETE FROM public.location_secret WHERE location_id = target_location_id;
            DELETE FROM public.location WHERE id = target_location_id;

            UPDATE public.location
            SET location_id = -location_id
            WHERE map_id = p_map_id;

            WITH numbered AS (
                SELECT id,
                       row_number() OVER (ORDER BY -location_id, id)::integer AS new_location_id
                FROM public.location
                WHERE map_id = p_map_id
            )
            UPDATE public.location AS location
            SET location_id = numbered.new_location_id
            FROM numbered
            WHERE location.id = numbered.id;

            RETURN TRUE;
        END;
        $$;
    """)
    op.execute('REVOKE ALL ON FUNCTION public.app_player_pins_enabled(integer) FROM PUBLIC')
    op.execute('GRANT EXECUTE ON FUNCTION public.app_player_pins_enabled(integer) TO dnd_map_app_runtime')
    op.execute(
        'REVOKE ALL ON FUNCTION public.app_delete_location_and_reindex(integer, integer) FROM PUBLIC'
    )
    op.execute(
        'GRANT EXECUTE ON FUNCTION public.app_delete_location_and_reindex(integer, integer) TO dnd_map_app_runtime'
    )


def downgrade():
    if op.get_bind().dialect.name == 'postgresql':
        op.execute("""
            CREATE OR REPLACE FUNCTION public.app_delete_location_and_reindex(
                p_map_id integer,
                p_location_id integer
            ) RETURNS boolean
            LANGUAGE plpgsql SECURITY DEFINER
            SET search_path = pg_catalog, public
            AS $$
            DECLARE
                target_location_id integer;
            BEGIN
                IF NOT public.app_can_read_map_data(p_map_id) THEN
                    RAISE EXCEPTION 'User cannot delete markers on this map' USING ERRCODE = '42501';
                END IF;

                IF NOT public.app_is_map_gm(p_map_id) AND NOT EXISTS (
                    SELECT 1 FROM public.map m
                    WHERE m.id = p_map_id
                      AND m.allow_player_pins IS TRUE
                      AND public.app_has_map_access(p_map_id)
                ) THEN
                    RAISE EXCEPTION 'User cannot delete markers on this map' USING ERRCODE = '42501';
                END IF;

                PERFORM 1 FROM public.map WHERE id = p_map_id FOR UPDATE;
                IF NOT FOUND THEN
                    RETURN FALSE;
                END IF;

                SELECT id INTO target_location_id
                FROM public.location
                WHERE map_id = p_map_id AND location_id = p_location_id
                FOR UPDATE;
                IF NOT FOUND THEN
                    RETURN FALSE;
                END IF;

                DELETE FROM public.location_secret WHERE location_id = target_location_id;
                DELETE FROM public.location WHERE id = target_location_id;

                UPDATE public.location
                SET location_id = -location_id
                WHERE map_id = p_map_id;

                WITH numbered AS (
                    SELECT id,
                           row_number() OVER (ORDER BY -location_id, id)::integer AS new_location_id
                    FROM public.location
                    WHERE map_id = p_map_id
                )
                UPDATE public.location AS location
                SET location_id = numbered.new_location_id
                FROM numbered
                WHERE location.id = numbered.id;

                RETURN TRUE;
            END;
            $$;
        """)
        op.execute('GRANT EXECUTE ON FUNCTION public.app_delete_location_and_reindex(integer, integer) TO dnd_map_app_runtime')
        op.execute('REVOKE ALL ON FUNCTION public.app_player_pins_enabled(integer) FROM dnd_map_app_runtime')
        op.execute('DROP FUNCTION public.app_player_pins_enabled(integer)')
        op.execute('REVOKE UPDATE(allow_player_pins) ON public.map FROM dnd_map_app_runtime')
        op.execute('REVOKE UPDATE(allow_player_pins) ON public.campaign FROM dnd_map_app_runtime')

    op.drop_column('campaign', 'allow_player_pins')