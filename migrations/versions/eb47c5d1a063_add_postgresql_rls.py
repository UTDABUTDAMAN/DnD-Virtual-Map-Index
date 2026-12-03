"""Protect tenant rows with PostgreSQL row-level security.

Revision ID: eb47c5d1a063
Revises: d0f9b2186a4c
Create Date: 2026-12-03

"""
from alembic import op
import sqlalchemy as sa


revision = 'eb47c5d1a063'
down_revision = 'd0f9b2186a4c'
branch_labels = None
depends_on = None


RLS_FUNCTIONS = """
CREATE FUNCTION public.app_current_user_id() RETURNS integer
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$ SELECT NULLIF(current_setting('app.user_id', true), '')::integer $$;

CREATE FUNCTION public.app_has_campaign_access(target_campaign_id integer) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$ SELECT EXISTS (
    SELECT 1 FROM public.campaign_membership cm
    WHERE cm.campaign_id = target_campaign_id
      AND cm.user_id = public.app_current_user_id()
      AND cm.status = 'active'
) $$;

CREATE FUNCTION public.app_is_campaign_gm(target_campaign_id integer) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$ SELECT EXISTS (
    SELECT 1 FROM public.campaign_membership cm
    WHERE cm.campaign_id = target_campaign_id
      AND cm.user_id = public.app_current_user_id()
      AND cm.status = 'active'
      AND cm.role = 'gamemaster'
) $$;

CREATE FUNCTION public.app_is_campaign_creator(target_campaign_id integer) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$ SELECT EXISTS (
    SELECT 1 FROM public.campaign c
    WHERE c.id = target_campaign_id
      AND c.created_by_id = public.app_current_user_id()
) $$;

CREATE FUNCTION public.app_has_map_access(target_map_id integer) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$ SELECT EXISTS (
    SELECT 1 FROM public.map_membership mm
    WHERE mm.map_id = target_map_id
      AND mm.user_id = public.app_current_user_id()
      AND mm.status = 'active'
) OR EXISTS (
    SELECT 1 FROM public.map m
    JOIN public.campaign_membership cm ON cm.campaign_id = m.campaign_id
    WHERE m.id = target_map_id
      AND cm.user_id = public.app_current_user_id()
      AND cm.status = 'active'
) $$;

CREATE FUNCTION public.app_is_map_gm(target_map_id integer) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$ SELECT EXISTS (
    SELECT 1 FROM public.map_membership mm
    WHERE mm.map_id = target_map_id
      AND mm.user_id = public.app_current_user_id()
      AND mm.status = 'active'
      AND mm.role = 'gamemaster'
) OR EXISTS (
    SELECT 1 FROM public.map m
    JOIN public.campaign_membership cm ON cm.campaign_id = m.campaign_id
    WHERE m.id = target_map_id
      AND cm.user_id = public.app_current_user_id()
      AND cm.status = 'active'
      AND cm.role = 'gamemaster'
) $$;

CREATE FUNCTION public.app_is_map_creator(target_map_id integer) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$ SELECT EXISTS (
    SELECT 1 FROM public.map m
    WHERE m.id = target_map_id
      AND m.created_by_id = public.app_current_user_id()
) $$;

CREATE FUNCTION public.app_can_view_campaign(target_campaign_id integer) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$ SELECT public.app_has_campaign_access(target_campaign_id) OR EXISTS (
    SELECT 1 FROM public.campaign_membership cm
    WHERE cm.campaign_id = target_campaign_id
      AND cm.user_id = public.app_current_user_id()
      AND cm.status = 'invited'
) $$;

CREATE FUNCTION public.app_can_view_map(target_map_id integer) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$ SELECT public.app_has_map_access(target_map_id) OR EXISTS (
    SELECT 1 FROM public.map_membership mm
    WHERE mm.map_id = target_map_id
      AND mm.user_id = public.app_current_user_id()
      AND mm.status = 'invited'
) OR EXISTS (
    SELECT 1 FROM public.map m
    JOIN public.campaign_membership cm ON cm.campaign_id = m.campaign_id
    WHERE m.id = target_map_id
      AND cm.user_id = public.app_current_user_id()
      AND cm.status IN ('active', 'invited')
) $$;

CREATE FUNCTION public.app_can_read_map_data(target_map_id integer) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$ SELECT public.app_is_map_gm(target_map_id) OR EXISTS (
    SELECT 1 FROM public.map m
    WHERE m.id = target_map_id
      AND m.markers_configured IS TRUE
      AND public.app_has_map_access(target_map_id)
) $$;

CREATE FUNCTION public.app_public_username(target_user_id integer, target_campaign_id integer DEFAULT NULL, target_map_id integer DEFAULT NULL) RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    SELECT u.username
    FROM public."user" u
    WHERE u.id = target_user_id
      AND (
        u.id = public.app_current_user_id()
        OR (
          target_campaign_id IS NOT NULL
          AND public.app_has_campaign_access(target_campaign_id)
          AND EXISTS (
            SELECT 1 FROM public.campaign_membership target_cm
            WHERE target_cm.campaign_id = target_campaign_id
              AND target_cm.user_id = target_user_id
              AND (target_cm.status = 'active' OR (target_cm.status = 'invited' AND public.app_is_campaign_gm(target_campaign_id)))
          )
        )
        OR (
          target_map_id IS NOT NULL
          AND public.app_has_map_access(target_map_id)
          AND (
            EXISTS (
              SELECT 1 FROM public.map_membership target_mm
              WHERE target_mm.map_id = target_map_id
                AND target_mm.user_id = target_user_id
                AND (target_mm.status = 'active' OR (target_mm.status = 'invited' AND public.app_is_map_gm(target_map_id)))
            )
            OR EXISTS (
              SELECT 1 FROM public.map target_map
              JOIN public.campaign_membership target_cm ON target_cm.campaign_id = target_map.campaign_id
              WHERE target_map.id = target_map_id
                AND target_cm.user_id = target_user_id
                AND (target_cm.status = 'active' OR (target_cm.status = 'invited' AND public.app_is_map_gm(target_map_id)))
            )
          )
        )
      )
$$;
"""


RLS_POLICIES = """
ALTER TABLE public."user" ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.campaign ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.campaign_membership ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.map ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.map_membership ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.location ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.location_secret ENABLE ROW LEVEL SECURITY;

CREATE POLICY user_select_scoped ON public."user" FOR SELECT
USING (id = public.app_current_user_id() OR current_setting('app.auth_mode', true) IN ('login', 'lookup', 'register'));
CREATE POLICY user_insert_registration ON public."user" FOR INSERT
WITH CHECK (current_setting('app.auth_mode', true) = 'register');

CREATE POLICY campaign_select_scoped ON public.campaign FOR SELECT
USING (public.app_can_view_campaign(id));
CREATE POLICY campaign_insert_scoped ON public.campaign FOR INSERT
WITH CHECK (created_by_id = public.app_current_user_id());
CREATE POLICY campaign_update_scoped ON public.campaign FOR UPDATE
USING (public.app_is_campaign_gm(id)) WITH CHECK (public.app_is_campaign_gm(id));
CREATE POLICY campaign_delete_scoped ON public.campaign FOR DELETE
USING (public.app_is_campaign_gm(id));

CREATE POLICY campaign_membership_select_scoped ON public.campaign_membership FOR SELECT
USING (user_id = public.app_current_user_id() OR public.app_has_campaign_access(campaign_id));
CREATE POLICY campaign_membership_insert_scoped ON public.campaign_membership FOR INSERT
WITH CHECK (
    public.app_is_campaign_gm(campaign_id)
    OR (public.app_is_campaign_creator(campaign_id) AND user_id = public.app_current_user_id() AND role = 'gamemaster' AND status = 'active')
);
CREATE POLICY campaign_membership_update_scoped ON public.campaign_membership FOR UPDATE
USING (public.app_is_campaign_gm(campaign_id) OR user_id = public.app_current_user_id())
WITH CHECK (public.app_is_campaign_gm(campaign_id) OR user_id = public.app_current_user_id());
CREATE POLICY campaign_membership_delete_scoped ON public.campaign_membership FOR DELETE
USING (public.app_is_campaign_gm(campaign_id));

CREATE POLICY map_select_scoped ON public.map FOR SELECT
USING (public.app_can_view_map(id));
CREATE POLICY map_insert_scoped ON public.map FOR INSERT
WITH CHECK (
    created_by_id = public.app_current_user_id()
    AND (campaign_id IS NULL OR public.app_is_campaign_gm(campaign_id))
);
CREATE POLICY map_update_scoped ON public.map FOR UPDATE
USING (public.app_is_map_gm(id)) WITH CHECK (public.app_is_map_gm(id));
CREATE POLICY map_delete_scoped ON public.map FOR DELETE
USING (public.app_is_map_gm(id));

CREATE POLICY map_membership_select_scoped ON public.map_membership FOR SELECT
USING (user_id = public.app_current_user_id() OR public.app_has_map_access(map_id));
CREATE POLICY map_membership_insert_scoped ON public.map_membership FOR INSERT
WITH CHECK (
    public.app_is_map_gm(map_id)
    OR (public.app_is_map_creator(map_id) AND user_id = public.app_current_user_id() AND role = 'gamemaster' AND status = 'active')
);
CREATE POLICY map_membership_update_scoped ON public.map_membership FOR UPDATE
USING (public.app_is_map_gm(map_id) OR user_id = public.app_current_user_id())
WITH CHECK (public.app_is_map_gm(map_id) OR user_id = public.app_current_user_id());
CREATE POLICY map_membership_delete_scoped ON public.map_membership FOR DELETE
USING (public.app_is_map_gm(map_id));

CREATE POLICY location_select_scoped ON public.location FOR SELECT
USING (public.app_can_read_map_data(map_id));
CREATE POLICY location_insert_scoped ON public.location FOR INSERT
WITH CHECK (public.app_is_map_gm(map_id));
CREATE POLICY location_update_scoped ON public.location FOR UPDATE
USING (public.app_can_read_map_data(map_id)) WITH CHECK (public.app_can_read_map_data(map_id));
CREATE POLICY location_delete_scoped ON public.location FOR DELETE
USING (public.app_is_map_gm(map_id));

CREATE POLICY location_secret_select_gm ON public.location_secret FOR SELECT
USING (EXISTS (SELECT 1 FROM public.location l WHERE l.id = location_id AND public.app_is_map_gm(l.map_id)));
CREATE POLICY location_secret_insert_gm ON public.location_secret FOR INSERT
WITH CHECK (EXISTS (SELECT 1 FROM public.location l WHERE l.id = location_id AND public.app_is_map_gm(l.map_id)));
CREATE POLICY location_secret_update_gm ON public.location_secret FOR UPDATE
USING (EXISTS (SELECT 1 FROM public.location l WHERE l.id = location_id AND public.app_is_map_gm(l.map_id)))
WITH CHECK (EXISTS (SELECT 1 FROM public.location l WHERE l.id = location_id AND public.app_is_map_gm(l.map_id)));
CREATE POLICY location_secret_delete_gm ON public.location_secret FOR DELETE
USING (EXISTS (SELECT 1 FROM public.location l WHERE l.id = location_id AND public.app_is_map_gm(l.map_id)));

GRANT USAGE ON SCHEMA public TO dnd_map_app_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE ON public."user", public.campaign, public.campaign_membership,
    public.map, public.map_membership, public.location, public.location_secret TO dnd_map_app_runtime;
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO dnd_map_app_runtime;
GRANT EXECUTE ON FUNCTION public.app_current_user_id() TO dnd_map_app_runtime;
GRANT EXECUTE ON FUNCTION public.app_has_campaign_access(integer) TO dnd_map_app_runtime;
GRANT EXECUTE ON FUNCTION public.app_is_campaign_gm(integer) TO dnd_map_app_runtime;
GRANT EXECUTE ON FUNCTION public.app_is_campaign_creator(integer) TO dnd_map_app_runtime;
GRANT EXECUTE ON FUNCTION public.app_has_map_access(integer) TO dnd_map_app_runtime;
GRANT EXECUTE ON FUNCTION public.app_is_map_gm(integer) TO dnd_map_app_runtime;
GRANT EXECUTE ON FUNCTION public.app_is_map_creator(integer) TO dnd_map_app_runtime;
GRANT EXECUTE ON FUNCTION public.app_can_view_campaign(integer) TO dnd_map_app_runtime;
GRANT EXECUTE ON FUNCTION public.app_can_view_map(integer) TO dnd_map_app_runtime;
GRANT EXECUTE ON FUNCTION public.app_can_read_map_data(integer) TO dnd_map_app_runtime;
GRANT EXECUTE ON FUNCTION public.app_public_username(integer, integer, integer) TO dnd_map_app_runtime;
REVOKE ALL ON FUNCTION public.app_current_user_id() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.app_has_campaign_access(integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.app_is_campaign_gm(integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.app_is_campaign_creator(integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.app_has_map_access(integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.app_is_map_gm(integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.app_is_map_creator(integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.app_can_view_campaign(integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.app_can_view_map(integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.app_can_read_map_data(integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.app_public_username(integer, integer, integer) FROM PUBLIC;
"""


def upgrade():
    op.create_table(
        'location_secret',
        sa.Column('location_id', sa.Integer(), nullable=False),
        sa.Column('notes', sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(['location_id'], ['location.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('location_id'),
    )
    bind = op.get_bind()
    bind.execute(sa.text(
        'INSERT INTO location_secret (location_id, notes) '
        'SELECT id, notes FROM location WHERE notes IS NOT NULL'
    ))
    with op.batch_alter_table('location') as batch_op:
        batch_op.drop_column('notes')

    if bind.dialect.name == 'postgresql':
        op.execute(RLS_FUNCTIONS)
        op.execute(RLS_POLICIES)


def downgrade():
    bind = op.get_bind()
    with op.batch_alter_table('location') as batch_op:
        batch_op.add_column(sa.Column('notes', sa.Text(), nullable=True))
    bind.execute(sa.text(
        'UPDATE location SET notes = '
        '(SELECT notes FROM location_secret WHERE location_secret.location_id = location.id) '
        'WHERE EXISTS (SELECT 1 FROM location_secret WHERE location_secret.location_id = location.id)'
    ))

    if bind.dialect.name == 'postgresql':
        policies = {
            'location_secret': ('location_secret_select_gm', 'location_secret_insert_gm', 'location_secret_update_gm', 'location_secret_delete_gm'),
            'location': ('location_select_scoped', 'location_insert_scoped', 'location_update_scoped', 'location_delete_scoped'),
            'map_membership': ('map_membership_select_scoped', 'map_membership_insert_scoped', 'map_membership_update_scoped', 'map_membership_delete_scoped'),
            'map': ('map_select_scoped', 'map_insert_scoped', 'map_update_scoped', 'map_delete_scoped'),
            'campaign_membership': ('campaign_membership_select_scoped', 'campaign_membership_insert_scoped', 'campaign_membership_update_scoped', 'campaign_membership_delete_scoped'),
            'campaign': ('campaign_select_scoped', 'campaign_insert_scoped', 'campaign_update_scoped', 'campaign_delete_scoped'),
            'user': ('user_select_scoped', 'user_insert_registration'),
        }
        for table_name, table_policies in policies.items():
            for policy_name in table_policies:
                op.execute(f'DROP POLICY IF EXISTS {policy_name} ON public."{table_name}"')
        for table_name in ('location_secret', 'location', 'map_membership', 'map', 'campaign_membership', 'campaign', 'user'):
            op.execute(f'ALTER TABLE public."{table_name}" DISABLE ROW LEVEL SECURITY')
        op.execute('REVOKE ALL ON public."user", public.campaign, public.campaign_membership, public.map, public.map_membership, public.location, public.location_secret FROM dnd_map_app_runtime')
        op.execute('REVOKE USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public FROM dnd_map_app_runtime')
        for function_name, signature in (
            ('app_public_username', 'integer, integer, integer'),
            ('app_can_read_map_data', 'integer'),
            ('app_can_view_map', 'integer'),
            ('app_can_view_campaign', 'integer'),
            ('app_is_map_creator', 'integer'),
            ('app_is_map_gm', 'integer'),
            ('app_has_map_access', 'integer'),
            ('app_is_campaign_creator', 'integer'),
            ('app_is_campaign_gm', 'integer'),
            ('app_has_campaign_access', 'integer'),
            ('app_current_user_id', ''),
        ):
            op.execute(f'DROP FUNCTION IF EXISTS public.{function_name}({signature})')
    op.drop_table('location_secret')