from datetime import datetime, timezone
from typing import Optional
from sqlalchemy import Boolean, Float, Integer, String, Text, DateTime, ForeignKey, UniqueConstraint, Float
from sqlalchemy.orm import Mapped, mapped_column, relationship
from werkzeug.security import generate_password_hash, check_password_hash
from project.database import Base

ROLE_GAMEMASTER = 'gamemaster'
ROLE_PLAYER = 'player'
VALID_ROLES = (ROLE_GAMEMASTER, ROLE_PLAYER)

STATUS_INVITED = 'invited'
STATUS_ACTIVE = 'active'
STATUS_DECLINED = 'declined'
VALID_STATUSES = (STATUS_INVITED, STATUS_ACTIVE, STATUS_DECLINED)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = 'user'

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default='1')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    campaign_memberships: Mapped[list['CampaignMembership']] = relationship(
        back_populates='user',
        foreign_keys='CampaignMembership.user_id',
        cascade='all, delete-orphan',
    )
    map_memberships: Mapped[list['MapMembership']] = relationship(
        back_populates='user',
        foreign_keys='MapMembership.user_id',
        cascade='all, delete-orphan',
    )

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    def __repr__(self) -> str:
        return f"<User {self.username}>"


class RevokedToken(Base):
    __tablename__ = 'revoked_token'

    jti: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('user.id', ondelete='CASCADE'), nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Campaign(Base):
    __tablename__ = 'campaign'

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    allow_player_pins: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default='1')
    created_by_id: Mapped[int] = mapped_column(ForeignKey('user.id'), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    created_by: Mapped['User'] = relationship(foreign_keys=[created_by_id])
    maps: Mapped[list['Map']] = relationship(back_populates='campaign')
    memberships: Mapped[list['CampaignMembership']] = relationship(
        back_populates='campaign',
        cascade='all, delete-orphan',
    )

    def __repr__(self) -> str:
        return f"<Campaign {self.name}>"


class Map(Base):
    __tablename__ = 'map'

    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[Optional[int]] = mapped_column(ForeignKey('campaign.id'), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    pdf_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    markers_configured: Mapped[bool] = mapped_column(default=False, nullable=False)
    allow_player_pins: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default='1')
    created_by_id: Mapped[int] = mapped_column(ForeignKey('user.id'), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    campaign: Mapped[Optional['Campaign']] = relationship(back_populates='maps')
    created_by: Mapped['User'] = relationship(foreign_keys=[created_by_id])
    locations: Mapped[list['Location']] = relationship(
        back_populates='map',
        cascade='all, delete-orphan',
    )
    memberships: Mapped[list['MapMembership']] = relationship(
        back_populates='map',
        cascade='all, delete-orphan',
    )

    def __repr__(self) -> str:
        return f"<Map {self.name}>"


class Location(Base):
    __tablename__ = 'location'
    __table_args__ = (
        UniqueConstraint('map_id', 'location_id', name='uq_location_map_marker'),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    map_id: Mapped[int] = mapped_column(ForeignKey('map.id'), nullable=False, index=True)
    location_id: Mapped[int] = mapped_column(nullable=False)
    x_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    y_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    x: Mapped[Optional[float]] = mapped_column(Float)
    y: Mapped[Optional[float]] = mapped_column(Float)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    general_notes: Mapped[Optional[str]] = mapped_column(Text)

    map: Mapped['Map'] = relationship(back_populates='locations')
    secret: Mapped[Optional['LocationSecret']] = relationship(
        back_populates='location',
        cascade='all, delete-orphan',
        uselist=False,
    )

    def __repr__(self) -> str:
        return f"<Location {self.name} (map={self.map_id})>"


class LocationSecret(Base):
    __tablename__ = 'location_secret'

    location_id: Mapped[int] = mapped_column(ForeignKey('location.id'), primary_key=True)
    notes: Mapped[str] = mapped_column(Text, nullable=False)

    location: Mapped['Location'] = relationship(back_populates='secret')


class CampaignMembership(Base):
    __tablename__ = 'campaign_membership'
    __table_args__ = (
        UniqueConstraint('campaign_id', 'user_id', name='uq_campaign_user'),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey('campaign.id'), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('user.id'), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default=ROLE_PLAYER)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=STATUS_ACTIVE)
    player_name: Mapped[str] = mapped_column(String(80), nullable=False)
    invited_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey('user.id'), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    campaign: Mapped['Campaign'] = relationship(back_populates='memberships')
    user: Mapped['User'] = relationship(back_populates='campaign_memberships', foreign_keys=[user_id])
    invited_by: Mapped[Optional['User']] = relationship(foreign_keys=[invited_by_id])

    def __repr__(self) -> str:
        return f"<CampaignMembership user={self.user_id} campaign={self.campaign_id} role={self.role}>"


class MapMembership(Base):
    __tablename__ = 'map_membership'
    __table_args__ = (
        UniqueConstraint('map_id', 'user_id', name='uq_map_user'),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    map_id: Mapped[int] = mapped_column(ForeignKey('map.id'), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('user.id'), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default=ROLE_PLAYER)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=STATUS_ACTIVE)
    player_name: Mapped[str] = mapped_column(String(80), nullable=False)
    invited_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey('user.id'), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    map: Mapped['Map'] = relationship(back_populates='memberships')
    user: Mapped['User'] = relationship(back_populates='map_memberships', foreign_keys=[user_id])
    invited_by: Mapped[Optional['User']] = relationship(foreign_keys=[invited_by_id])

    def __repr__(self) -> str:
        return f"<MapMembership user={self.user_id} map={self.map_id} role={self.role}>"
