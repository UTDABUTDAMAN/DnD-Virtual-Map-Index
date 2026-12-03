from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from project.config import settings


class Base(DeclarativeBase):
    pass


class AppSession(Session):
    pass


@event.listens_for(AppSession, "after_begin")
def apply_postgresql_request_context(session, transaction, connection):
    if connection.dialect.name != "postgresql":
        return

    connection.exec_driver_sql("SET LOCAL ROLE dnd_map_app_runtime")
    connection.execute(
        text(
            "SELECT set_config('app.user_id', :user_id, true), "
            "set_config('app.auth_mode', :auth_mode, true)"
        ),
        {
            "user_id": str(session.info.get("app_user_id") or ""),
            "auth_mode": session.info.get("app_auth_mode") or "",
        },
    )


def _set_local_context(db: Session, key: str, value: str) -> None:
    db.info[key] = value
    if db.in_transaction() and db.get_bind().dialect.name == "postgresql":
        setting = "app.user_id" if key == "app_user_id" else "app.auth_mode"
        db.execute(text("SELECT set_config(:setting, :value, true)"), {"setting": setting, "value": value})


def set_rls_user(db: Session, user_id: int) -> None:
    _set_local_context(db, "app_user_id", str(user_id))


def set_rls_auth_mode(db: Session, mode: str | None) -> None:
    _set_local_context(db, "app_auth_mode", mode or "")


def make_engine(database_url: str):
    if database_url.startswith("sqlite"):
        connect_args = {"check_same_thread": False}
    elif database_url.startswith("postgresql"):
        connect_args = {"options": "-c role=dnd_map_app_runtime"}
    else:
        connect_args = {}
    return create_engine(database_url, connect_args=connect_args)


engine = make_engine(settings.DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, class_=AppSession)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
