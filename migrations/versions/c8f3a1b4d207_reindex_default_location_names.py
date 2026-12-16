"""Update default Location names when markers are re-indexed after deletion.

Revision ID: c8f3a1b4d207
Revises: bf7d2e5c3a16
Create Date: 2026-12-16

"""
from alembic import op


revision = 'c8f3a1b4d207'
down_revision = 'bf7d2e5c3a16'
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != 'postgresql':
        return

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
                       (-location_id) AS old_location_id,
                       row_number() OVER (ORDER BY -location_id, id)::integer AS new_location_id
                FROM public.location
                WHERE map_id = p_map_id
            )
            UPDATE public.location AS location
            SET location_id = numbered.new_location_id,
                name = CASE
                    WHEN location.name IN ('Location ' || numbered.old_location_id, 'Marker ' || numbered.old_location_id, '')
                    THEN 'Location ' || numbered.new_location_id
                    ELSE location.name
                END
            FROM numbered
            WHERE location.id = numbered.id;

            RETURN TRUE;
        END;
        $$;
    """)


def downgrade():
    if op.get_bind().dialect.name != 'postgresql':
        return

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
