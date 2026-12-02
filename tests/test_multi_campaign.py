import io
import os
import shutil
import tempfile
import unittest

from project import create_app, db
from project.main.models import (
    User,
    Campaign,
    Map,
    Location,
    CampaignMembership,
    MapMembership,
    ROLE_GAMEMASTER,
    ROLE_PLAYER,
    STATUS_ACTIVE,
    STATUS_INVITED,
)
from project.main.services import get_active_members_for_map, get_effective_map_role


class MultiCampaignTestCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, 'test.db')
        self.upload_dir = os.path.join(self.tmpdir, 'uploads')

        self.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': f'sqlite:///{self.db_path}',
            'UPLOAD_FOLDER': self.upload_dir,
            'SECRET_KEY': 'test-secret',
        })
        with self.app.app_context():
            db.create_all()

        self.client = self.app.test_client()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def register(self, username, email, password='password123'):
        return self.client.post(
            '/register',
            data={
                'username': username,
                'email': email,
                'password': password,
                'confirm_password': password,
            },
            follow_redirects=True,
        )

    def login(self, identifier, password='password123'):
        return self.client.post(
            '/login',
            data={'identifier': identifier, 'password': password},
            follow_redirects=True,
        )

    def logout(self):
        return self.client.get('/logout', follow_redirects=True)

    def make_pdf_upload(self, filename='map.pdf'):
        return (io.BytesIO(b'%PDF-1.4\n%test pdf\n%%EOF'), filename)

    def test_registration_uniqueness_and_login_by_username_or_email(self):
        res = self.register('alice', 'alice@example.com')
        self.assertEqual(res.status_code, 200)
        self.assertIn(b'@alice', res.data)

        self.logout()
        # Duplicate username rejected
        res = self.register('ALICE', 'alice2@example.com')
        self.assertIn(b'already taken', res.data)

        # Duplicate email rejected
        res = self.register('alice2', 'ALICE@example.com')
        self.assertIn(b'already exists', res.data)

        # Login with email
        res = self.login('alice@example.com')
        self.assertIn(b'@alice', res.data)

        # Login with username
        self.logout()
        res = self.login('alice')
        self.assertIn(b'@alice', res.data)

    def test_dual_roles_inheritance_and_scoped_locations(self):
        self.register('alice', 'alice@example.com')
        self.client.post('/campaigns/create', data={'name': 'Camp A', 'player_name': 'GM Alice'})
        self.logout()

        self.register('bob', 'bob@example.com')
        self.client.post('/campaigns/create', data={'name': 'Camp B', 'player_name': 'GM Bob'})
        self.logout()

        self.register('carol', 'carol@example.com')
        self.logout()

        with self.app.app_context():
            camp_a = db.session.query(Campaign).filter_by(name='Camp A').one()
            camp_b = db.session.query(Campaign).filter_by(name='Camp B').one()
            camp_a_id, camp_b_id = camp_a.id, camp_b.id

        # Alice invites Bob to Camp A by email with non-unique player name "Shadow"
        self.login('alice')
        res = self.client.post(
            f'/campaigns/{camp_a_id}/invite',
            data={'identifier': 'bob@example.com', 'player_name': 'Shadow', 'role': 'player'},
            follow_redirects=True,
        )
        self.assertIn(b'Invited bob', res.data)

        # Alice creates Map 1 in Camp A (starts with empty locations)
        res = self.client.post(
            f'/campaigns/{camp_a_id}/maps/create',
            data={'name': 'Village A', 'pdf_file': self.make_pdf_upload('village_a.pdf')},
            follow_redirects=True,
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn(b'0 recorded location(s)', res.data)
        self.logout()

        # Bob accepts Camp A invite, and invites Alice to Camp B using SAME non-unique player_name "Shadow"
        self.login('bob')
        with self.app.app_context():
            bob = db.session.query(User).filter_by(username='bob').one()
            inv_a = db.session.query(CampaignMembership).filter_by(campaign_id=camp_a_id, user_id=bob.id).one()
            inv_a_id = inv_a.id
        self.client.post(f'/invitations/campaign/{inv_a_id}/respond', data={'action': 'accept'})

        res = self.client.post(
            f'/campaigns/{camp_b_id}/invite',
            data={'identifier': 'alice', 'player_name': 'Shadow', 'role': 'player'},
            follow_redirects=True,
        )
        self.assertIn(b'Invited alice', res.data)

        # Bob creates Map 2 in Camp B
        self.client.post(
            f'/campaigns/{camp_b_id}/maps/create',
            data={'name': 'Dungeon B', 'pdf_file': self.make_pdf_upload('dungeon_b.pdf')},
            follow_redirects=True,
        )
        self.logout()

        # Alice accepts Camp B invite
        self.login('alice')
        with self.app.app_context():
            alice = db.session.query(User).filter_by(username='alice').one()
            inv_b = db.session.query(CampaignMembership).filter_by(campaign_id=camp_b_id, user_id=alice.id).one()
            inv_b_id = inv_b.id
        self.client.post(f'/invitations/campaign/{inv_b_id}/respond', data={'action': 'accept'})

        with self.app.app_context():
            map1 = db.session.query(Map).filter_by(name='Village A').one()
            map2 = db.session.query(Map).filter_by(name='Dungeon B').one()
            alice = db.session.query(User).filter_by(username='alice').one()
            bob = db.session.query(User).filter_by(username='bob').one()
            carol = db.session.query(User).filter_by(username='carol').one()

            self.assertEqual(get_effective_map_role(alice.id, map1), ROLE_GAMEMASTER)
            self.assertEqual(get_effective_map_role(bob.id, map1), ROLE_PLAYER)
            self.assertEqual(get_effective_map_role(alice.id, map2), ROLE_PLAYER)
            self.assertEqual(get_effective_map_role(bob.id, map2), ROLE_GAMEMASTER)
            self.assertIsNone(get_effective_map_role(carol.id, map1))
            map1_id, map2_id = map1.id, map2.id

        # Alice (GM on Map 1) records V1 with secret notes
        res = self.client.post(
            f'/maps/{map1_id}/locations/V1/save',
            data={'name': 'Tavern', 'description': 'Cozy inn', 'notes': 'Secret Dragon Lair'},
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn(b'Secret Dragon Lair', res.data)
        self.logout()

        # Bob (Player on Map 1) sees public fields, NOT secret notes, and cannot overwrite notes
        self.login('bob')
        res = self.client.get(f'/maps/{map1_id}')
        self.assertEqual(res.status_code, 200)
        res = self.client.get(f'/maps/{map1_id}/pdf')
        self.assertEqual(res.status_code, 200)
        res.close()
        res = self.client.get(f'/maps/{map1_id}/locations/V1')
        self.assertIn(b'Cozy inn', res.data)
        self.assertNotIn(b'Secret Dragon Lair', res.data)

        res = self.client.post(
            f'/maps/{map1_id}/locations/V1/save',
            data={'name': 'Tavern Updated', 'description': 'Busy inn', 'notes': 'Player overwrite attempt'},
        )
        self.assertEqual(res.status_code, 200)
        self.assertNotIn(b'Player overwrite attempt', res.data)

        # Bob (GM on Map 2) can also create V1 independently on Map 2!
        res = self.client.post(
            f'/maps/{map2_id}/locations/V1/save',
            data={'name': 'Crypt Gate', 'description': 'Stone door', 'notes': 'Trap DC 15'},
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn(b'Trap DC 15', res.data)

        # Bob (Player in Camp A) cannot create a map in Camp A or invite players to Camp A
        res = self.client.post(
            f'/campaigns/{camp_a_id}/maps/create',
            data={'name': 'Unauthorized', 'pdf_file': self.make_pdf_upload()},
        )
        self.assertEqual(res.status_code, 403)
        res = self.client.post(
            f'/campaigns/{camp_a_id}/invite',
            data={'identifier': 'carol'},
        )
        self.assertEqual(res.status_code, 403)
        self.logout()

        # Verify Map 1 notes stayed intact and both maps have separate V1 locations
        with self.app.app_context():
            loc1 = db.session.query(Location).filter_by(map_id=map1_id, location_id=1).one()
            loc2 = db.session.query(Location).filter_by(map_id=map2_id, location_id=1).one()
            self.assertEqual(loc1.name, 'Tavern Updated')
            self.assertEqual(loc1.notes, 'Secret Dragon Lair')
            self.assertEqual(loc2.name, 'Crypt Gate')

        # Carol (non-member) gets 403 everywhere on Camp A / Map 1
        self.login('carol')
        self.assertEqual(self.client.get(f'/campaigns/{camp_a_id}').status_code, 403)
        self.assertEqual(self.client.get(f'/maps/{map1_id}').status_code, 403)
        self.assertEqual(self.client.get(f'/maps/{map1_id}/pdf').status_code, 403)
        self.assertEqual(self.client.get(f'/maps/{map1_id}/locations/V1').status_code, 403)

    def test_standalone_map_creation_and_attach_merges_unique_players(self):
        self.register('alice', 'alice@example.com')
        self.client.post('/campaigns/create', data={'name': 'Main Campaign'})
        self.logout()

        self.register('bob', 'bob@example.com')
        self.logout()
        self.register('carol', 'carol@example.com')
        self.logout()

        with self.app.app_context():
            camp = db.session.query(Campaign).filter_by(name='Main Campaign').one()
            camp_id = camp.id

        # Alice invites Bob to Main Campaign and creates standalone map inviting both Bob & Carol
        self.login('alice')
        self.client.post(f'/campaigns/{camp_id}/invite', data={'identifier': 'bob', 'player_name': 'BobCamp'})
        self.client.post(
            '/maps/create',
            data={'name': 'Island', 'pdf_file': self.make_pdf_upload('island.pdf')},
            follow_redirects=True,
        )
        with self.app.app_context():
            island = db.session.query(Map).filter_by(name='Island').one()
            island_id = island.id
            self.assertIsNone(island.campaign_id)
            self.assertEqual(len(island.locations), 0)

        self.client.post(f'/maps/{island_id}/invite', data={'identifier': 'bob', 'player_name': 'BobMap'})
        self.client.post(f'/maps/{island_id}/invite', data={'identifier': 'carol', 'player_name': 'CarolMap'})
        self.logout()

        # Bob accepts both Campaign and Map invites; Carol accepts Map invite
        self.login('bob')
        with self.app.app_context():
            bob = db.session.query(User).filter_by(username='bob').one()
            cm_bob = db.session.query(CampaignMembership).filter_by(campaign_id=camp_id, user_id=bob.id).one()
            mm_bob = db.session.query(MapMembership).filter_by(map_id=island_id, user_id=bob.id).one()
            cm_bob_id, mm_bob_id = cm_bob.id, mm_bob.id
        self.client.post(f'/invitations/campaign/{cm_bob_id}/respond', data={'action': 'accept'})
        self.client.post(f'/invitations/map/{mm_bob_id}/respond', data={'action': 'accept'})
        self.logout()

        self.login('carol')
        with self.app.app_context():
            carol = db.session.query(User).filter_by(username='carol').one()
            mm_carol = db.session.query(MapMembership).filter_by(map_id=island_id, user_id=carol.id).one()
            mm_carol_id = mm_carol.id
        self.client.post(f'/invitations/map/{mm_carol_id}/respond', data={'action': 'accept'})
        self.assertEqual(self.client.get(f'/campaigns/{camp_id}').status_code, 403)
        self.logout()

        # Alice attaches Island standalone map to Main Campaign
        self.login('alice')
        res = self.client.post(
            f'/maps/{island_id}/attach',
            data={'campaign_id': str(camp_id)},
            follow_redirects=True,
        )
        self.assertEqual(res.status_code, 200)

        with self.app.app_context():
            island = db.session.get(Map, island_id)
            self.assertEqual(island.campaign_id, camp_id)

            camp_members = db.session.query(CampaignMembership).filter_by(
                campaign_id=camp_id, status=STATUS_ACTIVE
            ).all()
            # Alice, Bob, Carol -> exactly 3 unique memberships
            self.assertEqual(len(camp_members), 3)
            self.assertEqual(len({m.user_id for m in camp_members}), 3)

            # Active members for map is also deduplicated (3 unique users)
            active_map_members = get_active_members_for_map(island)
            self.assertEqual(len(active_map_members), 3)
            self.assertEqual(len({m['user_id'] for m in active_map_members}), 3)
        self.logout()

        # Carol now has campaign access via merge
        self.login('carol')
        self.assertEqual(self.client.get(f'/campaigns/{camp_id}').status_code, 200)

    def test_invalid_pdf_upload_rejected(self):
        self.register('alice', 'alice@example.com')
        res = self.client.post(
            '/maps/create',
            data={
                'name': 'Bad Map',
                'pdf_file': (io.BytesIO(b'not a pdf'), 'fake.pdf'),
            },
            follow_redirects=True,
        )
        self.assertIn(b'valid PDF', res.data)


if __name__ == '__main__':
    unittest.main()
