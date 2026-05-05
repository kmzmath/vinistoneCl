"""
Estado do jogo: classes que representam o mundo do jogo em um momento específico.
Isso é o "modelo" puro - sem lógica de regras complexa.
"""
from __future__ import annotations
import random
import uuid
from dataclasses import dataclass, field
from typing import Optional


# ======================== CONSTANTES ========================
STARTING_HEALTH = 30
MAX_MANA = 10
MAX_HAND_SIZE = 10
MAX_BOARD_SIZE = 7
DECK_SIZE = 30
STARTING_HAND_FIRST = 3
STARTING_HAND_SECOND = 4  # segundo jogador compra 1 a mais (fairness)
FATIGUE_START = 1  # dano por fadiga começa em 1


@dataclass
class Minion:
    """Lacaio em campo. Cada instância tem um id único pra referenciar via rede."""
    instance_id: str
    card_id: str
    name: str
    attack: int
    health: int
    max_health: int
    tags: list[str] = field(default_factory=list)
    tribes: list[str] = field(default_factory=list)
    effects: list[dict] = field(default_factory=list)
    # Estado durante o turno
    attacks_this_turn: int = 0
    summoning_sick: bool = True  # acabou de entrar em campo, não pode atacar
    divine_shield: bool = False
    frozen: bool = False
    silenced: bool = False
    cant_attack: bool = False
    immune: bool = False
    owner: int = 0  # 0 ou 1

    def has_tag(self, tag: str) -> bool:
        if self.silenced:
            return False
        return tag in self.tags

    def can_attack(self) -> bool:
        if self.cant_attack or self.frozen or self.attack <= 0:
            return False
        max_attacks = 2 if self.has_tag("WINDFURY") else 1
        if self.attacks_this_turn >= max_attacks:
            return False
        # Charge / Rush podem atacar no turno em que entram
        if self.summoning_sick:
            return self.has_tag("CHARGE") or self.has_tag("RUSH")
        return True

    def can_attack_hero(self) -> bool:
        """RUSH não pode atacar herói no turno que entra. CHARGE pode."""
        if not self.can_attack():
            return False
        if self.summoning_sick and self.has_tag("RUSH") and not self.has_tag("CHARGE"):
            return False
        return True

    def to_dict(self) -> dict:
        return {
            "instance_id": self.instance_id,
            "card_id": self.card_id,
            "name": self.name,
            "attack": self.attack,
            "health": self.health,
            "max_health": self.max_health,
            "tags": list(self.tags),
            "tribes": list(self.tribes),
            "summoning_sick": self.summoning_sick,
            "attacks_this_turn": self.attacks_this_turn,
            "divine_shield": self.divine_shield,
            "frozen": self.frozen,
            "silenced": self.silenced,
            "immune": self.immune,
            "cant_attack": self.cant_attack,
            "owner": self.owner,
            # Calculados — cliente usa pra decidir quando mostrar borda verde "pode atacar"
            "can_attack": self.can_attack(),
            "can_attack_hero": self.can_attack_hero(),
            # Lista de keywords ativas (visíveis), considerando silence
            "keywords": [] if self.silenced else [
                t for t in self.tags
                if t in ("TAUNT", "DIVINE_SHIELD", "STEALTH", "LIFESTEAL",
                         "POISONOUS", "WINDFURY", "CHARGE", "RUSH",
                         "DEATHRATTLE", "BATTLECRY")
            ],
        }


@dataclass
class CardInHand:
    """Carta na mão. Carrega card_id pra resolver o template."""
    instance_id: str
    card_id: str
    cost_override: Optional[int] = None  # se não None, usa este custo

    def to_dict(self, hidden: bool = False) -> dict:
        if hidden:
            return {"instance_id": self.instance_id, "hidden": True}
        return {
            "instance_id": self.instance_id,
            "card_id": self.card_id,
            "cost_override": self.cost_override,
            "hidden": False,
        }


@dataclass
class PlayerState:
    player_id: int  # 0 ou 1
    name: str
    hero_health: int = STARTING_HEALTH
    hero_armor: int = 0
    hero_max_health: int = STARTING_HEALTH
    mana: int = 0
    max_mana: int = 0
    deck: list[str] = field(default_factory=list)  # lista de card_ids
    hand: list[CardInHand] = field(default_factory=list)
    board: list[Minion] = field(default_factory=list)
    fatigue_counter: int = 0
    hero_attack: int = 0
    hero_attacks_this_turn: int = 0
    hero_immune: bool = False
    hero_frozen: bool = False

    def is_dead(self) -> bool:
        return self.hero_health <= 0

    def to_dict(self, hide_hand: bool = False) -> dict:
        return {
            "player_id": self.player_id,
            "name": self.name,
            "hero_health": self.hero_health,
            "hero_armor": self.hero_armor,
            "hero_max_health": self.hero_max_health,
            "mana": self.mana,
            "max_mana": self.max_mana,
            "hand": [c.to_dict(hidden=hide_hand) for c in self.hand],
            "hand_size": len(self.hand),
            "deck_size": len(self.deck),
            "board": [m.to_dict() for m in self.board],
            "hero_attack": self.hero_attack,
            "hero_immune": self.hero_immune,
            "hero_frozen": self.hero_frozen,
        }


@dataclass
class GameState:
    """Estado completo do jogo."""
    game_id: str
    players: list[PlayerState]
    current_player: int = 0
    turn_number: int = 0
    rng: random.Random = field(default_factory=random.Random)
    # log de eventos (visível pra ambos)
    event_log: list[dict] = field(default_factory=list)
    winner: Optional[int] = None  # None=jogando, -1=empate, 0/1=vencedor
    phase: str = "WAITING"  # WAITING, MULLIGAN, PLAYING, ENDED
    # mulligan: cada jogador retorna cartas que não quer
    mulligan_done: list[bool] = field(default_factory=lambda: [False, False])

    def opponent_of(self, player_id: int) -> PlayerState:
        return self.players[1 - player_id]

    def player_at(self, player_id: int) -> PlayerState:
        return self.players[player_id]

    def all_minions(self) -> list[Minion]:
        return [m for p in self.players for m in p.board]

    def find_minion(self, instance_id: str) -> Optional[tuple[Minion, int]]:
        """Retorna (minion, player_id) ou None."""
        for p in self.players:
            for m in p.board:
                if m.instance_id == instance_id:
                    return (m, p.player_id)
        return None

    def to_dict(self, viewer_id: int) -> dict:
        """Serializa o estado pra um jogador específico, escondendo info privada."""
        return {
            "game_id": self.game_id,
            "current_player": self.current_player,
            "turn_number": self.turn_number,
            "winner": self.winner,
            "phase": self.phase,
            "viewer_id": viewer_id,
            "you": self.players[viewer_id].to_dict(hide_hand=False),
            "opponent": self.players[1 - viewer_id].to_dict(hide_hand=True),
            "log": self.event_log[-50:],  # últimos 50 eventos
        }

    def log_event(self, event: dict):
        self.event_log.append(event)


def gen_id(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex[:8]}"
