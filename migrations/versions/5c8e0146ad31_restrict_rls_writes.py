"""Restrict RLS runtime writes to permitted columns and operations.

Revision ID: 5c8e0146ad31
Revises: 91dc2b6f48a1
Create Date: 2026-12-03

"""
from alembic import op


revision = '5c8e0146ad31'
down_revision = '91dc2b6f48a1'
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != 'postgresql':
        return

    op.execute('REVOKE UPDATE ON public.campaign, public.campaign_membership, public.map, public.map_membership, public.location FROM dnd_map_app_runtime')
    op.execute('GRANT UPDATE(status, player_name) ON public.campaign_membership TO dnd_map_app_runtime')
    op.execute('GRANT UPDATE(campaign_id) ON public.map TO dnd_map_app_runtime')
    op.execute('GRANT UPDATE(status, player_name) ON public.map_membership TO dnd_map_app_runtime')
    op.execute('GRANT UPDATE(name, description) ON public.location TO dnd_map_app_runtime')

    op.execute("""
        CREATE FUNCTION public.app_stage_marker_ids(target_map_id integer, selected_location_ids integer[]) RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
            IF NOT public.app_is_map_gm(target_map_id) THEN
                RAISE EXCEPTION 'Only a map GM can stage marker IDs' USING ERRCODE = '42501';
            END IF;
            UPDATE public.location
            SET location_id = -id
            WHERE map_id = target_map_id
              AND id = ANY(COALESCE(selected_location_ids, ARRAY[]::integer[]));
        END;
        $$
    """)
    op.execute("""
        CREATE FUNCTION public.app_update_marker_position(
            target_map_id integer,
            target_location_id integer,
            new_marker_id integer,
            new_x double precision,
            new_y double precision
        ) RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
            IF NOT public.app_is_map_gm(target_map_id) THEN
                RAISE EXCEPTION 'Only a map GM can update marker positions' USING ERRCODE = '42501';
            END IF;
            IF new_marker_id < 1 OR new_x < 0 OR new_x > 1 OR new_y < 0 OR new_y > 1 THEN
                RAISE EXCEPTION 'Invalid marker ID or coordinates' USING ERRCODE = '22023';
            END IF;
            UPDATE public.location
            SET location_id = new_marker_id, x = new_x, y = new_y
            WHERE id = target_location_id AND map_id = target_map_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Marker does not belong to this map' USING ERRCODE = 'P0002';
            END IF;
        END;
        $$
    """)
    op.execute("""
        CREATE FUNCTION public.app_transfer_campaign_ownership(target_campaign_id integer, target_membership_id integer) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
            IF NOT public.app_is_campaign_gm(target_campaign_id) THEN
                RAISE EXCEPTION 'Only a campaign GM can transfer ownership' USING ERRCODE = '42501';
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM public.campaign_membership cm
                WHERE cm.id = target_membership_id
                  AND cm.campaign_id = target_campaign_id
                  AND cm.status = 'active'
                  AND cm.role = 'player'
                  AND cm.user_id <> public.app_current_user_id()
            ) THEN
                RETURN false;
            END IF;
            UPDATE public.campaign_membership
            SET role = 'player'
            WHERE campaign_id = target_campaign_id AND status = 'active' AND role = 'gamemaster';
            UPDATE public.campaign_membership
            SET role = 'gamemaster'
            WHERE id = target_membership_id AND campaign_id = target_campaign_id;
            RETURN true;
        END;
        $$
    """)
    op.execute('GRANT EXECUTE ON FUNCTION public.app_stage_marker_ids(integer, integer[]) TO dnd_map_app_runtime')
    op.execute('GRANT EXECUTE ON FUNCTION public.app_update_marker_position(integer, integer, integer, double precision, double precision) TO dnd_map_app_runtime')
    op.execute('GRANT EXECUTE ON FUNCTION public.app_transfer_campaign_ownership(integer, integer) TO dnd_map_app_runtime')
    op.execute('REVOKE ALL ON FUNCTION public.app_stage_marker_ids(integer, integer[]) FROM PUBLIC')
    op.execute('REVOKE ALL ON FUNCTION public.app_update_marker_position(integer, integer, integer, double precision, double precision) FROM PUBLIC')
    op.execute('REVOKE ALL ON FUNCTION public.app_transfer_campaign_ownership(integer, integer) FROM PUBLIC')


def downgrade():
    if op.get_bind().dialect.name != 'postgresql':
        return
    op.execute('GRANT UPDATE ON public.campaign, public.campaign_membership, public.map, public.map_membership, public.location TO dnd_map_app_runtime')
    op.execute('DROP FUNCTION public.app_transfer_campaign_ownership(integer, integer)')
    op.execute('DROP FUNCTION public.app_update_marker_position(integer, integer, integer, double precision, double precision)')
    op.execute('DROP FUNCTION public.app_stage_marker_ids(integer, integer[])')