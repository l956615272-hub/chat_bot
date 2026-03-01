import enum
from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey, Enum, Table, UniqueConstraint
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.db.session import Base


class ConversationType(enum.Enum):
    INDIVIDUAL = "INDIVIDUAL"
    GROUP = "GROUP"


class SenderType(enum.Enum):
    USER = "USER"
    BOT = "BOT"


class MessageStatus(enum.Enum):
    SENT = "SENT"
    FAILED = "FAILED"


class GroupMemberRole(enum.Enum):
    OWNER = "OWNER"
    MEMBER = "MEMBER"


class InviteStatus(enum.Enum):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    CANCELED = "CANCELED"


conversation_tags = Table(
    "conversation_tags",
    Base.metadata,
    Column("conversation_id", Integer, ForeignKey("conversations.id"), primary_key=True),
    Column("tag_id", Integer, ForeignKey("tags.id"), primary_key=True),
)

conversation_bots = Table(
    "conversation_bots",
    Base.metadata,
    Column("conversation_id", Integer, ForeignKey("conversations.id"), primary_key=True),
    Column("bot_id", Integer, ForeignKey("bots.id"), primary_key=True),
)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), unique=True, index=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    conversations = relationship("Conversation", back_populates="owner", cascade="all, delete-orphan")
    tags = relationship("Tag", back_populates="user", cascade="all, delete-orphan")
    memberships = relationship("ConversationMember", back_populates="user", cascade="all, delete-orphan")
    sent_invites = relationship(
        "ConversationInvite",
        back_populates="inviter",
        foreign_keys="ConversationInvite.inviter_user_id",
    )
    received_invites = relationship(
        "ConversationInvite",
        back_populates="invitee",
        foreign_keys="ConversationInvite.invitee_user_id",
    )


class Bot(Base):
    __tablename__ = "bots"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(50), nullable=False)
    persona = Column(Text, nullable=False)
    avatar = Column(String(255), nullable=True)

    conversations = relationship("Conversation", secondary=conversation_bots, back_populates="bots")


class Tag(Base):
    __tablename__ = "tags"
    __table_args__ = (UniqueConstraint("user_id", "name", name="uix_user_tag_name"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    name = Column(String(50), nullable=False)

    user = relationship("User", back_populates="tags")
    conversations = relationship("Conversation", secondary=conversation_tags, back_populates="tags")


class Conversation(Base):
    __tablename__ = "conversations"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    title = Column(String(255), nullable=True)
    type = Column(Enum(ConversationType), default=ConversationType.INDIVIDUAL, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), index=True)

    owner = relationship("User", back_populates="conversations")
    messages = relationship("Message", back_populates="conversation", cascade="all, delete-orphan")
    tags = relationship("Tag", secondary=conversation_tags, back_populates="conversations")
    bots = relationship("Bot", secondary=conversation_bots, back_populates="conversations")
    members = relationship("ConversationMember", back_populates="conversation", cascade="all, delete-orphan")
    invites = relationship("ConversationInvite", back_populates="conversation", cascade="all, delete-orphan")


class ConversationMember(Base):
    __tablename__ = "conversation_members"

    conversation_id = Column(Integer, ForeignKey("conversations.id"), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    role = Column(Enum(GroupMemberRole), nullable=False, default=GroupMemberRole.MEMBER)
    joined_at = Column(DateTime(timezone=True), server_default=func.now())

    conversation = relationship("Conversation", back_populates="members")
    user = relationship("User", back_populates="memberships")


class ConversationInvite(Base):
    __tablename__ = "conversation_invites"

    id = Column(Integer, primary_key=True, index=True)
    conversation_id = Column(Integer, ForeignKey("conversations.id"), nullable=False, index=True)
    inviter_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    invitee_user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    status = Column(Enum(InviteStatus), nullable=False, default=InviteStatus.PENDING)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    responded_at = Column(DateTime(timezone=True), nullable=True)

    conversation = relationship("Conversation", back_populates="invites")
    inviter = relationship("User", back_populates="sent_invites", foreign_keys=[inviter_user_id])
    invitee = relationship("User", back_populates="received_invites", foreign_keys=[invitee_user_id])


class Message(Base):
    __tablename__ = "messages"

    id = Column(Integer, primary_key=True, index=True)
    conversation_id = Column(Integer, ForeignKey("conversations.id"), nullable=False)
    sender_type = Column(Enum(SenderType), nullable=False)
    sender_id = Column(Integer, nullable=False)
    content = Column(Text, nullable=False)
    status = Column(Enum(MessageStatus), default=MessageStatus.SENT)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)

    conversation = relationship("Conversation", back_populates="messages")
