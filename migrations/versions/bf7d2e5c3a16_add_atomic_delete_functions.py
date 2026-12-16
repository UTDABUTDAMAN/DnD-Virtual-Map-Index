"""Add SECURITY DEFINER functions for atomic campaign and map deletion under RLS.

Revision ID: bf7d2e5c3a16
Revises: ae6c1d4b2f05
Create Date: 2026-12-16

"""
from alembic import op


revision = 'bf7d2e5c3a16'
down_revision = 'ae6c1d4b2f05'
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != 'postgresql':
        return

    op.execute("""
        CREATE OR REPLACE FUNCTION public.app_delete_campaign(p_campaign_id integer) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
            IF NOT public.app_is_campaign_gm(p_campaign_id) THEN
                RAISE EXCEPTION 'Only a campaign GM can delete this campaign' USING ERRCODE = '42501';
            END IF;

            DELETE FROM public.location_secret ls
            USING public.location l
            JOIN public.map m ON m.id = l.map_id
            WHERE ls.location_id = l.id AND m.campaign_id = p_campaign_id;

            DELETE FROM public.location l
            USING public.map m
            WHERE l.map_id = m.id AND m.campaign_id = p_campaign_id;

            DELETE FROM public.map_membership mm
            USING public.map m
            WHERE mm.map_id = m.id AND m.campaign_id = p_campaign_id;

            DELETE FROM public.map WHERE campaign_id = p_campaign_id;
            DELETE FROM public.campaign_membership WHERE campaign_id = p_campaign_id;
            DELETE FROM public.campaign WHERE id = p_campaign_id;
            RETURN FOUND;
        END;
        $$;
    """)

    op.execute("""
        CREATE OR REPLACE FUNCTION public.app_delete_map(p_map_id integer) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
            IF NOT public.app_is_map_gm(p_map_id) THEN
                RAISE EXCEPTION 'Only a map GM can delete this map' USING ERRCODE = '42501';
            END IF;

            DELETE FROM public.location_secret ls
            USING public.location l
            WHERE ls.location_id = l.id AND l.map_id = p_map_id;

            DELETE FROM public.location WHERE map_id = p_map_id;
            DELETE FROM public.map_membership WHERE map_id = p_map_id;
            DELETE FROM public.map WHERE id = p_map_id;
            RETURN FOUND;
        END;
        $$;
    """)

    op.execute('REVOKE ALL ON FUNCTION public.app_delete_campaign(integer) FROM PUBLIC')
    op.execute('GRANT EXECUTE ON FUNCTION public.app_delete_campaign(integer) TO dnd_map_app_runtime')
    op.execute('REVOKE ALL ON FUNCTION public.app_delete_map(integer) FROM PUBLIC')
    op.execute('GRANT EXECUTE ON FUNCTION public.app_delete_map(integer) TO dnd_map_app_runtime')


def downgrade():
    if op.get_bind().dialect.name != 'postgresql':
        return

    op.execute('REVOKE ALL ON FUNCTION public.app_delete_map(integer) FROM dnd_map_app_runtime')
    op.execute('DROP FUNCTION IF EXISTS public.app_delete_map(integer)')
    op.execute('REVOKE ALL ON FUNCTION public.app_delete_campaign(integer) FROM dnd_map_app_runtime')
    op.execute('DROP FUNCTION IF EXISTS public.app_delete_campaign(integer)')
