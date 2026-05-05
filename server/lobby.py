"""
Gerenciador em memória de partidas e salas. Cada partida tem 2 conexões WebSocket.
"""
from __future__ import annotations
import asyncio
import json
import secrets
from dataclasses import dataclass, field
from typing import Optional
from fastapi import WebSocket
from game import engine
from game.state import GameState


@dataclass
class Match:
    match_id: str
    code: str  # código curto para amigos entrarem
    host_user_id: int
    host_nickname: str
    host_deck: list[str]
    state: Optional[GameState] = None
    guest_user_id: Optional[int] = None
    guest_nickname: Optional[str] = None
    guest_deck: Optional[list[str]] = None
    sockets: dict[int, WebSocket] = field(default_factory=dict)  # player_id -> ws
    user_to_player: dict[int, int] = field(default_factory=dict)  # user_id -> player_id (0/1)
    started: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class LobbyManager:
    def __init__(self):
        self.matches: dict[str, Match] = {}  # match_id -> Match
        self.codes: dict[str, str] = {}      # code -> match_id

    def create_match(self, host_user_id: int, host_nickname: str,
                     host_deck: list[str]) -> Match:
        match_id = secrets.token_hex(8)
        code = secrets.token_hex(3).upper()
        match = Match(
            match_id=match_id,
            code=code,
            host_user_id=host_user_id,
            host_nickname=host_nickname,
            host_deck=host_deck,
        )
        self.matches[match_id] = match
        self.codes[code] = match_id
        return match

    def get_by_code(self, code: str) -> Optional[Match]:
        mid = self.codes.get(code.upper())
        if not mid:
            return None
        return self.matches.get(mid)

    def get(self, match_id: str) -> Optional[Match]:
        return self.matches.get(match_id)

    def join(self, code: str, guest_user_id: int, guest_nickname: str,
             guest_deck: list[str]) -> Optional[Match]:
        m = self.get_by_code(code)
        if m is None or m.guest_user_id is not None:
            return None
        m.guest_user_id = guest_user_id
        m.guest_nickname = guest_nickname
        m.guest_deck = guest_deck
        return m

    def remove_match(self, match_id: str):
        m = self.matches.pop(match_id, None)
        if m:
            self.codes.pop(m.code, None)

    def list_open_matches(self) -> list[dict]:
        out = []
        for m in self.matches.values():
            if m.guest_user_id is None and not m.started:
                out.append({
                    "code": m.code,
                    "host": m.host_nickname,
                })
        return out


lobby = LobbyManager()


async def broadcast_state(match: Match):
    """Envia o estado serializado pra cada jogador."""
    if match.state is None:
        return
    for user_id, ws in list(match.sockets.items()):
        pid = match.user_to_player.get(user_id)
        if pid is None:
            continue
        payload = {
            "type": "state",
            "state": match.state.to_dict(viewer_id=pid),
        }
        try:
            await ws.send_text(json.dumps(payload))
        except Exception:
            pass


async def send_error(ws: WebSocket, message: str):
    try:
        await ws.send_text(json.dumps({"type": "error", "message": message}))
    except Exception:
        pass


async def start_match_if_ready(match: Match):
    """Quando os 2 sockets estão conectados, iniciamos o jogo."""
    if match.started:
        return
    if len(match.sockets) < 2:
        return
    if match.guest_deck is None:
        return
    match.state = engine.new_game(
        match.host_nickname, match.host_deck,
        match.guest_nickname, match.guest_deck,
    )
    match.started = True
    await broadcast_state(match)
