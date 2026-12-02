import io
import os
import shutil
import tempfile
import unittest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from project import create_app
from project.database import Base, get_db, make_engine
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
)
from project.main.services import get_active_members_for_map, get_effective_map_role


class FastAPIMultiCampaignTestCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test.db")
        self.upload_dir = os.path.join(self.tmpdir, "uploads")

        self.engine = make_engine(f"sqlite:///{self.db_path}")
        self.TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=self.engine)
        Base.metadata.create_all(bind=self.engine)

        self.app = create_app(upload_folder=self.upload_dir)

        def override_get_db():
            db = self.TestingSessionLocal()
            try:
                yield db
            finally:
                db.close()

        self.app.dependency_overrides[get_db] = override_get_db
        self.client = TestClient(self.app)

    def tearDown(self):
        self.client.close()
        self.engine.dispose()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def register(self, username, email, password="password123"):
        return self.client.post(
            "/register",
            data={
                "username": username,
                "email": email,
                "password": password,
                "confirm_password": password,
            },
            follow_redirects=True,
        )

    def login(self, identifier, password="password123"):
        return self.client.post(
            "/login",
            data={"identifier": identifier, "password": password},
            follow_redirects=True,
        )

    def logout(self):
        return self.client.get("/logout", follow_redirects=True)

    def make_pdf_upload(self, filename="map.pdf"):
        return ("pdf_file", (filename, io.BytesIO(b"%PDF-1.4\n%test pdf\n%%EOF"), "application/pdf"))

    def test_jwt_cookie_and_oauth2_bearer_auth(self):
        # Unauthenticated browser request redirects to /login?next=...
        res = self.client.get("/dashboard", follow_redirects=False)
        self.assertEqual(res.status_code, 303)
        self.assertIn("/login?next=%2Fdashboard", res.headers["location"])

        # Unauthenticated API request returns 401
        res = self.client.get("/auth/me")
        self.assertEqual(res.status_code, 401)

        # Register sets HttpOnly JWT cookie
        res = self.register("alice", "alice@example.com")
        self.assertEqual(res.status_code, 200)
        self.assertIn("@alice", res.text)
        self.assertIn("access_token", self.client.cookies)

        # /auth/me works with JWT cookie
        res = self.client.get("/auth/me")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["username"], "alice")

        self.logout()
        self.assertNotIn("access_token", self.client.cookies)

        # OAuth2 Password Flow /auth/token works with username or email
        token_res = self.client.post(
            "/auth/token",
            data={"username": "alice@example.com", "password": "password123"},
        )
        self.assertEqual(token_res.status_code, 200)
        token_data = token_res.json()
        self.assertEqual(token_data["token_type"], "bearer")

        # Bearer token authenticates /auth/me without cookies
        me_res = self.client.get(
            "/auth/me",
            headers={"Authorization": f"Bearer {token_data['access_token']}"},
        )
        self.assertEqual(me_res.status_code, 200)
        self.assertEqual(me_res.json()["email"], "alice@example.com")

    def test_registration_uniqueness_and_login_by_username_or_email(self):
        res = self.register("alice", "alice@example.com")
        self.assertEqual(res.status_code, 200)
        self.assertIn("@alice", res.text)

        self.logout()
        res = self.register("ALICE", "alice2@example.com")
        self.assertEqual(res.status_code, 400)
        self.assertIn("already taken", res.text)

        res = self.register("alice2", "ALICE@example.com")
        self.assertEqual(res.status_code, 400)
        self.assertIn("already exists", res.text)

        res = self.login("alice@example.com")
        self.assertEqual(res.status_code, 200)
        self.assertIn("@alice", res.text)

        self.logout()
        res = self.login("alice")
        self.assertEqual(res.status_code, 200)
        self.assertIn("@alice", res.text)

    def test_dual_roles_inheritance_and_scoped_locations(self):
        self.register("alice", "alice@example.com")
        self.client.post("/campaigns/create", data={"name": "Camp A", "player_name": "GM Alice"})
        self.logout()

        self.register("bob", "bob@example.com")
        self.client.post("/campaigns/create", data={"name": "Camp B", "player_name": "GM Bob"})
        self.logout()

        self.register("carol", "carol@example.com")
        self.logout()

        with self.TestingSessionLocal() as db:
            camp_a = db.query(Campaign).filter_by(name="Camp A").one()
            camp_b = db.query(Campaign).filter_by(name="Camp B").one()
            camp_a_id, camp_b_id = camp_a.id, camp_b.id

        # Alice invites Bob to Camp A by email with non-unique player name "Shadow"
        self.login("alice")
        res = self.client.post(
            f"/campaigns/{camp_a_id}/invite",
            data={"identifier": "bob@example.com", "player_name": "Shadow", "role": "player"},
            follow_redirects=True,
        )
        self.assertIn("Invited bob", res.text)

        # Alice creates Map 1 in Camp A (starts with empty locations)
        res = self.client.post(
            f"/campaigns/{camp_a_id}/maps/create",
            data={"name": "Village A"},
            files=[self.make_pdf_upload("village_a.pdf")],
            follow_redirects=True,
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn("0 recorded location(s)", res.text)
        self.logout()

        # Bob accepts Camp A invite, invites Alice to Camp B using SAME non-unique player_name "Shadow"
        self.login("bob")
        with self.TestingSessionLocal() as db:
            bob = db.query(User).filter_by(username="bob").one()
            inv_a = db.query(CampaignMembership).filter_by(campaign_id=camp_a_id, user_id=bob.id).one()
            inv_a_id = inv_a.id
        self.client.post(f"/invitations/campaign/{inv_a_id}/respond", data={"action": "accept"})

        res = self.client.post(
            f"/campaigns/{camp_b_id}/invite",
            data={"identifier": "alice", "player_name": "Shadow", "role": "player"},
            follow_redirects=True,
        )
        self.assertIn("Invited alice", res.text)

        self.client.post(
            f"/campaigns/{camp_b_id}/maps/create",
            data={"name": "Dungeon B"},
            files=[self.make_pdf_upload("dungeon_b.pdf")],
            follow_redirects=True,
        )
        self.logout()

        # Alice accepts Camp B invite
        self.login("alice")
        with self.TestingSessionLocal() as db:
            alice = db.query(User).filter_by(username="alice").one()
            inv_b = db.query(CampaignMembership).filter_by(campaign_id=camp_b_id, user_id=alice.id).one()
            inv_b_id = inv_b.id
        self.client.post(f"/invitations/campaign/{inv_b_id}/respond", data={"action": "accept"})

        with self.TestingSessionLocal() as db:
            map1 = db.query(Map).filter_by(name="Village A").one()
            map2 = db.query(Map).filter_by(name="Dungeon B").one()
            alice = db.query(User).filter_by(username="alice").one()
            bob = db.query(User).filter_by(username="bob").one()
            carol = db.query(User).filter_by(username="carol").one()

            self.assertEqual(get_effective_map_role(db, alice.id, map1), ROLE_GAMEMASTER)
            self.assertEqual(get_effective_map_role(db, bob.id, map1), ROLE_PLAYER)
            self.assertEqual(get_effective_map_role(db, alice.id, map2), ROLE_PLAYER)
            self.assertEqual(get_effective_map_role(db, bob.id, map2), ROLE_GAMEMASTER)
            self.assertIsNone(get_effective_map_role(db, carol.id, map1))
            map1_id, map2_id = map1.id, map2.id

        # Alice (GM on Map 1) records V1 with secret notes
        res = self.client.post(
            f"/maps/{map1_id}/locations/V1/save",
            data={"name": "Tavern", "description": "Cozy inn", "notes": "Secret Dragon Lair"},
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn("Secret Dragon Lair", res.text)
        self.logout()

        # Bob (Player on Map 1) sees public fields, NOT secret notes, and cannot overwrite notes
        self.login("bob")
        self.assertEqual(self.client.get(f"/maps/{map1_id}").status_code, 200)
        pdf_res = self.client.get(f"/maps/{map1_id}/pdf")
        self.assertEqual(pdf_res.status_code, 200)
        self.assertTrue(pdf_res.content.startswith(b"%PDF-"))

        res = self.client.get(f"/maps/{map1_id}/locations/V1")
        self.assertIn("Cozy inn", res.text)
        self.assertNotIn("Secret Dragon Lair", res.text)

        res = self.client.post(
            f"/maps/{map1_id}/locations/V1/save",
            data={"name": "Tavern Updated", "description": "Busy inn", "notes": "Player overwrite attempt"},
        )
        self.assertEqual(res.status_code, 200)
        self.assertNotIn("Player overwrite attempt", res.text)

        # Bob (GM on Map 2) can create V1 independently on Map 2
        res = self.client.post(
            f"/maps/{map2_id}/locations/V1/save",
            data={"name": "Crypt Gate", "description": "Stone door", "notes": "Trap DC 15"},
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn("Trap DC 15", res.text)

        # Bob (Player in Camp A) cannot create maps in Camp A or invite players
        res = self.client.post(
            f"/campaigns/{camp_a_id}/maps/create",
            data={"name": "Unauthorized"},
            files=[self.make_pdf_upload()],
        )
        self.assertEqual(res.status_code, 403)
        res = self.client.post(f"/campaigns/{camp_a_id}/invite", data={"identifier": "carol"})
        self.assertEqual(res.status_code, 403)
        self.logout()

        with self.TestingSessionLocal() as db:
            loc1 = db.query(Location).filter_by(map_id=map1_id, location_id=1).one()
            loc2 = db.query(Location).filter_by(map_id=map2_id, location_id=1).one()
            self.assertEqual(loc1.name, "Tavern Updated")
            self.assertEqual(loc1.notes, "Secret Dragon Lair")
            self.assertEqual(loc2.name, "Crypt Gate")

        # Carol (non-member) gets 403 everywhere on Camp A / Map 1
        self.login("carol")
        self.assertEqual(self.client.get(f"/campaigns/{camp_a_id}").status_code, 403)
        self.assertEqual(self.client.get(f"/maps/{map1_id}").status_code, 403)
        self.assertEqual(self.client.get(f"/maps/{map1_id}/pdf").status_code, 403)
        self.assertEqual(self.client.get(f"/maps/{map1_id}/locations/V1").status_code, 403)

    def test_standalone_map_creation_and_attach_merges_unique_players(self):
        self.register("alice", "alice@example.com")
        self.client.post("/campaigns/create", data={"name": "Main Campaign"})
        self.logout()

        self.register("bob", "bob@example.com")
        self.logout()
        self.register("carol", "carol@example.com")
        self.logout()

        with self.TestingSessionLocal() as db:
            camp = db.query(Campaign).filter_by(name="Main Campaign").one()
            camp_id = camp.id

        # Alice invites Bob to Main Campaign and creates standalone map inviting Bob & Carol
        self.login("alice")
        self.client.post(f"/campaigns/{camp_id}/invite", data={"identifier": "bob", "player_name": "BobCamp"})
        self.client.post(
            "/maps/create",
            data={"name": "Island"},
            files=[self.make_pdf_upload("island.pdf")],
            follow_redirects=True,
        )
        with self.TestingSessionLocal() as db:
            island = db.query(Map).filter_by(name="Island").one()
            island_id = island.id
            self.assertIsNone(island.campaign_id)
            self.assertEqual(len(island.locations), 0)

        self.client.post(f"/maps/{island_id}/invite", data={"identifier": "bob", "player_name": "BobMap"})
        self.client.post(f"/maps/{island_id}/invite", data={"identifier": "carol", "player_name": "CarolMap"})
        self.logout()

        # Bob accepts both Campaign and Map invites; Carol accepts Map invite
        self.login("bob")
        with self.TestingSessionLocal() as db:
            bob = db.query(User).filter_by(username="bob").one()
            cm_bob = db.query(CampaignMembership).filter_by(campaign_id=camp_id, user_id=bob.id).one()
            mm_bob = db.query(MapMembership).filter_by(map_id=island_id, user_id=bob.id).one()
            cm_bob_id, mm_bob_id = cm_bob.id, mm_bob.id
        self.client.post(f"/invitations/campaign/{cm_bob_id}/respond", data={"action": "accept"})
        self.client.post(f"/invitations/map/{mm_bob_id}/respond", data={"action": "accept"})
        self.logout()

        self.login("carol")
        with self.TestingSessionLocal() as db:
            carol = db.query(User).filter_by(username="carol").one()
            mm_carol = db.query(MapMembership).filter_by(map_id=island_id, user_id=carol.id).one()
            mm_carol_id = mm_carol.id
        self.client.post(f"/invitations/map/{mm_carol_id}/respond", data={"action": "accept"})
        self.assertEqual(self.client.get(f"/campaigns/{camp_id}").status_code, 403)
        self.logout()

        # Alice attaches Island standalone map to Main Campaign
        self.login("alice")
        res = self.client.post(
            f"/maps/{island_id}/attach",
            data={"campaign_id": str(camp_id)},
            follow_redirects=True,
        )
        self.assertEqual(res.status_code, 200)

        with self.TestingSessionLocal() as db:
            island = db.get(Map, island_id)
            self.assertEqual(island.campaign_id, camp_id)

            camp_members = db.query(CampaignMembership).filter_by(
                campaign_id=camp_id, status=STATUS_ACTIVE
            ).all()
            self.assertEqual(len(camp_members), 3)
            self.assertEqual(len({m.user_id for m in camp_members}), 3)

            active_map_members = get_active_members_for_map(db, island)
            self.assertEqual(len(active_map_members), 3)
            self.assertEqual(len({m["user_id"] for m in active_map_members}), 3)
        self.logout()

        # Carol now has campaign access via merge
        self.login("carol")
        self.assertEqual(self.client.get(f"/campaigns/{camp_id}").status_code, 200)

    def test_invalid_pdf_upload_rejected(self):
        self.register("alice", "alice@example.com")
        res = self.client.post(
            "/maps/create",
            data={"name": "Bad Map"},
            files=[("pdf_file", ("fake.pdf", io.BytesIO(b"not a pdf"), "application/pdf"))],
            follow_redirects=True,
        )
        self.assertIn("valid PDF", res.text)


if __name__ == "__main__":
    unittest.main()
