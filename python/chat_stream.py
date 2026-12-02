"""Per-turn live text stream for the dashboard Council chat (S5a).

The orchestrator's agy run publishes events while it writes; GET /api/chat/stream/{turn_id} relays
them to the dashboard as Server-Sent Events. POST /api/chat still returns the final, authoritative
answer: the stream is a display-only draft and never feeds proposals, payload parsing or the
decision log.

Events: {"type": "round", "round": n}   a new orchestrator round started (the draft restarts)
        {"type": "delta", "text": "..."} text written so far in the current round
        {"type": "done"}                 the turn finished (successfully or not)

Publishing happens on worker threads; subscribers are asyncio queues fed via call_soon_threadsafe.
Each turn keeps a bounded backlog so a subscriber that connects late still sees the draft so far.
"""

from __future__ import annotations

import asyncio
import re
import threading
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple

MAX_TRACKED_TURNS = 32
MAX_BACKLOG_EVENTS = 4000
MAX_BACKLOG_TEXT_CHARS = 400_000
_TURN_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,100}$")


def valid_turn_id(turn_id: Any) -> bool:
    return isinstance(turn_id, str) and bool(_TURN_ID_RE.match(turn_id))


class _Turn:
    __slots__ = ("events", "text_chars", "done", "subscribers")

    def __init__(self) -> None:
        self.events: List[Dict[str, Any]] = []
        self.text_chars = 0
        self.done = False
        self.subscribers: List[Tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = []


class ChatStreamHub:
    def __init__(self, max_turns: int = MAX_TRACKED_TURNS) -> None:
        self._lock = threading.Lock()
        self._turns: "OrderedDict[str, _Turn]" = OrderedDict()
        self._max_turns = max_turns

    def _turn(self, turn_id: str) -> _Turn:
        turn = self._turns.get(turn_id)
        if turn is None:
            turn = _Turn()
            self._turns[turn_id] = turn
            while len(self._turns) > self._max_turns:
                _, evicted = self._turns.popitem(last=False)
                self._notify(evicted, {"type": "done"})
        else:
            self._turns.move_to_end(turn_id)
        return turn

    @staticmethod
    def _notify(turn: _Turn, event: Dict[str, Any]) -> None:
        for loop, queue in list(turn.subscribers):
            try:
                loop.call_soon_threadsafe(queue.put_nowait, event)
            except Exception:  # loop closed or queue gone: the subscriber is finished
                pass

    def publish(self, turn_id: str, event: Dict[str, Any]) -> None:
        """Thread-safe. Appends to the turn backlog (bounded) and fans out to live subscribers."""
        if not valid_turn_id(turn_id):
            return
        with self._lock:
            turn = self._turn(turn_id)
            if turn.done:
                return
            if event.get("type") == "delta":
                text = str(event.get("text") or "")
                if not text:
                    return
                turn.text_chars += len(text)
            if len(turn.events) < MAX_BACKLOG_EVENTS and turn.text_chars <= MAX_BACKLOG_TEXT_CHARS:
                turn.events.append(event)
            if event.get("type") == "done":
                turn.done = True
            self._notify(turn, event)

    def finish(self, turn_id: str) -> None:
        self.publish(turn_id, {"type": "done"})

    def sink_for(self, turn_id: str):
        """Callable(event) bound to one turn, for the orchestrator session."""
        return lambda event: self.publish(turn_id, event)

    def subscribe(self, turn_id: str) -> Tuple[asyncio.Queue, List[Dict[str, Any]]]:
        """Call from the event loop. Returns (queue, backlog snapshot); backlog ends with done if finished."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()
        with self._lock:
            turn = self._turn(turn_id)
            backlog = list(turn.events)
            if not turn.done:
                turn.subscribers.append((loop, queue))
        return queue, backlog

    def unsubscribe(self, turn_id: str, queue: asyncio.Queue) -> None:
        with self._lock:
            turn = self._turns.get(turn_id)
            if turn is not None:
                turn.subscribers = [(l, q) for l, q in turn.subscribers if q is not queue]

    def snapshot(self, turn_id: str) -> Optional[List[Dict[str, Any]]]:
        with self._lock:
            turn = self._turns.get(turn_id)
            return None if turn is None else list(turn.events)


CHAT_STREAM_HUB = ChatStreamHub()
