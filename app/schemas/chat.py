from datetime import datetime
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel


class ConversationType(str, Enum):
    INDIVIDUAL = "INDIVIDUAL"
    GROUP = "GROUP"


class SenderType(str, Enum):
    USER = "USER"
    BOT = "BOT"


class GroupMemberRole(str, Enum):
    OWNER = "OWNER"
    MEMBER = "MEMBER"


class InviteStatus(str, Enum):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    CANCELED = "CANCELED"


class TagBase(BaseModel):
    name: str


class TagCreate(TagBase):
    pass


class Tag(TagBase):
    id: int
    user_id: int

    class Config:
        from_attributes = True


class MessageBase(BaseModel):
    content: str


class MessageCreate(MessageBase):
    pass


class Message(MessageBase):
    id: int
    conversation_id: int
    sender_type: SenderType
    sender_id: int
    created_at: datetime
    status: str

    class Config:
        from_attributes = True


class BotBase(BaseModel):
    name: str
    persona: str
    avatar: Optional[str] = None


class Bot(BotBase):
    id: int

    class Config:
        from_attributes = True


class ConversationMemberUser(BaseModel):
    id: int
    username: str

    class Config:
        from_attributes = True


class ConversationMember(BaseModel):
    conversation_id: int
    user_id: int
    role: GroupMemberRole
    joined_at: datetime
    user: ConversationMemberUser

    class Config:
        from_attributes = True


class ConversationBase(BaseModel):
    title: Optional[str] = None
    type: ConversationType = ConversationType.INDIVIDUAL


class ConversationCreate(ConversationBase):
    bot_ids: List[int] = []


class ConversationUpdate(BaseModel):
    title: str


class Conversation(ConversationBase):
    id: int
    user_id: int
    created_at: datetime
    updated_at: datetime
    tags: List[Tag] = []
    bots: List[Bot] = []
    members: List[ConversationMember] = []
    my_role: Optional[GroupMemberRole] = None

    class Config:
        from_attributes = True


class InviteCreate(BaseModel):
    username: str


class InviteReceived(BaseModel):
    id: int
    status: InviteStatus
    created_at: datetime
    conversation_id: int
    conversation_title: Optional[str] = None
    inviter_user_id: int
    inviter_username: str


class AddBotRequest(BaseModel):
    bot_id: int
