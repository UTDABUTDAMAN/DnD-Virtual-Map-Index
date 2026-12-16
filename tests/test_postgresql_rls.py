from datetime import datetime, timezone
import unittest

import psycopg

from project.config import settings


class PostgreSQLRlsTestCase(unittest.TestCase):
    def setUp(self):
        database_url = settings.MIGRATION_DATABASE_URL
        if not database_url or not database_url.startswith('postgresql'):
            self.skipTest('Set MIGRATION_DATABASE_URL to an owner connection to run PostgreSQL RLS tests.')
        database_url = database_url.replace('postgresql+psycopg://', 'postgresql://', 1)
        self.connection = psycopg.connect(database_url)
        self.cursor = self.connection.cursor()

        created_at = datetime.now(timezone.utc)
        suffix = str(int(created_at.timestamp() * 1_000_000))
        self.gm_name = f'rls_gm_{suffix}'
        self.player_name = f'rls_player_{suffix}'
        self.other_name = f'rls_other_{suffix}'

        self.cursor.execute(
            'INSERT INTO "user" (username, email, password_hash, created_at) '
            'VALUES (%s, %s, %s, %s) RETURNING id',
            (self.gm_name, f'{self.gm_name}@example.invalid', 'test-hash', created_at),
        )
        self.gm_id = self.cursor.fetchone()[0]
        self.cursor.execute(
            'INSERT INTO "user" (username, email, password_hash, created_at) '
            'VALUES (%s, %s, %s, %s) RETURNING id',
            (self.player_name, f'{self.player_name}@example.invalid', 'test-hash', created_at),
        )
        self.player_id = self.cursor.fetchone()[0]
        self.cursor.execute(
            'INSERT INTO "user" (username, email, password_hash, created_at) '
            'VALUES (%s, %s, %s, %s) RETURNING id',
            (self.other_name, f'{self.other_name}@example.invalid', 'test-hash', created_at),
        )
        self.other_id = self.cursor.fetchone()[0]

        self.cursor.execute(
            'INSERT INTO campaign (name, description, created_by_id, created_at) '
            'VALUES (%s, NULL, %s, %s) RETURNING id',
            (f'RLS Campaign {suffix}', self.gm_id, created_at),
        )
        self.campaign_id = self.cursor.fetchone()[0]
        self.cursor.execute(
            'INSERT INTO campaign_membership '
            '(campaign_id, user_id, role, status, player_name, invited_by_id, created_at) '
            'VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id',
            (self.campaign_id, self.gm_id, 'gamemaster', 'active', 'Test GM', self.gm_id, created_at),
        )
        self.gm_membership_id = self.cursor.fetchone()[0]
        self.cursor.execute(
            'INSERT INTO campaign_membership '
            '(campaign_id, user_id, role, status, player_name, invited_by_id, created_at) '
            'VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id',
            (self.campaign_id, self.player_id, 'player', 'active', 'Test Player', self.gm_id, created_at),
        )
        self.player_membership_id = self.cursor.fetchone()[0]

        self.cursor.execute(
            'INSERT INTO map '
            '(campaign_id, name, description, pdf_filename, markers_configured, created_by_id, created_at) '
            'VALUES (%s, %s, NULL, %s, TRUE, %s, %s) RETURNING id',
            (self.campaign_id, 'RLS Shared Map', 'shared.pdf', self.gm_id, created_at),
        )
        self.shared_map_id = self.cursor.fetchone()[0]
        self.cursor.execute(
            'INSERT INTO map '
            '(campaign_id, name, description, pdf_filename, markers_configured, created_by_id, created_at) '
            'VALUES (%s, %s, NULL, %s, TRUE, %s, %s) RETURNING id',
            (None, 'RLS Private Map', 'private.pdf', self.other_id, created_at),
        )
        self.private_map_id = self.cursor.fetchone()[0]
        self.cursor.execute(
            'INSERT INTO map '
            '(campaign_id, name, description, pdf_filename, markers_configured, allow_player_pins, created_by_id, created_at) '
            'VALUES (%s, %s, NULL, %s, FALSE, FALSE, %s, %s) RETURNING id',
            (self.campaign_id, 'RLS Unpublished Map', 'unpublished.pdf', self.gm_id, created_at),
        )
        self.unpublished_map_id = self.cursor.fetchone()[0]

        self.cursor.execute(
            'INSERT INTO location (map_id, location_id, x, y, name, description) '
            'VALUES (%s, 1, 0.25, 0.75, %s, %s) RETURNING id',
            (self.shared_map_id, 'Public Place', 'Public detail'),
        )
        self.shared_location_id = self.cursor.fetchone()[0]
        self.cursor.execute(
            'INSERT INTO location_secret (location_id, notes) VALUES (%s, %s)',
            (self.shared_location_id, 'Secret detail'),
        )
        self.cursor.execute(
            'INSERT INTO location (map_id, location_id, x, y, name, description) '
            'VALUES (%s, 1, 0.5, 0.5, %s, %s)',
            (self.private_map_id, 'Private Place', 'Private detail'),
        )
        self.cursor.execute(
            'INSERT INTO location (map_id, location_id, x, y, name, description) '
            'VALUES (%s, 1, 0.5, 0.5, %s, %s)',
            (self.unpublished_map_id, 'Unpublished Place', 'Hidden until published'),
        )

        self.cursor.execute('SET LOCAL ROLE dnd_map_app_runtime')

    def tearDown(self):
        self.connection.rollback()
        self.cursor.close()
        self.connection.close()

    def set_user_context(self, user_id):
        self.cursor.execute("SELECT set_config('app.user_id', %s, true)", (str(user_id),))
        self.cursor.execute("SELECT set_config('app.auth_mode', '', true)")

    def test_selects_are_scoped_and_gm_writes_are_protected(self):
        self.set_user_context(self.player_id)

        self.cursor.execute('SELECT id FROM map ORDER BY id')
        self.assertEqual(
            [row[0] for row in self.cursor.fetchall()],
            [self.shared_map_id, self.unpublished_map_id],
        )
        self.cursor.execute('SELECT id FROM location ORDER BY id')
        self.assertEqual([row[0] for row in self.cursor.fetchall()], [self.shared_location_id])
        self.cursor.execute('SELECT notes FROM location_secret WHERE location_id = %s', (self.shared_location_id,))
        self.assertIsNone(self.cursor.fetchone())
        self.cursor.execute('SELECT id FROM "user" ORDER BY id')
        self.assertEqual([row[0] for row in self.cursor.fetchall()], [self.player_id])
        self.cursor.execute(
            'SELECT public.app_public_username(%s, %s, %s)',
            (self.gm_id, self.campaign_id, self.shared_map_id),
        )
        self.assertEqual(self.cursor.fetchone()[0], self.gm_name)

        self.cursor.execute('SAVEPOINT deny_role_escalation')
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            self.cursor.execute(
                'UPDATE campaign_membership SET role = %s WHERE id = %s',
                ('gamemaster', self.player_membership_id),
            )
        self.cursor.execute('ROLLBACK TO SAVEPOINT deny_role_escalation')
        self.cursor.execute('RELEASE SAVEPOINT deny_role_escalation')

        self.cursor.execute('SAVEPOINT deny_membership_scope_change')
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            self.cursor.execute(
                'UPDATE campaign_membership SET campaign_id = %s WHERE id = %s',
                (self.campaign_id + 100, self.player_membership_id),
            )
        self.cursor.execute('ROLLBACK TO SAVEPOINT deny_membership_scope_change')
        self.cursor.execute('RELEASE SAVEPOINT deny_membership_scope_change')

        self.cursor.execute('SAVEPOINT deny_marker_column_write')
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            self.cursor.execute(
                'UPDATE location SET x = %s WHERE id = %s',
                (0.9, self.shared_location_id),
            )
        self.cursor.execute('ROLLBACK TO SAVEPOINT deny_marker_column_write')
        self.cursor.execute('RELEASE SAVEPOINT deny_marker_column_write')

        self.cursor.execute('SAVEPOINT deny_marker_write')
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            self.cursor.execute(
                'SELECT public.app_update_marker_position(%s, %s, %s, %s, %s)',
                (self.shared_map_id, self.shared_location_id, 9, 0.3, 0.4),
            )
        self.cursor.execute('ROLLBACK TO SAVEPOINT deny_marker_write')
        self.cursor.execute('RELEASE SAVEPOINT deny_marker_write')

        self.set_user_context(self.gm_id)
        self.cursor.execute('SELECT notes FROM location_secret WHERE location_id = %s', (self.shared_location_id,))
        self.assertEqual(self.cursor.fetchone()[0], 'Secret detail')
        self.cursor.execute(
            'SELECT public.app_stage_marker_ids(%s, ARRAY[%s]::integer[])',
            (self.shared_map_id, self.shared_location_id),
        )
        self.cursor.execute(
            'SELECT public.app_update_marker_position(%s, %s, %s, %s, %s)',
            (self.shared_map_id, self.shared_location_id, 9, 0.3, 0.4),
        )
        self.cursor.execute('SELECT location_id, x, y FROM location WHERE id = %s', (self.shared_location_id,))
        self.assertEqual(self.cursor.fetchone(), (9, 0.3, 0.4))
        self.cursor.execute(
            'SELECT public.app_transfer_campaign_ownership(%s, %s)',
            (self.campaign_id, self.player_membership_id),
        )
        self.assertTrue(self.cursor.fetchone()[0])
        self.cursor.execute('SELECT role FROM campaign_membership WHERE id = %s', (self.player_membership_id,))
        self.assertEqual(self.cursor.fetchone()[0], 'gamemaster')

    def test_only_gms_can_change_player_pin_settings(self):
        self.set_user_context(self.gm_id)
        self.cursor.execute(
            'UPDATE campaign SET allow_player_pins = FALSE WHERE id = %s',
            (self.campaign_id,),
        )
        self.assertEqual(self.cursor.rowcount, 1)
        self.cursor.execute(
            'UPDATE map SET allow_player_pins = FALSE WHERE id = %s',
            (self.shared_map_id,),
        )
        self.assertEqual(self.cursor.rowcount, 1)
        self.cursor.execute('SELECT public.app_player_pins_enabled(%s)', (self.shared_map_id,))
        self.assertFalse(self.cursor.fetchone()[0])

        self.set_user_context(self.player_id)
        self.cursor.execute(
            'UPDATE campaign SET allow_player_pins = TRUE WHERE id = %s',
            (self.campaign_id,),
        )
        self.assertEqual(self.cursor.rowcount, 0)
        self.cursor.execute(
            'UPDATE map SET allow_player_pins = TRUE WHERE id = %s',
            (self.shared_map_id,),
        )
        self.assertEqual(self.cursor.rowcount, 0)

    def test_allowed_player_delete_compacts_marker_ids(self):
        self.set_user_context(self.gm_id)
        self.cursor.execute(
            'INSERT INTO location (map_id, location_id, x, y, name, description) '
            'VALUES (%s, 2, 0.3, 0.3, %s, NULL), (%s, 3, 0.4, 0.4, %s, NULL)',
            (self.shared_map_id, 'Deleted Place', self.shared_map_id, 'Last Place'),
        )

        self.set_user_context(self.player_id)
        self.cursor.execute(
            'SELECT public.app_delete_location_and_reindex(%s, %s)',
            (self.shared_map_id, 2),
        )
        self.assertTrue(self.cursor.fetchone()[0])
        self.cursor.execute(
            'SELECT location_id, name FROM location WHERE map_id = %s ORDER BY location_id',
            (self.shared_map_id,),
        )
        self.assertEqual(self.cursor.fetchall(), [(1, 'Public Place'), (2, 'Last Place')])

    def test_players_can_insert_and_update_locations_only_when_pins_enabled(self):
        self.set_user_context(self.player_id)
        self.cursor.execute(
            'INSERT INTO location (map_id, location_id, x_pct, y_pct, name, description) '
            'VALUES (%s, 2, 15.0, 25.0, %s, %s)',
            (self.shared_map_id, 'Player Pin', 'Added by player'),
        )
        self.cursor.execute(
            'UPDATE location SET name = %s, x_pct = 20.0, y_pct = 30.0 '
            'WHERE map_id = %s AND location_id = 2',
            ('Updated Player Pin', self.shared_map_id),
        )
        self.assertEqual(self.cursor.rowcount, 1)

        # Disable player pins as GM -> player inserts/updates must be blocked
        self.set_user_context(self.gm_id)
        self.cursor.execute(
            'UPDATE map SET allow_player_pins = FALSE WHERE id = %s',
            (self.shared_map_id,),
        )
        self.set_user_context(self.player_id)
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            self.cursor.execute(
                'INSERT INTO location (map_id, location_id, x_pct, y_pct, name, description) '
                'VALUES (%s, 3, 50.0, 50.0, %s, NULL)',
                (self.shared_map_id, 'Blocked Pin'),
            )

        # New map with markers_configured=FALSE but allow_player_pins=TRUE allows player inserts
        self.set_user_context(self.gm_id)
        self.cursor.execute(
            'UPDATE map SET allow_player_pins = TRUE WHERE id = %s',
            (self.unpublished_map_id,),
        )
        self.set_user_context(self.player_id)
        self.cursor.execute(
            'INSERT INTO location (map_id, location_id, x_pct, y_pct, name, description) '
            'VALUES (%s, 2, 12.0, 34.0, %s, NULL)',
            (self.unpublished_map_id, 'Early Player Pin'),
        )

    def test_gm_can_atomically_delete_campaign_and_all_memberships(self):
        self.set_user_context(self.gm_id)
        self.cursor.execute('SELECT public.app_delete_campaign(%s)', (self.campaign_id,))
        self.assertTrue(self.cursor.fetchone()[0])

        # Neither GM nor player should see any remaining campaign or memberships
        self.set_user_context(self.player_id)
        self.cursor.execute('SELECT count(*) FROM campaign WHERE id = %s', (self.campaign_id,))
        self.assertEqual(self.cursor.fetchone()[0], 0)
        self.cursor.execute('SELECT count(*) FROM campaign_membership WHERE campaign_id = %s', (self.campaign_id,))
        self.assertEqual(self.cursor.fetchone()[0], 0)
        self.cursor.execute('SELECT count(*) FROM map WHERE id = %s', (self.shared_map_id,))
        self.assertEqual(self.cursor.fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()