import asyncio
import logging
import random
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.models import Bot, Conversation, ConversationType, Message, MessageStatus, SenderType
from app.services.ai_service import AIError, ai_service
from app.services.ws_manager import ws_manager

logger = logging.getLogger(__name__)


def _message_to_payload(message: Message) -> dict:
    return {
        "id": message.id,
        "conversation_id": message.conversation_id,
        "sender_type": message.sender_type.value,
        "sender_id": message.sender_id,
        "content": message.content,
        "status": message.status.value if hasattr(message.status, "value") else str(message.status),
        "created_at": message.created_at.isoformat() if message.created_at else None,
    }


class ChatService:
    HISTORY_LIMIT = settings.CHAT_HISTORY_LIMIT

    @staticmethod
    def _split_for_stream(text: str, size: int = 12):
        if not text:
            return
        for i in range(0, len(text), size):
            yield text[i : i + size]

    async def _load_recent_messages(
        self,
        db: AsyncSession,
        conversation_id: int,
        up_to_message_id: int,
        limit: int = HISTORY_LIMIT,
    ) -> List[Message]:
        result = await db.execute(
            select(Message)
            .where(
                Message.conversation_id == conversation_id,
                Message.id <= up_to_message_id,
            )
            .order_by(Message.id.desc())
            .limit(limit)
        )
        messages = result.scalars().all()
        messages.reverse()
        return messages

    def _build_llm_messages(
        self,
        conversation: Conversation,
        bot_id: int,
        persona: str,
        history_messages: List[Message],
    ) -> List[Dict[str, str]]:
        bot_name_map = {bot.id: bot.name for bot in (conversation.bots or [])}
        llm_messages: List[Dict[str, str]] = [{"role": "system", "content": persona}]

        for msg in history_messages:
            if msg.sender_type == SenderType.USER:
                if conversation.type == ConversationType.GROUP:
                    llm_messages.append({"role": "user", "content": f"[User#{msg.sender_id}] {msg.content}"})
                else:
                    llm_messages.append({"role": "user", "content": msg.content})
                continue

            # BOT history
            if conversation.type == ConversationType.GROUP:
                speaker = bot_name_map.get(msg.sender_id, f"Bot#{msg.sender_id}")
                llm_messages.append({"role": "assistant", "content": f"[{speaker}] {msg.content}"})
            else:
                llm_messages.append({"role": "assistant", "content": msg.content})

        return llm_messages

    async def process_user_message(
        self, db: AsyncSession, conversation_id: int, triggering_message: Message
    ) -> None:
        if triggering_message.sender_type != SenderType.USER:
            return
        logger.info(
            "[STREAM] start conversation=%s trigger_message_id=%s",
            conversation_id,
            triggering_message.id,
        )

        result = await db.execute(
            select(Conversation)
            .options(selectinload(Conversation.bots))
            .where(Conversation.id == conversation_id)
        )
        conversation = result.scalars().first()
        if not conversation:
            return

        if conversation.type == ConversationType.INDIVIDUAL:
            history_messages = await self._load_recent_messages(
                db,
                conversation_id=conversation.id,
                up_to_message_id=triggering_message.id,
            )
            llm_messages = self._build_llm_messages(
                conversation=conversation,
                bot_id=0,
                persona="You are a helpful assistant.",
                history_messages=history_messages,
            )
            await self._stream_bot_reply(
                db=db,
                conversation_id=conversation.id,
                bot_id=0,
                bot_name="AI 助手",
                persona="You are a helpful assistant.",
                llm_messages=llm_messages,
            )
        elif conversation.type == ConversationType.GROUP:
            bots = conversation.bots or []
            if not bots:
                return
            history_messages = await self._load_recent_messages(
                db,
                conversation_id=conversation.id,
                up_to_message_id=triggering_message.id,
            )
            num_replies = random.randint(1, len(bots))
            selected_bots = random.sample(bots, num_replies)
            selected_bot_ids = set()
            for bot in selected_bots:
                if bot.id in selected_bot_ids:
                    continue
                selected_bot_ids.add(bot.id)
                llm_messages = self._build_llm_messages(
                    conversation=conversation,
                    bot_id=bot.id,
                    persona=bot.persona,
                    history_messages=history_messages,
                )
                await self._stream_bot_reply(
                    db=db,
                    conversation_id=conversation.id,
                    bot_id=bot.id,
                    bot_name=bot.name,
                    persona=bot.persona,
                    llm_messages=llm_messages,
                )

    async def process_user_message_detached(self, conversation_id: int, triggering_message_id: int) -> None:
        """Run bot processing in its own DB session so caller can return immediately."""
        async with SessionLocal() as db:
            try:
                result = await db.execute(
                    select(Message).where(
                        Message.id == triggering_message_id,
                        Message.conversation_id == conversation_id,
                    )
                )
                triggering_message = result.scalars().first()
                if not triggering_message:
                    return
                await self.process_user_message(db, conversation_id, triggering_message)
            except Exception as exc:
                logger.exception(
                    "Detached message processing failed, conversation=%s message=%s err=%s",
                    conversation_id,
                    triggering_message_id,
                    exc,
                )
                await db.rollback()

    async def _stream_bot_reply(
        self,
        db: AsyncSession,
        conversation_id: int,
        bot_id: int,
        bot_name: str,
        persona: str,
        llm_messages: List[Dict[str, str]],
    ) -> None:
        stream_id = f"{conversation_id}-{bot_id}-{int(time.time() * 1000)}"
        created_at = datetime.now(timezone.utc).isoformat()

        await ws_manager.broadcast(
            conversation_id,
            {
                "event": "bot_message_start",
                "conversation_id": conversation_id,
                "stream_id": stream_id,
                "sender_type": "BOT",
                "sender_id": bot_id,
                "bot_name": bot_name,
                "created_at": created_at,
            },
        )

        full_content = ""
        status = MessageStatus.SENT
        error_text: Optional[str] = None
        try:
            upstream_chunks = 0
            emitted_chunks = 0
            async for chunk in ai_service.generate_response_stream_with_messages(llm_messages):
                upstream_chunks += 1
                full_content += chunk
                # Upstream SDK may emit very large chunks; split again to keep visible streaming UX.
                for piece in self._split_for_stream(chunk, size=12):
                    emitted_chunks += 1
                    await ws_manager.broadcast(
                        conversation_id,
                        {
                            "event": "bot_message_chunk",
                            "conversation_id": conversation_id,
                            "stream_id": stream_id,
                            "sender_id": bot_id,
                            "content": piece,
                        },
                    )
                    await asyncio.sleep(0.02)
            logger.info(
                "[STREAM] done stream_id=%s upstream_chunks=%s emitted_chunks=%s final_len=%s",
                stream_id,
                upstream_chunks,
                emitted_chunks,
                len(full_content),
            )
        except AIError as exc:
            status = MessageStatus.FAILED
            error_text = str(exc)
            full_content = f"[{bot_name}] is currently offline."
            logger.error("AI response failed, conversation=%s bot=%s error=%s", conversation_id, bot_id, exc)

        bot_message = Message(
            conversation_id=conversation_id,
            sender_type=SenderType.BOT,
            sender_id=bot_id,
            content=full_content,
            status=status,
        )
        db.add(bot_message)
        await db.commit()
        await db.refresh(bot_message)

        if status == MessageStatus.SENT:
            await ws_manager.broadcast(
                conversation_id,
                {
                    "event": "bot_message_end",
                    "conversation_id": conversation_id,
                    "stream_id": stream_id,
                    "message": _message_to_payload(bot_message),
                },
            )
        else:
            await ws_manager.broadcast(
                conversation_id,
                {
                    "event": "bot_message_error",
                    "conversation_id": conversation_id,
                    "stream_id": stream_id,
                    "error": error_text or "AI generation failed.",
                    "message": _message_to_payload(bot_message),
                },
            )

        await ws_manager.broadcast(
            conversation_id,
            {
                "event": "conversation_updated",
                "conversation_id": conversation_id,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
        )


chat_service = ChatService()
