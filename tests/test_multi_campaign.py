import asyncio
import io
import os
import shutil
import tempfile
import time
import unittest
from fastapi import WebSocketDisconnect
from unittest.mock import patch
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from project import create_app
from project.auth.rate_limit import auth_rate_limiter
from project.config import settings
from project.database import Base, get_db, make_engine, set_rls_user
from project.main.models import (
    User,
    Campaign,
    Map,
    Location,
    LocationSecret,
    CampaignMembership,
    MapMembership,
    ROLE_GAMEMASTER,
    ROLE_PLAYER,
    STATUS_ACTIVE,
)
from project.main.services import (
    get_active_members_for_map,
    get_effective_map_role,
    sanitize_rich_text,
)
from project.main.routes import MapPresenceManager, presence_manager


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

        auth_rate_limiter.clear_all()
        self.app.dependency_overrides[get_db] = override_get_db
        self.client = TestClient(self.app)

        def _attach_csrf(request):
            if request.method in ("POST", "PUT", "PATCH", "DELETE"):
                csrf = self.client.cookies.get(settings.CSRF_COOKIE_NAME)
                if csrf and "x-csrf-token" not in request.headers:
                    request.headers["x-csrf-token"] = csrf

        self.client.event_hooks["request"].append(_attach_csrf)

    def tearDown(self):
        auth_rate_limiter.clear_all()
        self.client.close()
        self.engine.dispose()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def register(self, username, email, password="password123"):
        if not self.client.cookies.get(settings.CSRF_COOKIE_NAME):
            self.client.get("/register")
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
        if not self.client.cookies.get(settings.CSRF_COOKIE_NAME):
            self.client.get("/login")
        return self.client.post(
            "/login",
            data={"identifier": identifier, "password": password},
            follow_redirects=True,
        )

    def logout(self):
        return self.client.post("/logout", follow_redirects=True)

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

    def test_map_lists_render_thumbnails_and_sort_lexicographically(self):
        self.register("alice", "alice@example.com")
        self.client.post("/campaigns/create", data={"name": "Sorting Campaign"})
        with self.TestingSessionLocal() as db:
            campaign_id = db.query(Campaign).filter_by(name="Sorting Campaign").one().id

        for name in ("Zulu Campaign Map", "Alpha Campaign Map"):
            self.client.post(
                f"/campaigns/{campaign_id}/maps/create",
                data={"name": name},
                files=[self.make_pdf_upload(f"{name}.pdf")],
            )
        for name in ("Zulu Standalone Map", "Alpha Standalone Map"):
            self.client.post(
                "/maps/create",
                data={"name": name},
                files=[self.make_pdf_upload(f"{name}.pdf")],
            )

        campaign_page = self.client.get(f"/campaigns/{campaign_id}")
        self.assertLess(
            campaign_page.text.index("Alpha Campaign Map"),
            campaign_page.text.index("Zulu Campaign Map"),
        )
        self.assertIn('class="map-thumbnail"', campaign_page.text)
        self.assertIn("/maps/", campaign_page.text)
        self.assertEqual(self.client.get("/static/js/map-thumbnails.js").status_code, 200)

        dashboard_page = self.client.get("/dashboard")
        self.assertLess(
            dashboard_page.text.index("Alpha Standalone Map"),
            dashboard_page.text.index("Zulu Standalone Map"),
        )
        self.assertIn('class="map-thumbnail"', dashboard_page.text)
        self.assertIn("Loading preview...", dashboard_page.text)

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

        with self.TestingSessionLocal() as db:
            map1_id = db.query(Map).filter_by(name="Village A").one().id
        self.assertNotIn("preparing this map", self.client.get(f"/maps/{map1_id}").text)
        self.assertEqual(self.client.get(f"/maps/{map1_id}/pdf").status_code, 200)
        self.assertEqual(self.client.get(f"/maps/{map1_id}/locations/1").status_code, 404)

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
        with self.TestingSessionLocal() as db:
            map2_id = db.query(Map).filter_by(name="Dungeon B").one().id
        self.assertEqual(
            self.client.post(
                f"/maps/{map2_id}/markers",
                json=[{"marker_id": 1, "x": 0.6, "y": 0.4}],
            ).status_code,
            200,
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

        # Existing location rows are retained and acquire coordinates on first placement.
        with self.TestingSessionLocal() as db:
            legacy_location = Location(
                map_id=map1_id,
                location_id=1,
                name="Old Tavern",
                description="Legacy public lore",
            )
            db.add(legacy_location)
            db.flush()
            db.add(LocationSecret(location_id=legacy_location.id, notes="Legacy secret"))
            db.commit()

        # Alice places markers and publishes Map 1 before recording location details.
        invalid_markers = self.client.post(
            f"/maps/{map1_id}/markers",
            json=[
                {"marker_id": 1, "x": 0.25, "y": 0.75},
                {"marker_id": 1, "x": 0.8, "y": 0.8},
            ],
        )
        self.assertEqual(invalid_markers.status_code, 422)
        invalid_coordinates = self.client.post(
            f"/maps/{map1_id}/markers",
            json=[{"marker_id": 1, "x": 1.1, "y": 0.75}],
        )
        self.assertEqual(invalid_coordinates.status_code, 422)
        marker_response = self.client.post(
            f"/maps/{map1_id}/markers",
            json=[{"marker_id": 1, "x": 0.25, "y": 0.75}],
        )
        self.assertEqual(marker_response.status_code, 200)
        first_marker = marker_response.json()["markers"][0]
        self.assertEqual(first_marker["marker_id"], 1)
        self.assertAlmostEqual(first_marker["x"], 0.25)

        # Marker IDs can be changed while preserving their position and location details.
        renumbered = self.client.post(
            f"/maps/{map1_id}/markers",
            json=[{"record_id": first_marker["record_id"], "marker_id": 7, "x": 0.25, "y": 0.75}],
        )
        self.assertEqual(renumbered.status_code, 200)
        self.assertEqual(renumbered.json()["markers"][0]["marker_id"], 7)
        res = self.client.post(
            f"/maps/{map1_id}/markers",
            json=[{"record_id": first_marker["record_id"], "marker_id": 1, "x": 0.25, "y": 0.75}],
        )
        self.assertEqual(res.status_code, 200)
        legacy_location = self.client.get(f"/maps/{map1_id}/locations/1")
        self.assertIn("Old Tavern", legacy_location.text)
        self.assertIn("Legacy public lore", legacy_location.text)
        self.assertIn("Legacy secret", legacy_location.text)

        # Alice edits the placed marker's details and secret notes.
        res = self.client.post(
            f"/maps/{map1_id}/locations/1/save",
            data={"name": "Tavern", "description": "Cozy inn", "notes": "Secret Dragon Lair"},
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn("Secret Dragon Lair", res.text)
        self.logout()

        # Bob (Player on Map 1) sees public fields, NOT secret notes, and cannot overwrite notes
        self.login("bob")
        self.assertEqual(self.client.get(f"/maps/{map1_id}").status_code, 200)
        self.assertEqual(
            self.client.post(
                f"/maps/{map1_id}/markers",
                json=[{"marker_id": 1, "x": 0.25, "y": 0.75}],
            ).status_code,
            403,
        )
        pdf_res = self.client.get(f"/maps/{map1_id}/pdf")
        self.assertEqual(pdf_res.status_code, 200)
        self.assertTrue(pdf_res.content.startswith(b"%PDF-"))

        res = self.client.get(f"/maps/{map1_id}/locations/1")
        self.assertIn("Cozy inn", res.text)
        self.assertNotIn("Secret Dragon Lair", res.text)

        res = self.client.post(
            f"/maps/{map1_id}/locations/1/save",
            data={"name": "Tavern Updated", "description": "Busy inn", "notes": "Player overwrite attempt"},
        )
        self.assertEqual(res.status_code, 200)
        self.assertNotIn("Player overwrite attempt", res.text)

        # Bob (GM on Map 2) can create location details for its placed marker.
        res = self.client.post(
            f"/maps/{map2_id}/locations/1/save",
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
            secret = db.query(LocationSecret).filter_by(location_id=loc1.id).one()
            self.assertEqual(secret.notes, "Secret Dragon Lair")
            self.assertEqual(loc2.name, "Crypt Gate")

        # Carol (non-member) gets 403 everywhere on Camp A / Map 1
        self.login("carol")
        self.assertEqual(self.client.get(f"/campaigns/{camp_a_id}").status_code, 403)
        self.assertEqual(self.client.get(f"/maps/{map1_id}").status_code, 403)
        self.assertEqual(self.client.get(f"/maps/{map1_id}/pdf").status_code, 403)
        self.assertEqual(self.client.get(f"/maps/{map1_id}/locations/1").status_code, 403)

    def test_campaign_invites_are_players_and_ownership_can_be_transferred(self):
        self.register("alice", "alice@example.com")
        self.client.post("/campaigns/create", data={"name": "Ownership Campaign"})
        self.logout()

        self.register("bob", "bob@example.com")
        self.logout()

        with self.TestingSessionLocal() as db:
            campaign = db.query(Campaign).filter_by(name="Ownership Campaign").one()
            campaign_id = campaign.id

        self.login("alice")
        campaign_page = self.client.get(f"/campaigns/{campaign_id}")
        self.assertNotIn('id="invite-role"', campaign_page.text)

        invite_response = self.client.post(
            f"/campaigns/{campaign_id}/invite",
            data={"identifier": "bob", "role": ROLE_GAMEMASTER},
            follow_redirects=True,
        )
        self.assertIn("Invited bob", invite_response.text)

        with self.TestingSessionLocal() as db:
            bob = db.query(User).filter_by(username="bob").one()
            invitation = db.query(CampaignMembership).filter_by(
                campaign_id=campaign_id,
                user_id=bob.id,
            ).one()
            self.assertEqual(invitation.role, ROLE_PLAYER)
            invitation_id = invitation.id

        self.logout()
        self.login("bob")
        self.client.post(
            f"/invitations/campaign/{invitation_id}/respond",
            data={"action": "accept"},
        )
        self.logout()

        self.login("alice")
        campaign_page = self.client.get(f"/campaigns/{campaign_id}")
        self.assertIn("Are you sure you want to transfer campaign ownership?", campaign_page.text)

        with self.TestingSessionLocal() as db:
            bob = db.query(User).filter_by(username="bob").one()
            bob_membership = db.query(CampaignMembership).filter_by(
                campaign_id=campaign_id,
                user_id=bob.id,
            ).one()
            bob_membership_id = bob_membership.id

        response = self.client.post(
            f"/campaigns/{campaign_id}/members/{bob_membership_id}/transfer-ownership",
            follow_redirects=True,
        )
        self.assertIn("You are now a player", response.text)

        with self.TestingSessionLocal() as db:
            memberships = db.query(CampaignMembership).filter_by(
                campaign_id=campaign_id,
                status=STATUS_ACTIVE,
            ).all()
            roles_by_user = {membership.user.username: membership.role for membership in memberships}
            self.assertEqual(roles_by_user, {"alice": ROLE_PLAYER, "bob": ROLE_GAMEMASTER})
            self.assertEqual(
                sum(membership.role == ROLE_GAMEMASTER for membership in memberships),
                1,
            )

        self.assertEqual(
            self.client.post(f"/campaigns/{campaign_id}/invite", data={"identifier": "alice"}).status_code,
            403,
        )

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

    def test_per_location_general_notes_are_sanitized_and_permission_checked(self):
        self.register("alice", "alice@example.com")
        self.client.post("/campaigns/create", data={"name": "Notes Campaign"})
        with self.TestingSessionLocal() as db:
            campaign_id = db.query(Campaign).filter_by(name="Notes Campaign").one().id

        svg = (
            b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)">'
            b'<script>alert(1)</script><foreignObject>unsafe</foreignObject>'
            b'<rect width="10" height="10" onclick="alert(1)" fill="red"/></svg>'
        )
        response = self.client.post(
            f"/campaigns/{campaign_id}/maps/create",
            data={"name": "SVG Map"},
            files=[("pdf_file", ("map.svg", io.BytesIO(svg), "image/svg+xml"))],
        )
        self.assertEqual(response.status_code, 200)
        with self.TestingSessionLocal() as db:
            map_obj = db.query(Map).filter_by(name="SVG Map").one()
            map_id = map_obj.id

        self.client.post(
            f"/maps/{map_id}/markers/save",
            json={"markers": [{"location_id": 1, "x_pct": 12, "y_pct": 24, "name": "Town"}]},
        )
        description_response = self.client.post(
            f"/maps/{map_id}/locations/1/save",
            data={
                "name": "Town",
                "description": '<p>Public <strong>details</strong></p><script>alert(1)</script>',
            },
        )
        self.assertEqual(description_response.status_code, 200)
        self.assertIn("<p>Public <strong>details</strong></p>", description_response.text)
        self.assertNotIn("<script", description_response.text)
        asset_response = self.client.get(f"/maps/{map_id}/pdf")
        self.assertEqual(asset_response.status_code, 200)
        self.assertEqual(asset_response.headers["content-type"], "image/svg+xml")
        self.assertIn("sandbox", asset_response.headers["content-security-policy"])
        self.assertNotIn(b"<script", asset_response.content.lower())
        self.assertNotIn(b"foreignObject", asset_response.content)
        self.assertNotIn(b"onload", asset_response.content)
        self.assertNotIn(b"onclick", asset_response.content)

        submitted_html = (
            '<p>Quest <strong onclick="alert(1)">objective</strong></p>'
            '<ul><li><label><input type="checkbox" checked onfocus="alert(1)"> Done</label></li></ul>'
            '<script>alert(1)</script><img src=x onerror="alert(1)">'
        )
        saved_notes = self.client.post(
            f"/maps/{map_id}/locations/1/notes",
            data={"general_notes": submitted_html},
        )
        self.assertEqual(saved_notes.status_code, 200)
        self.assertIn("<strong>objective</strong>", saved_notes.text)
        self.assertIn('<input type="checkbox" checked>', saved_notes.text)
        self.assertNotIn("<script", saved_notes.text)
        self.assertNotIn("onclick", saved_notes.text)
        self.assertNotIn("onfocus", saved_notes.text)
        self.assertEqual(
            sanitize_rich_text('<p>ok</p><a href="javascript:alert(1)">link</a>'),
            '<p>ok</p>link',
        )

        self.logout()
        self.register("bob", "bob@example.com")
        self.logout()
        self.login("alice")
        self.client.post(f"/campaigns/{campaign_id}/invite", data={"identifier": "bob"})
        with self.TestingSessionLocal() as db:
            bob = db.query(User).filter_by(username="bob").one()
            invite = db.query(CampaignMembership).filter_by(
                campaign_id=campaign_id,
                user_id=bob.id,
            ).one()
            invite_id = invite.id
        self.logout()
        self.login("bob")
        self.client.post(f"/invitations/campaign/{invite_id}/respond", data={"action": "accept"})
        player_save = self.client.post(
            f"/maps/{map_id}/locations/1/notes",
            data={"general_notes": "<p>Player entry</p>"},
        )
        self.assertEqual(player_save.status_code, 200)
        self.logout()

        self.login("alice")
        self.client.post(f"/campaigns/{campaign_id}/settings/player-pins")
        gm_save = self.client.post(
            f"/maps/{map_id}/locations/1/notes",
            data={"general_notes": "<p>GM can still edit</p>"},
        )
        self.assertEqual(gm_save.status_code, 200)
        self.logout()
        self.login("bob")
        denied_save = self.client.post(
            f"/maps/{map_id}/locations/1/notes",
            data={"general_notes": "<p>Denied</p>"},
        )
        self.assertEqual(denied_save.status_code, 403)

    def test_dashboard_cards_show_active_and_invited_members(self):
        self.register("alice", "alice@example.com")
        self.client.post("/campaigns/create", data={"name": "Roster Campaign"})
        self.client.post(
            "/maps/create",
            data={"name": "Roster Map"},
            files=[("pdf_file", ("map.png", io.BytesIO(b"\x89PNG\r\n\x1a\nimage"), "image/png"))],
        )
        with self.TestingSessionLocal() as db:
            campaign_id = db.query(Campaign).filter_by(name="Roster Campaign").one().id
            map_id = db.query(Map).filter_by(name="Roster Map").one().id

        self.logout()
        self.register("bob", "bob@example.com")
        self.logout()
        self.login("alice")
        self.client.post(f"/campaigns/{campaign_id}/invite", data={"identifier": "bob"})
        self.client.post(f"/maps/{map_id}/invite", data={"identifier": "bob"})

        dashboard = self.client.get("/dashboard")
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn("Roster Campaign", dashboard.text)
        self.assertIn("Roster Map", dashboard.text)
        self.assertIn("bob (@bob) (invited)", dashboard.text)
        self.assertIn("data-asset-type=\"png\"", dashboard.text)

        image_response = self.client.get(f"/maps/{map_id}/pdf")
        self.assertEqual(image_response.status_code, 200)
        self.assertTrue(image_response.headers["content-type"].startswith("image/png"))

    def test_ordinal_markers_save_delete_reindex_and_player_toggle(self):
        self.register("alice", "alice@example.com")
        self.client.post("/campaigns/create", data={"name": "Pin Camp"})
        self.logout()

        self.register("bob", "bob@example.com")
        self.logout()

        with self.TestingSessionLocal() as db:
            camp = db.query(Campaign).filter_by(name="Pin Camp").one()
            camp_id = camp.id

        self.login("alice")
        self.client.post(f"/campaigns/{camp_id}/invite", data={"identifier": "bob"})
        self.client.post(
            f"/campaigns/{camp_id}/maps/create",
            data={"name": "Pin Map"},
            files=[self.make_pdf_upload("pin.pdf")],
        )
        with self.TestingSessionLocal() as db:
            m = db.query(Map).filter_by(name="Pin Map").one()
            map_id = m.id
            bob = db.query(User).filter_by(username="bob").one()
            cm = db.query(CampaignMembership).filter_by(campaign_id=camp_id, user_id=bob.id).one()
            cm_id = cm.id
        self.logout()

        # Bob accepts invite and can view map, load PDF, and add markers even with 0 GM markers
        self.login("bob")
        self.client.post(f"/invitations/campaign/{cm_id}/respond", data={"action": "accept"})
        res = self.client.get(f"/maps/{map_id}")
        self.assertEqual(res.status_code, 200)
        self.assertNotIn("The Game Master is preparing this map.", res.text)
        self.assertEqual(self.client.get(f"/maps/{map_id}/pdf").status_code, 200)
        player_save = self.client.post(
            f"/maps/{map_id}/markers/save",
            json={"markers": [{"location_id": 1, "x_pct": 15.0, "y_pct": 25.0, "name": "Campfire"}]},
        )
        self.assertEqual(player_save.status_code, 200)
        self.assertEqual(self.client.get(f"/maps/{map_id}/locations/1").status_code, 200)
        self.assertEqual(self.client.delete(f"/maps/{map_id}/locations/1").status_code, 200)
        self.logout()

        # Alice places 3 ordinal markers
        self.login("alice")
        res = self.client.post(
            f"/maps/{map_id}/markers/save",
            json={
                "markers": [
                    {"location_id": 1, "x_pct": 10.0, "y_pct": 20.0, "name": "Gate"},
                    {"location_id": 2, "x_pct": 30.0, "y_pct": 40.0, "name": "Market"},
                    {"location_id": 3, "x_pct": 50.0, "y_pct": 60.0, "name": "Keep"},
                ]
            },
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.json()["markers"]), 3)
        get_loc = self.client.get(f"/maps/{map_id}/locations/2")
        self.assertEqual(get_loc.status_code, 200)
        self.assertIn("Market", get_loc.text)
        save_loc = self.client.post(
            f"/maps/{map_id}/locations/2/save",
            data={"name": "Market", "description": "Busy square"},
        )
        self.assertEqual(save_loc.status_code, 200)
        self.assertIn("Busy square", save_loc.text)
        self.logout()

        # Bob deletes marker #2 -> #3 re-indexes to #2
        self.login("bob")
        del_res = self.client.delete(f"/maps/{map_id}/locations/2")
        self.assertEqual(del_res.status_code, 200)
        markers = del_res.json()["markers"]
        self.assertEqual([(m["location_id"], m["name"]) for m in markers], [(1, "Gate"), (2, "Keep")])
        self.assertEqual(
            [(m["location_id"], m["name"]) for m in self.client.get(f"/maps/{map_id}/markers").json()["markers"]],
            [(1, "Gate"), (2, "Keep")],
        )
        # Default-named markers ("Location 3") also update their name to "Location 2" while preserving description
        save_default = self.client.post(
            f"/maps/{map_id}/markers/save",
            json={
                "markers": [
                    {"location_id": 3, "x_pct": 70.0, "y_pct": 80.0, "name": "Location 3", "description": "Watchtower"}
                ]
            },
        )
        self.assertEqual(save_default.status_code, 200)
        del_mid = self.client.delete(f"/maps/{map_id}/locations/2")
        self.assertEqual(del_mid.status_code, 200)
        self.assertEqual(
            [(m["location_id"], m["name"], m["description"]) for m in del_mid.json()["markers"]],
            [(1, "Gate", ""), (2, "Location 2", "Watchtower")],
        )
        with self.TestingSessionLocal() as db:
            locations = (
                db.query(Location)
                .filter_by(map_id=map_id)
                .order_by(Location.location_id.asc())
                .all()
            )
            self.assertEqual(
                [(location.location_id, location.name) for location in locations],
                [(1, "Gate"), (2, "Location 2")],
            )
        self.logout()

        # A campaign-wide disable blocks pin edits across all of its maps.
        self.login("alice")
        res = self.client.post(f"/campaigns/{camp_id}/settings/player-pins")
        self.assertEqual(res.status_code, 200)
        self.logout()

        self.login("bob")
        self.assertEqual(self.client.post(f"/campaigns/{camp_id}/settings/player-pins").status_code, 403)
        self.assertEqual(
            self.client.post(
                f"/maps/{map_id}/markers/save",
                json={"markers": [{"location_id": 3, "x_pct": 70.0, "y_pct": 80.0}]},
            ).status_code,
            403,
        )
        self.assertEqual(self.client.delete(f"/maps/{map_id}/locations/1").status_code, 403)
        self.assertEqual(
            self.client.post(f"/maps/{map_id}/locations/1/save", data={"name": "Changed"}).status_code,
            403,
        )
        self.logout()

        # Re-enable the campaign; the per-map setting can still disable this map.
        self.login("alice")
        self.client.post(f"/campaigns/{camp_id}/settings/player-pins")
        self.client.post(f"/maps/{map_id}/settings/player-pins")
        self.logout()

        self.login("bob")
        self.assertEqual(
            self.client.post(
                f"/maps/{map_id}/markers/save",
                json={"markers": [{"location_id": 3, "x_pct": 70.0, "y_pct": 80.0}]},
            ).status_code,
            403,
        )
        self.assertEqual(self.client.delete(f"/maps/{map_id}/locations/1").status_code, 403)

    def test_delete_map_and_campaign_and_remove_standalone_player(self):
        self.register("alice", "alice@example.com")
        self.client.post("/maps/create", data={"name": "Solo Map"}, files=[self.make_pdf_upload("solo.pdf")])
        self.logout()

        self.register("bob", "bob@example.com")
        self.logout()

        with self.TestingSessionLocal() as db:
            solo = db.query(Map).filter_by(name="Solo Map").one()
            solo_id = solo.id
            solo_pdf = os.path.join(self.upload_dir, solo.pdf_filename)
            self.assertTrue(os.path.exists(solo_pdf))

        self.login("alice")
        solo_page = self.client.get(f"/maps/{solo_id}")
        self.assertEqual(solo_page.status_code, 200)
        self.assertNotIn('<option value="gamemaster">', solo_page.text)
        self.client.post(f"/maps/{solo_id}/invite", data={"identifier": "bob", "role": "gamemaster"})
        self.logout()

        self.login("bob")
        with self.TestingSessionLocal() as db:
            bob = db.query(User).filter_by(username="bob").one()
            mm = db.query(MapMembership).filter_by(map_id=solo_id, user_id=bob.id).one()
            self.assertEqual(mm.role, ROLE_PLAYER)
            mm_id = mm.id
        self.client.post(f"/invitations/map/{mm_id}/respond", data={"action": "accept"})
        # Player cannot delete map
        self.assertEqual(self.client.post(f"/maps/{solo_id}/delete").status_code, 403)
        self.logout()

        # Alice removes Bob from standalone map, then deletes the map
        self.login("alice")
        self.client.post(f"/maps/{solo_id}/members/{mm_id}/remove")
        self.logout()

        self.login("bob")
        self.assertEqual(self.client.get(f"/maps/{solo_id}").status_code, 403)
        self.logout()

        # Deleting a campaign removes every GM/player membership for the campaign and its maps
        self.register("charlie", "charlie@example.com")
        self.logout()
        self.login("alice")
        self.client.post("/campaigns/create", data={"name": "Doomed Campaign"})
        with self.TestingSessionLocal() as db:
            doomed_camp = db.query(Campaign).filter_by(name="Doomed Campaign").one()
            doomed_camp_id = doomed_camp.id
        self.client.post(f"/campaigns/{doomed_camp_id}/invite", data={"identifier": "bob"})
        self.client.post(f"/campaigns/{doomed_camp_id}/invite", data={"identifier": "charlie"})
        self.client.post(
            f"/campaigns/{doomed_camp_id}/maps/create",
            data={"name": "Doomed Map"},
            files=[self.make_pdf_upload("doomed.pdf")],
        )
        with self.TestingSessionLocal() as db:
            doomed_map_id = db.query(Map).filter_by(name="Doomed Map").one().id
        self.logout()

        self.login("bob")
        with self.TestingSessionLocal() as db:
            bob_id = db.query(User).filter_by(username="bob").one().id
            bob_cm_id = db.query(CampaignMembership).filter_by(campaign_id=doomed_camp_id, user_id=bob_id).one().id
        self.client.post(f"/invitations/campaign/{bob_cm_id}/respond", data={"action": "accept"})
        self.logout()

        self.login("alice")
        del_camp_res = self.client.post(f"/campaigns/{doomed_camp_id}/delete", follow_redirects=True)
        self.assertEqual(del_camp_res.status_code, 200)
        self.assertIn("Doomed Campaign", del_camp_res.text)
        self.logout()

        with self.TestingSessionLocal() as db:
            self.assertIsNone(db.get(Campaign, doomed_camp_id))
            self.assertIsNone(db.get(Map, doomed_map_id))
            self.assertEqual(
                db.query(CampaignMembership).filter_by(campaign_id=doomed_camp_id).count(),
                0,
            )
            self.assertEqual(
                db.query(MapMembership).filter_by(map_id=doomed_map_id).count(),
                0,
            )

        for username in ("alice", "bob", "charlie"):
            self.login(username)
            dash = self.client.get("/dashboard")
            self.assertEqual(dash.status_code, 200)
            self.assertNotIn("Doomed Campaign", dash.text)
            self.assertNotIn("Doomed Map", dash.text)
            self.logout()

        self.login("alice")
        res = self.client.post(f"/maps/{solo_id}/delete", follow_redirects=True)
        self.assertEqual(res.status_code, 200)
        self.assertFalse(os.path.exists(solo_pdf))

        # Create campaign + map and delete campaign
        self.client.post("/campaigns/create", data={"name": "Temp Camp"})
        with self.TestingSessionLocal() as db:
            camp_id = db.query(Campaign).filter_by(name="Temp Camp").one().id
        self.client.post(
            f"/campaigns/{camp_id}/maps/create",
            data={"name": "Temp Map"},
            files=[self.make_pdf_upload("temp.pdf")],
        )
        with self.TestingSessionLocal() as db:
            temp_pdf = os.path.join(self.upload_dir, db.query(Map).filter_by(name="Temp Map").one().pdf_filename)
            self.assertTrue(os.path.exists(temp_pdf))
        res = self.client.post(f"/campaigns/{camp_id}/delete", follow_redirects=True)
        self.assertEqual(res.status_code, 200)
        self.assertFalse(os.path.exists(temp_pdf))

    def test_websocket_online_presence(self):
        self.register("alice", "alice@example.com")
        self.client.post("/maps/create", data={"name": "WS Map"}, files=[self.make_pdf_upload("ws.pdf")])
        with self.TestingSessionLocal() as db:
            map_id = db.query(Map).filter_by(name="WS Map").one().id
            user_id = db.query(User).filter_by(username="alice").one().id

        with patch("project.auth.dependencies.set_rls_user", wraps=set_rls_user) as set_user_context:
            with self.client.websocket_connect(f"/ws/maps/{map_id}") as ws:
                msg = ws.receive_json()
                self.assertEqual(msg["type"], "presence")
                self.assertEqual(len(msg["users"]), 1)
                self.assertEqual(msg["users"][0]["player_name"], "alice")
                self.assertEqual(msg["users"][0]["role"], "gamemaster")

        set_user_context.assert_called_once()
        self.assertEqual(set_user_context.call_args.args[1], user_id)

    def test_websocket_heartbeat_ping_pong(self):
        self.register("heartbeat", "heartbeat@example.com")
        self.client.post("/maps/create", data={"name": "Heartbeat Map"}, files=[self.make_pdf_upload("heartbeat.pdf")])
        with self.TestingSessionLocal() as db:
            map_id = db.query(Map).filter_by(name="Heartbeat Map").one().id

        with patch("project.main.routes.PRESENCE_HEARTBEAT_INTERVAL_SECONDS", 0.01):
            with patch("project.main.routes.PRESENCE_HEARTBEAT_TIMEOUT_SECONDS", 0.05):
                with self.client.websocket_connect(f"/ws/maps/{map_id}") as ws:
                    presence = ws.receive_json()
                    self.assertEqual(presence["type"], "presence")
                    ping = ws.receive_json()
                    while ping["type"] != "ping":
                        self.assertEqual(ping["type"], "presence")
                        ping = ws.receive_json()
                    self.assertEqual(ping["type"], "ping")
                    ws.send_json({"type": "pong", "seq": ping["seq"]})

                    next_ping = ws.receive_json()
                    self.assertEqual(next_ping["type"], "ping")
                    self.assertGreater(next_ping["seq"], ping["seq"])

    def test_websocket_heartbeat_timeout_removes_presence(self):
        self.register("timeout", "timeout@example.com")
        self.client.post("/maps/create", data={"name": "Timeout Map"}, files=[self.make_pdf_upload("timeout.pdf")])
        with self.TestingSessionLocal() as db:
            map_id = db.query(Map).filter_by(name="Timeout Map").one().id

        with patch("project.main.routes.PRESENCE_HEARTBEAT_INTERVAL_SECONDS", 0.01):
            with patch("project.main.routes.PRESENCE_HEARTBEAT_TIMEOUT_SECONDS", 0.01):
                with self.client.websocket_connect(f"/ws/maps/{map_id}") as ws:
                    ws.receive_json()
                    ping = ws.receive_json()
                    while ping["type"] != "ping":
                        self.assertEqual(ping["type"], "presence")
                        ping = ws.receive_json()
                    self.assertEqual(ping["type"], "ping")
                    with self.assertRaises(WebSocketDisconnect) as exc:
                        ws.receive_json()
                    self.assertEqual(exc.exception.code, 1001)

        for _ in range(100):
            if map_id not in presence_manager.active:
                break
            time.sleep(0.01)
        self.assertNotIn(map_id, presence_manager.active)

    def test_websocket_duplicate_connections_and_final_disconnect(self):
        self.register("tabs", "tabs@example.com")
        self.client.post("/maps/create", data={"name": "Tabs Map"}, files=[self.make_pdf_upload("tabs.pdf")])
        with self.TestingSessionLocal() as db:
            map_id = db.query(Map).filter_by(name="Tabs Map").one().id

        with self.client.websocket_connect(f"/ws/maps/{map_id}") as first_ws:
            first_presence = first_ws.receive_json()
            self.assertEqual(len(first_presence["users"]), 1)
            with self.client.websocket_connect(f"/ws/maps/{map_id}") as second_ws:
                second_presence = second_ws.receive_json()
                self.assertEqual(len(second_presence["users"]), 1)

                first_ws.close()
                remaining_presence = second_ws.receive_json()
                self.assertEqual(len(remaining_presence["users"]), 1)
                second_ws.close()

        for _ in range(100):
            if map_id not in presence_manager.active:
                break
            time.sleep(0.01)
        self.assertNotIn(map_id, presence_manager.active)

    def test_presence_broadcast_removes_failed_connection_and_updates_survivors(self):
        class FakeWebSocket:
            def __init__(self, fail=False):
                self.fail = fail
                self.sent = []

            async def send_json(self, payload):
                if self.fail:
                    raise RuntimeError("connection failed")
                self.sent.append(payload)

        manager = MapPresenceManager()
        map_id = 42
        survivor = FakeWebSocket()
        failed = FakeWebSocket(fail=True)
        manager.active[map_id] = {
            survivor: {"user_id": 1, "player_name": "Survivor", "role": ROLE_GAMEMASTER},
            failed: {"user_id": 2, "player_name": "Failed", "role": ROLE_PLAYER},
        }

        asyncio.run(manager.broadcast(map_id))

        self.assertNotIn(failed, manager.active[map_id])
        self.assertEqual(len(survivor.sent), 2)
        self.assertEqual(len(survivor.sent[-1]["users"]), 1)
        self.assertEqual(survivor.sent[-1]["users"][0]["player_name"], "Survivor")


if __name__ == "__main__":
    unittest.main()
