"""Qualify the location-secret foreign key in RLS policies.

Revision ID: 91dc2b6f48a1
Revises: 4ca1e77d9a06
Create Date: 2026-12-03

"""
from alembic import op


revision = '91dc2b6f48a1'
down_revision = '4ca1e77d9a06'
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name != 'postgresql':
        return
    for action in ('select', 'insert', 'update', 'delete'):
        op.execute(f'DROP POLICY location_secret_{action}_gm ON public.location_secret')
    op.execute(
        'CREATE POLICY location_secret_select_gm ON public.location_secret FOR SELECT '
        'USING (EXISTS (SELECT 1 FROM public.location l '
        'WHERE l.id = location_secret.location_id AND public.app_is_map_gm(l.map_id)))'
    )
    op.execute(
        'CREATE POLICY location_secret_insert_gm ON public.location_secret FOR INSERT '
        'WITH CHECK (EXISTS (SELECT 1 FROM public.location l '
        'WHERE l.id = location_secret.location_id AND public.app_is_map_gm(l.map_id)))'
    )
    op.execute(
        'CREATE POLICY location_secret_update_gm ON public.location_secret FOR UPDATE '
        'USING (EXISTS (SELECT 1 FROM public.location l '
        'WHERE l.id = location_secret.location_id AND public.app_is_map_gm(l.map_id))) '
        'WITH CHECK (EXISTS (SELECT 1 FROM public.location l '
        'WHERE l.id = location_secret.location_id AND public.app_is_map_gm(l.map_id)))'
    )
    op.execute(
        'CREATE POLICY location_secret_delete_gm ON public.location_secret FOR DELETE '
        'USING (EXISTS (SELECT 1 FROM public.location l '
        'WHERE l.id = location_secret.location_id AND public.app_is_map_gm(l.map_id)))'
    )


def downgrade():
    if op.get_bind().dialect.name != 'postgresql':
        return
    for action in ('select', 'insert', 'update', 'delete'):
        op.execute(f'DROP POLICY location_secret_{action}_gm ON public.location_secret')
    op.execute(
        'CREATE POLICY location_secret_select_gm ON public.location_secret FOR SELECT '
        'USING (EXISTS (SELECT 1 FROM public.location l '
        'WHERE l.id = location_secret.location_id AND public.app_is_map_gm(l.map_id)))'
    )
    op.execute(
        'CREATE POLICY location_secret_insert_gm ON public.location_secret FOR INSERT '
        'WITH CHECK (EXISTS (SELECT 1 FROM public.location l '
        'WHERE l.id = location_secret.location_id AND public.app_is_map_gm(l.map_id)))'
    )
    op.execute(
        'CREATE POLICY location_secret_update_gm ON public.location_secret FOR UPDATE '
        'USING (EXISTS (SELECT 1 FROM public.location l '
        'WHERE l.id = location_secret.location_id AND public.app_is_map_gm(l.map_id))) '
        'WITH CHECK (EXISTS (SELECT 1 FROM public.location l '
        'WHERE l.id = location_secret.location_id AND public.app_is_map_gm(l.map_id)))'
    )
    op.execute(
        'CREATE POLICY location_secret_delete_gm ON public.location_secret FOR DELETE '
        'USING (EXISTS (SELECT 1 FROM public.location l '
        'WHERE l.id = location_secret.location_id AND public.app_is_map_gm(l.map_id)))'
    )