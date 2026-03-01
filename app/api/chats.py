from datetime import datetime, timezone
import asyncio
import logging
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from jose import JWTError
from sqlalchemy import and_, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from app.api import deps
from app.db.session import SessionLocal, get_db
from app.models.models import (
    Bot,
    Conversation,
    ConversationInvite,
    ConversationMember,
    ConversationType,
    GroupMemberRole,
    InviteStatus,
    Message,
    SenderType,
    Tag,
    User,
    conversation_bots,
)
from app.schemas import chat as schemas
from app.services.chat_service import chat_service
from app.services.ws_manager import ws_manager

router = APIRouter()
logger = logging.getLogger(__name__)


def _message_payload(message: Message) -> dict:
    return {
        "id": message.id,
        "conversation_id": message.conversation_id,
        "sender_type": message.sender_type.value,
        "sender_id": message.sender_id,
        "content": message.content,
        "status": message.status.value if hasattr(message.status, "value") else str(message.status),
        "created_at": message.created_at.isoformat() if message.created_at else None,
    }


async def _load_conversation(db: AsyncSession, conversation_id: int) -> Optional[Conversation]:
    result = await db.execute(
        select(Conversation)
        .where(Conversation.id == conversation_id)
        .options(
            selectinload(Conversation.tags),
            selectinload(Conversation.bots),
            selectinload(Conversation.members).selectinload(ConversationMember.user),
        )
    )
    return result.scalars().first()


async def _get_membership(db: AsyncSession, conversation_id: int, user_id: int) -> Optional[ConversationMember]:
    result = await db.execute(
        select(ConversationMember).where(
            ConversationMember.conversation_id == conversation_id,
            ConversationMember.user_id == user_id,
        )
    )
    return result.scalars().first()


async def _ensure_conversation_access(db: AsyncSession, conversation: Conversation, user: User) -> Optional[ConversationMember]:
    if conversation.type == ConversationType.INDIVIDUAL:
        if conversation.user_id != user.id:
            raise HTTPException(status_code=404, detail="会话不存在")
        conversation.my_role = None
        return None

    membership = await _get_membership(db, conversation.id, user.id)
    if not membership:
        raise HTTPException(status_code=404, detail="会话不存在")
    conversation.my_role = membership.role
    return membership


async def _ensure_group_owner(db: AsyncSession, conversation: Conversation, user: User) -> ConversationMember:
    membership = await _ensure_conversation_access(db, conversation, user)
    if conversation.type != ConversationType.GROUP:
        raise HTTPException(status_code=400, detail="仅群聊支持该操作")
    if not membership or membership.role != GroupMemberRole.OWNER:
        raise HTTPException(status_code=403, detail="仅群主可执行该操作")
    return membership


@router.websocket("/ws/conversations/{conversation_id}")
async def conversation_ws(websocket: WebSocket, conversation_id: int):
    logger.info("[WS] handler_enter conversation=%s client=%s", conversation_id, websocket.client)
    token = websocket.query_params.get("token")
    if not token:
        auth_header = websocket.headers.get("authorization", "")
        if auth_header.lower().startswith("bearer "):
            token = auth_header.split(" ", 1)[1].strip()

    if not token:
        logger.warning("[WS] reject conversation=%s reason=no_token", conversation_id)
        await websocket.close(code=4401)
        return

    try:
        username = deps.decode_token_to_username(token)
    except HTTPException:
        logger.warning("[WS] reject conversation=%s reason=invalid_token_http", conversation_id)
        await websocket.close(code=4401)
        return
    except JWTError:
        logger.warning("[WS] reject conversation=%s reason=invalid_token_jwt", conversation_id)
        await websocket.close(code=4401)
        return

    async with SessionLocal() as db:
        user_result = await db.execute(select(User).where(User.username == username))
        user = user_result.scalars().first()
        if not user:
            logger.warning("[WS] reject conversation=%s reason=user_not_found username=%s", conversation_id, username)
            await websocket.close(code=4401)
            return
        conversation = await _load_conversation(db, conversation_id)
        if not conversation:
            logger.warning("[WS] reject conversation=%s reason=conversation_not_found username=%s", conversation_id, username)
            await websocket.close(code=4404)
            return
        try:
            await _ensure_conversation_access(db, conversation, user)
        except HTTPException:
            logger.warning("[WS] reject conversation=%s reason=no_access username=%s", conversation_id, username)
            await websocket.close(code=4403)
            return

    logger.info("[WS] accept conversation=%s username=%s", conversation_id, username)
    await ws_manager.connect(conversation_id, websocket)
    try:
        while True:
            text = await websocket.receive_text()
            if text == "ping":
                logger.debug("[WS] ping conversation=%s", conversation_id)
            else:
                logger.info("[WS] recv conversation=%s payload=%s", conversation_id, text[:120])
    except WebSocketDisconnect:
        logger.info("[WS] disconnected by client conversation=%s", conversation_id)
        await ws_manager.disconnect(conversation_id, websocket)


@router.post("/conversations", response_model=schemas.Conversation)
async def create_conversation(
    conversation_in: schemas.ConversationCreate,
    current_user: User = Depends(deps.get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Any:
    bots = []
    if conversation_in.type == ConversationType.GROUP:
        if not conversation_in.bot_ids:
            raise HTTPException(status_code=400, detail="群聊至少需要选择一个机器人")
        bot_result = await db.execute(select(Bot).where(Bot.id.in_(conversation_in.bot_ids)))
        bots = bot_result.scalars().all()
        if len(bots) != len(conversation_in.bot_ids):
            raise HTTPException(status_code=400, detail="存在无效的机器人 ID")

    conversation = Conversation(
        user_id=current_user.id,
        title=conversation_in.title,
        type=conversation_in.type,
    )
    db.add(conversation)
    await db.commit()
    await db.refresh(conversation)

    if conversation.type == ConversationType.GROUP:
        db.add(
            ConversationMember(
                conversation_id=conversation.id,
                user_id=current_user.id,
                role=GroupMemberRole.OWNER,
            )
        )
        await db.commit()

    if bots:
        values = [{"conversation_id": conversation.id, "bot_id": bot.id} for bot in bots]
        await db.execute(insert(conversation_bots).values(values))
        await db.commit()

    conversation = await _load_conversation(db, conversation.id)
    conversation.my_role = GroupMemberRole.OWNER if conversation.type == ConversationType.GROUP else None
    return conversation


@router.get("/conversations", response_model=List[schemas.Conversation])
async def list_conversations(
    tag: Optional[str] = Query(None, description="按标签名筛选"),
    skip: int = 0,
    limit: int = 100,
    current_user: User = Depends(deps.get_current_user),
    db: AsyncSession = Depends(get_db),
):
    individual_query = (
        select(Conversation)
        .where(Conversation.user_id == current_user.id, Conversation.type == ConversationType.INDIVIDUAL)
        .options(
            selectinload(Conversation.tags),
            selectinload(Conversation.bots),
            selectinload(Conversation.members).selectinload(ConversationMember.user),
        )
    )
    if tag:
        individual_query = individual_query.join(Conversation.tags).where(Tag.name == tag)
    individual_result = await db.execute(individual_query)
    individual_conversations = individual_result.scalars().all()
    for conv in individual_conversations:
        conv.my_role = None

    group_query = (
        select(Conversation, ConversationMember.role)
        .join(
            ConversationMember,
            and_(
                ConversationMember.conversation_id == Conversation.id,
                ConversationMember.user_id == current_user.id,
            ),
        )
        .where(Conversation.type == ConversationType.GROUP)
        .options(
            selectinload(Conversation.tags),
            selectinload(Conversation.bots),
            selectinload(Conversation.members).selectinload(ConversationMember.user),
        )
    )
    if tag:
        group_query = group_query.join(Conversation.tags).where(Tag.name == tag)
    group_result = await db.execute(group_query)
    group_rows = group_result.all()
    group_conversations = []
    for conv, role in group_rows:
        conv.my_role = role
        group_conversations.append(conv)

    conversations = individual_conversations + group_conversations
    conversations.sort(key=lambda c: c.updated_at.timestamp() if c.updated_at else 0, reverse=True)
    return conversations[skip : skip + limit]


@router.get("/conversations/{conversation_id}", response_model=schemas.Conversation)
async def get_conversation(
    conversation_id: int,
    current_user: User = Depends(deps.get_current_user),
    db: AsyncSession = Depends(get_db),
):
    conversation = await _load_conversation(db, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="会话不存在")
    await _ensure_conversation_access(db, conversation, current_user)
    return conversation


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    conversation_id: int,
    current_user: User = Depends(deps.get_current_user),
    db: AsyncSession = Depends(get_db),
):
    conversation = await _load_conversation(db, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="会话不存在")

    if conversation.type == ConversationType.GROUP:
        await _ensure_group_owner(db, conversation, current_user)
    elif conversation.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="会话不存在")

    await db.delete(conversation)
    await db.commit()
    return None


@router.patch("/conversations/{conversation_id}", response_model=schemas.Conversation)
async def update_conversation(
    conversation_id: int,
    conversation_in: schemas.ConversationUpdate,
    current_user: User = Depends(deps.get_current_user),
    db: AsyncSession = Depends(get_db),
):
    conversation = await _load_conversation(db, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="会话不存在")

    if conversation.type == ConversationType.GROUP:
        await _ensure_group_owner(db, conversation, current_user)
    elif conversation.user_id != current_user.id:
        raise HTTPException(status_code=404, detail="会话不存在")

    conversation.title = conversation_in.title
    await db.commit()
    conversation = await _load_conversation(db, conversation_id)
    await _ensure_conversation_access(db, conversation, current_user)
    return conversation


@router.post("/conversations/{conversation_id}/tags", response_model=schemas.Tag)
async def add_tag(
    conversation_id: int,
    tag_in: schemas.TagCreate,
    current_user: User = Depends(deps.get_current_user),
    db: AsyncSession = Depends(get_db),
):
    conversation = await _load_conversation(db, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="会话不存在")
    await _ensure_conversation_access(db, conversation, current_user)

    tag_result = await db.execute(select(Tag).where(Tag.name == tag_in.name, Tag.user_id == current_user.id))
    tag = tag_result.scalars().first()
    if not tag:
        tag = Tag(name=tag_in.name, user_id=current_user.id)
        db.add(tag)
        await db.commit()
        await db.refresh(tag)

    if tag not in conversation.tags:
        conversation.tags.append(tag)
        await db.commit()

    return tag


@router.get("/conversations/{conversation_id}/messages", response_model=List[schemas.Message])
async def list_messages(
    conversation_id: int,
    current_user: User = Depends(deps.get_current_user),
    db: AsyncSession = Depends(get_db),
):
    conversation = await _load_conversation(db, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="会话不存在")
    await _ensure_conversation_access(db, conversation, current_user)

    result = await db.execute(
        select(Message).where(Message.conversation_id == conversation_id).order_by(Message.created_at)
    )
    return result.scalars().all()


@router.post("/conversations/{conversation_id}/messages", response_model=schemas.Message)
async def send_message(
    conversation_id: int,
    message_in: schemas.MessageCreate,
    current_user: User = Depends(deps.get_current_user),
    db: AsyncSession = Depends(get_db),
):
    conversation = await _load_conversation(db, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="会话不存在")
    await _ensure_conversation_access(db, conversation, current_user)

    user_message = Message(
        conversation_id=conversation_id,
        sender_type=SenderType.USER,
        sender_id=current_user.id,
        content=message_in.content,
    )
    db.add(user_message)
    await db.commit()
    await db.refresh(user_message)

    await ws_manager.broadcast(
        conversation_id,
        {
            "event": "user_message_created",
            "conversation_id": conversation_id,
            "message": _message_payload(user_message),
        },
    )

    # Do not block this HTTP request with AI generation.
    # Stream + persistence is handled in a detached background task.
    # A tiny delay gives frontend websocket a chance to be fully open.
    async def _dispatch():
        await asyncio.sleep(0.05)
        logger.info(
            "[STREAM] dispatch background conversation=%s message_id=%s",
            conversation_id,
            user_message.id,
        )
        await chat_service.process_user_message_detached(conversation_id, user_message.id)

    asyncio.create_task(_dispatch())
    return user_message


@router.post("/conversations/{conversation_id}/invites")
async def create_invite(
    conversation_id: int,
    payload: schemas.InviteCreate,
    current_user: User = Depends(deps.get_current_user),
    db: AsyncSession = Depends(get_db),
):
    conversation = await _load_conversation(db, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="会话不存在")
    await _ensure_group_owner(db, conversation, current_user)

    invitee_result = await db.execute(select(User).where(User.username == payload.username))
    invitee = invitee_result.scalars().first()
    if not invitee:
        raise HTTPException(status_code=404, detail="被邀请用户不存在")
    if invitee.id == current_user.id:
        raise HTTPException(status_code=400, detail="不能邀请自己")

    membership = await _get_membership(db, conversation_id, invitee.id)
    if membership:
        raise HTTPException(status_code=400, detail="该用户已是群成员")

    invite_result = await db.execute(
        select(ConversationInvite).where(
            ConversationInvite.conversation_id == conversation_id,
            ConversationInvite.invitee_user_id == invitee.id,
            ConversationInvite.status == InviteStatus.PENDING,
        )
    )
    pending = invite_result.scalars().first()
    if pending:
        raise HTTPException(status_code=400, detail="该用户已有待处理邀请")

    invite = ConversationInvite(
        conversation_id=conversation_id,
        inviter_user_id=current_user.id,
        invitee_user_id=invitee.id,
        status=InviteStatus.PENDING,
    )
    db.add(invite)
    await db.commit()
    await db.refresh(invite)
    return {"id": invite.id, "status": invite.status.value}


@router.get("/invites/received", response_model=List[schemas.InviteReceived])
async def list_received_invites(
    current_user: User = Depends(deps.get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(ConversationInvite)
        .where(
            ConversationInvite.invitee_user_id == current_user.id,
            ConversationInvite.status == InviteStatus.PENDING,
        )
        .options(
            selectinload(ConversationInvite.conversation),
            selectinload(ConversationInvite.inviter),
        )
        .order_by(ConversationInvite.created_at.desc())
    )
    invites = result.scalars().all()
    return [
        schemas.InviteReceived(
            id=invite.id,
            status=invite.status.value,
            created_at=invite.created_at,
            conversation_id=invite.conversation_id,
            conversation_title=invite.conversation.title if invite.conversation else None,
            inviter_user_id=invite.inviter_user_id,
            inviter_username=invite.inviter.username if invite.inviter else "",
        )
        for invite in invites
    ]


@router.post("/invites/{invite_id}/accept")
async def accept_invite(
    invite_id: int,
    current_user: User = Depends(deps.get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(ConversationInvite).where(ConversationInvite.id == invite_id))
    invite = result.scalars().first()
    if not invite or invite.invitee_user_id != current_user.id:
        raise HTTPException(status_code=404, detail="邀请不存在")
    if invite.status != InviteStatus.PENDING:
        raise HTTPException(status_code=400, detail="该邀请不是待处理状态")

    membership = await _get_membership(db, invite.conversation_id, current_user.id)
    if not membership:
        db.add(
            ConversationMember(
                conversation_id=invite.conversation_id,
                user_id=current_user.id,
                role=GroupMemberRole.MEMBER,
            )
        )
    invite.status = InviteStatus.ACCEPTED
    invite.responded_at = datetime.now(timezone.utc)
    await db.commit()
    return {"status": invite.status.value}


@router.post("/invites/{invite_id}/reject")
async def reject_invite(
    invite_id: int,
    current_user: User = Depends(deps.get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(ConversationInvite).where(ConversationInvite.id == invite_id))
    invite = result.scalars().first()
    if not invite or invite.invitee_user_id != current_user.id:
        raise HTTPException(status_code=404, detail="邀请不存在")
    if invite.status != InviteStatus.PENDING:
        raise HTTPException(status_code=400, detail="该邀请不是待处理状态")

    invite.status = InviteStatus.REJECTED
    invite.responded_at = datetime.now(timezone.utc)
    await db.commit()
    return {"status": invite.status.value}


@router.delete("/conversations/{conversation_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(
    conversation_id: int,
    user_id: int,
    current_user: User = Depends(deps.get_current_user),
    db: AsyncSession = Depends(get_db),
):
    conversation = await _load_conversation(db, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="会话不存在")
    await _ensure_group_owner(db, conversation, current_user)

    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="群主不能移除自己，请使用退出接口")

    member = await _get_membership(db, conversation_id, user_id)
    if not member:
        raise HTTPException(status_code=404, detail="成员不存在")
    if member.role == GroupMemberRole.OWNER:
        raise HTTPException(status_code=400, detail="不能移除群主")

    await db.delete(member)
    await db.commit()
    return None


@router.post("/conversations/{conversation_id}/leave")
async def leave_group(
    conversation_id: int,
    current_user: User = Depends(deps.get_current_user),
    db: AsyncSession = Depends(get_db),
):
    conversation = await _load_conversation(db, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="会话不存在")
    if conversation.type != ConversationType.GROUP:
        raise HTTPException(status_code=400, detail="仅群聊支持退出")

    membership = await _get_membership(db, conversation_id, current_user.id)
    if not membership:
        raise HTTPException(status_code=404, detail="会话不存在")

    if membership.role == GroupMemberRole.OWNER:
        await db.delete(conversation)
        await db.commit()
        return {"action": "dissolved"}

    await db.delete(membership)
    await db.commit()
    return {"action": "left"}


@router.post("/conversations/{conversation_id}/bots")
async def add_bot_to_group(
    conversation_id: int,
    payload: schemas.AddBotRequest,
    current_user: User = Depends(deps.get_current_user),
    db: AsyncSession = Depends(get_db),
):
    conversation = await _load_conversation(db, conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="会话不存在")
    await _ensure_group_owner(db, conversation, current_user)

    bot_result = await db.execute(select(Bot).where(Bot.id == payload.bot_id))
    bot = bot_result.scalars().first()
    if not bot:
        raise HTTPException(status_code=404, detail="机器人不存在")

    exists = any(item.id == payload.bot_id for item in conversation.bots)
    if exists:
        raise HTTPException(status_code=400, detail="该机器人已在群内")

    await db.execute(
        insert(conversation_bots).values(
            {"conversation_id": conversation_id, "bot_id": payload.bot_id}
        )
    )
    await db.commit()
    return {"status": "ok"}


@router.get("/bots", response_model=List[schemas.Bot])
async def list_bots(
    current_user: User = Depends(deps.get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Bot))
    return result.scalars().all()
