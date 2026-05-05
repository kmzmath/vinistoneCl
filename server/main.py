"""
FastAPI app principal. Tudo em um único processo:
- API REST para auth, decks, lobby
- WebSocket para a partida
- Servir arquivos estáticos do cliente
"""
from __future__ import annotations
import json
import os
import secrets
import hashlib
from collections import Counter
from pathlib import Path
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Depends, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional

from .db import init_db, get_session, User, Deck
from .lobby import lobby, broadcast_state, send_error, start_match_if_ready, Match
from game import engine
from game.cards import all_cards, get_card, card_max_copies
from game.state import DECK_SIZE


SECRET = os.environ.get("SESSION_SECRET", secrets.token_hex(32))
ROOT_DIR = Path(__file__).parent.parent
STATIC_DIR = ROOT_DIR / "static"

app = FastAPI(title="Card Game")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
    allow_credentials=True,
)


# ============================ Auth helpers ============================
# Sistema simples: token aleatório guardado em memória (jogo é privado, OK)
SESSIONS: dict[str, int] = {}  # token -> user_id


def hash_password(pw: str) -> str:
    salt = "cardgame_static_salt_v1"  # estático mas ok pra escopo de amigos
    return hashlib.sha256((salt + pw).encode()).hexdigest()


def get_user_from_token(token: Optional[str]) -> Optional[User]:
    if not token:
        return None
    user_id = SESSIONS.get(token)
    if user_id is None:
        return None
    with get_session() as s:
        return s.get(User, user_id)


def require_user(request: Request) -> User:
    token = request.headers.get("X-Auth-Token") or request.cookies.get("auth_token")
    user = get_user_from_token(token)
    if user is None:
        raise HTTPException(status_code=401, detail="Não autenticado")
    return user


# ============================ Schemas ============================
class RegisterIn(BaseModel):
    nickname: str
    password: str


class LoginIn(BaseModel):
    nickname: str
    password: str


class DeckIn(BaseModel):
    name: str
    cards: list[str]


class CreateMatchIn(BaseModel):
    deck_id: int


class JoinMatchIn(BaseModel):
    code: str
    deck_id: int


# ============================ Startup ============================
@app.on_event("startup")
def on_startup():
    init_db()
    from game.cards import load_cards
    load_cards()


# ============================ Static / index ============================
@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/lobby")
def lobby_page():
    return FileResponse(STATIC_DIR / "lobby.html")


@app.get("/deckbuilder")
def deckbuilder_page():
    return FileResponse(STATIC_DIR / "deckbuilder.html")


@app.get("/play")
def play_page():
    return FileResponse(STATIC_DIR / "game.html")


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ============================ Auth ============================
@app.post("/api/register")
def register(payload: RegisterIn):
    nick = payload.nickname.strip()
    if len(nick) < 2 or len(nick) > 30:
        raise HTTPException(400, "Nickname deve ter entre 2 e 30 caracteres")
    if len(payload.password) < 4:
        raise HTTPException(400, "Senha deve ter pelo menos 4 caracteres")
    with get_session() as s:
        existing = s.query(User).filter(User.nickname == nick).first()
        if existing:
            raise HTTPException(400, "Nickname já está em uso")
        u = User(nickname=nick, password_hash=hash_password(payload.password))
        s.add(u)
        s.commit()
        s.refresh(u)
        token = secrets.token_hex(24)
        SESSIONS[token] = u.id
        return {"token": token, "user_id": u.id, "nickname": u.nickname}


@app.post("/api/login")
def login(payload: LoginIn):
    with get_session() as s:
        u = s.query(User).filter(User.nickname == payload.nickname.strip()).first()
        if u is None or u.password_hash != hash_password(payload.password):
            raise HTTPException(401, "Credenciais inválidas")
        token = secrets.token_hex(24)
        SESSIONS[token] = u.id
        return {"token": token, "user_id": u.id, "nickname": u.nickname}


@app.get("/api/me")
def me(request: Request):
    user = require_user(request)
    return {"user_id": user.id, "nickname": user.nickname}


# ============================ Cartas ============================
@app.get("/api/cards")
def list_cards():
    return all_cards()


@app.get("/api/card-images")
def list_card_images():
    """Lista quais cartas têm imagem em /static/cards/. Cliente usa pra escolher
    entre mostrar a foto ou o fallback colorido — assim evitamos um monte de
    404 no console.
    """
    images_dir = STATIC_DIR / "cards"
    available: dict[str, str] = {}  # card_id -> "url"
    if images_dir.exists():
        for f in images_dir.iterdir():
            if f.is_file() and f.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
                available[f.stem] = f"/static/cards/{f.name}"
    heroes_dir = STATIC_DIR / "heroes"
    hero_avatars: dict[str, str] = {}
    if heroes_dir.exists():
        for f in heroes_dir.iterdir():
            if f.is_file() and f.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
                hero_avatars[f.stem.lower()] = f"/static/heroes/{f.name}"
    return {"cards": available, "heroes": hero_avatars}


# ============================ Decks ============================
def validate_deck(card_ids: list[str]) -> Optional[str]:
    """Retorna mensagem de erro ou None se OK."""
    if len(card_ids) != DECK_SIZE:
        return f"O deck deve ter exatamente {DECK_SIZE} cartas (você tem {len(card_ids)})"
    counts = Counter(card_ids)
    for cid, cnt in counts.items():
        card = get_card(cid)
        if card is None:
            return f"Carta inválida: {cid}"
        max_c = card_max_copies(cid)
        if cnt > max_c:
            return f"Máximo {max_c} cópias de '{card.get('name')}'"
    return None


@app.post("/api/decks")
def save_deck(payload: DeckIn, request: Request):
    user = require_user(request)
    err = validate_deck(payload.cards)
    if err:
        raise HTTPException(400, err)
    with get_session() as s:
        d = Deck(user_id=user.id, name=payload.name.strip()[:60] or "Deck",
                 cards_json=json.dumps(payload.cards))
        s.add(d)
        s.commit()
        s.refresh(d)
        return {"id": d.id, "name": d.name, "cards": payload.cards}


@app.get("/api/decks")
def list_decks(request: Request):
    user = require_user(request)
    with get_session() as s:
        decks = s.query(Deck).filter(Deck.user_id == user.id).order_by(Deck.created_at.desc()).all()
        return [{"id": d.id, "name": d.name, "cards": d.card_ids()} for d in decks]


@app.delete("/api/decks/{deck_id}")
def delete_deck(deck_id: int, request: Request):
    user = require_user(request)
    with get_session() as s:
        d = s.query(Deck).filter(Deck.id == deck_id, Deck.user_id == user.id).first()
        if d is None:
            raise HTTPException(404, "Deck não encontrado")
        s.delete(d)
        s.commit()
        return {"ok": True}


def get_deck_for_user(user_id: int, deck_id: int) -> Optional[list[str]]:
    with get_session() as s:
        d = s.query(Deck).filter(Deck.id == deck_id, Deck.user_id == user_id).first()
        if d is None:
            return None
        return d.card_ids()


# ============================ Lobby ============================
@app.post("/api/match/create")
def create_match(payload: CreateMatchIn, request: Request):
    user = require_user(request)
    deck = get_deck_for_user(user.id, payload.deck_id)
    if deck is None:
        raise HTTPException(404, "Deck não encontrado")
    err = validate_deck(deck)
    if err:
        raise HTTPException(400, f"Deck inválido: {err}")
    m = lobby.create_match(user.id, user.nickname, deck)
    return {"match_id": m.match_id, "code": m.code}


@app.post("/api/match/join")
def join_match(payload: JoinMatchIn, request: Request):
    user = require_user(request)
    deck = get_deck_for_user(user.id, payload.deck_id)
    if deck is None:
        raise HTTPException(404, "Deck não encontrado")
    err = validate_deck(deck)
    if err:
        raise HTTPException(400, f"Deck inválido: {err}")
    m = lobby.join(payload.code.strip(), user.id, user.nickname, deck)
    if m is None:
        raise HTTPException(400, "Sala não encontrada ou já cheia")
    return {"match_id": m.match_id, "code": m.code}


@app.get("/api/match/list")
def list_matches():
    return lobby.list_open_matches()


# ============================ WebSocket de partida ============================
@app.websocket("/ws/match/{match_id}")
async def match_ws(websocket: WebSocket, match_id: str, token: str):
    await websocket.accept()
    user = get_user_from_token(token)
    if user is None:
        await websocket.send_text(json.dumps({"type": "error", "message": "Token inválido"}))
        await websocket.close()
        return
    match = lobby.get(match_id)
    if match is None:
        await send_error(websocket, "Partida não encontrada")
        await websocket.close()
        return

    # determina player_id
    if user.id == match.host_user_id:
        player_id = 0
    elif user.id == match.guest_user_id:
        player_id = 1
    else:
        await send_error(websocket, "Você não está nesta partida")
        await websocket.close()
        return

    match.sockets[user.id] = websocket
    match.user_to_player[user.id] = player_id

    await websocket.send_text(json.dumps({
        "type": "joined",
        "your_player_id": player_id,
        "host_nickname": match.host_nickname,
        "guest_nickname": match.guest_nickname,
    }))

    await start_match_if_ready(match)

    try:
        while True:
            msg = await websocket.receive_text()
            try:
                data = json.loads(msg)
            except Exception:
                await send_error(websocket, "JSON inválido")
                continue
            await handle_action(match, user.id, player_id, data)
    except WebSocketDisconnect:
        match.sockets.pop(user.id, None)
        # notifica oponente
        for uid, ws in match.sockets.items():
            try:
                await ws.send_text(json.dumps({"type": "opponent_disconnected"}))
            except Exception:
                pass
        # se ninguém ficou e o jogo nem começou, remove
        if not match.sockets and not match.started:
            lobby.remove_match(match.match_id)


async def handle_action(match: Match, user_id: int, player_id: int, data: dict):
    if match.state is None:
        await send_error(match.sockets[user_id], "Jogo ainda não começou")
        return

    action = data.get("action")
    async with match.lock:
        if action == "mulligan":
            swap_ids = data.get("swap", [])
            if not isinstance(swap_ids, list):
                swap_ids = []
            engine.confirm_mulligan(match.state, player_id, swap_ids)
            await broadcast_state(match)
            return

        if action == "play_card":
            ok, msg = engine.play_card(
                match.state, player_id,
                data.get("hand_id"),
                chosen_target=data.get("target"),
                board_position=data.get("position"),
            )
            if not ok:
                await send_error(match.sockets[user_id], msg)
            await broadcast_state(match)
            return

        if action == "attack":
            ok, msg = engine.attack(
                match.state, player_id,
                data.get("attacker_id"),
                data.get("target_id"),
            )
            if not ok:
                await send_error(match.sockets[user_id], msg)
            await broadcast_state(match)
            return

        if action == "end_turn":
            engine.end_turn(match.state, player_id)
            await broadcast_state(match)
            return

        if action == "concede":
            match.state.phase = "ENDED"
            match.state.winner = 1 - player_id
            match.state.log_event({"type": "concede", "player": player_id})
            await broadcast_state(match)
            return

        await send_error(match.sockets[user_id], f"Ação desconhecida: {action}")


# Healthcheck para o Render
@app.get("/healthz")
def health():
    return {"ok": True}
