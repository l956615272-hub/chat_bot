import asyncio
import logging
from collections import defaultdict
from typing import Dict, Set

from fastapi import WebSocket

logger = logging.getLogger(__name__)


class ConversationWebSocketManager:
    def __init__(self) -> None:
        self._connections: Dict[int, Set[WebSocket]] = defaultdict(set)
        self._lock = asyncio.Lock()

    async def connect(self, conversation_id: int, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._connections[conversation_id].add(websocket)
            logger.info(
                "[WS] connected conversation=%s clients=%s",
                conversation_id,
                len(self._connections[conversation_id]),
            )

    async def disconnect(self, conversation_id: int, websocket: WebSocket) -> None:
        async with self._lock:
            if conversation_id in self._connections:
                self._connections[conversation_id].discard(websocket)
                logger.info(
                    "[WS] disconnected conversation=%s clients=%s",
                    conversation_id,
                    len(self._connections[conversation_id]),
                )
                if not self._connections[conversation_id]:
                    self._connections.pop(conversation_id, None)

    async def broadcast(self, conversation_id: int, payload: dict) -> None:
        async with self._lock:
            sockets = list(self._connections.get(conversation_id, set()))
        event = payload.get("event", "unknown")
        logger.info("[WS] broadcast conversation=%s event=%s targets=%s", conversation_id, event, len(sockets))

        stale = []
        for websocket in sockets:
            try:
                await websocket.send_json(payload)
            except Exception as exc:
                logger.warning(
                    "[WS] send failed conversation=%s event=%s err=%s",
                    conversation_id,
                    event,
                    exc,
                )
                stale.append(websocket)

        for websocket in stale:
            await self.disconnect(conversation_id, websocket)


ws_manager = ConversationWebSocketManager()
