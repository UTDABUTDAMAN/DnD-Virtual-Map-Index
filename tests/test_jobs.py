from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from project import create_app
from project.database import Base, get_db, make_engine
from project.jobs import prune_expired_revoked_tokens
from project.main.models import RevokedToken, User


def _make_test_session_factory(tmp_path: Path):
    db_path = tmp_path / "test_jobs.db"
    engine = make_engine(f"sqlite:///{db_path}")
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    return engine, TestingSessionLocal


def test_prune_expired_revoked_tokens_deletes_only_expired_rows(tmp_path: Path):
    engine, TestingSessionLocal = _make_test_session_factory(tmp_path)
    now = datetime.now(timezone.utc)

    try:
        with TestingSessionLocal() as db:
            user = User(username="jobuser", email="jobuser@example.com")
            user.set_password("password123")
            db.add(user)
            db.flush()

            db.add(
                RevokedToken(
                    jti="expired-jti",
                    user_id=user.id,
                    expires_at=now - timedelta(minutes=5),
                )
            )
            db.add(
                RevokedToken(
                    jti="active-jti",
                    user_id=user.id,
                    expires_at=now + timedelta(minutes=30),
                )
            )
            db.commit()

            removed = prune_expired_revoked_tokens(db, now=now)
            assert removed == 1
            assert db.get(RevokedToken, "expired-jti") is None
            assert db.get(RevokedToken, "active-jti") is not None
    finally:
        engine.dispose()


def test_app_lifespan_starts_and_runs_revoked_token_cleanup(tmp_path: Path):
    engine, TestingSessionLocal = _make_test_session_factory(tmp_path)
    now = datetime.now(timezone.utc)

    try:
        with TestingSessionLocal() as db:
            user = User(username="lifespanuser", email="lifespan@example.com")
            user.set_password("password123")
            db.add(user)
            db.flush()
            db.add(
                RevokedToken(
                    jti="startup-expired-jti",
                    user_id=user.id,
                    expires_at=now - timedelta(minutes=1),
                )
            )
            db.commit()

        app = create_app(upload_folder=str(tmp_path / "uploads"))

        def override_get_db():
            db = TestingSessionLocal()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = override_get_db
        with TestClient(app) as client:
            assert len(app.state.periodic_jobs) == 1
            res = client.get("/login")
            assert res.status_code == 200

        with TestingSessionLocal() as db:
            assert db.get(RevokedToken, "startup-expired-jti") is None

        app.dependency_overrides.clear()
    finally:
        engine.dispose()
