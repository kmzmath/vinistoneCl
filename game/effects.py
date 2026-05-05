"""
Resolver de efeitos. Cada 'action' é um handler registrado.
Adicione novos handlers conforme implementa as ações faltantes.
"""
from __future__ import annotations
from typing import Callable, Optional
from .state import GameState, Minion, PlayerState, CardInHand, gen_id, MAX_HAND_SIZE, MAX_BOARD_SIZE
from .cards import get_card
from . import targeting

# Registry de handlers
HANDLERS: dict[str, Callable] = {}
# Lista das ações que não temos handler ainda (pra registrar warnings)
UNIMPLEMENTED_ACTIONS: set[str] = set()


def handler(action_name: str):
    def deco(fn):
        HANDLERS[action_name] = fn
        return fn
    return deco


def damage_character(state: GameState, target, amount: int, source_owner: int,
                     source_minion: Optional[Minion] = None,
                     is_spell: bool = False) -> int:
    """Aplica dano a um lacaio ou herói. Retorna dano realmente aplicado."""
    if amount <= 0:
        return 0

    if isinstance(target, Minion):
        if target.immune:
            return 0
        if is_spell and target.has_tag("SPELL_TARGET_IMMUNITY"):
            return 0
        if target.divine_shield and not target.silenced:
            target.divine_shield = False
            state.log_event({"type": "divine_shield_break", "minion": target.instance_id})
            return 0
        target.health -= amount
        state.log_event({
            "type": "damage",
            "target_kind": "minion",
            "target_id": target.instance_id,
            "amount": amount,
        })
        # POISONOUS: se source é minion e causou dano > 0, mata
        if source_minion and not source_minion.silenced and source_minion.has_tag("POISONOUS"):
            if target.health > 0:
                target.health = 0
                state.log_event({"type": "poison_kill", "minion": target.instance_id})
        # LIFESTEAL no source
        if source_minion and not source_minion.silenced and source_minion.has_tag("LIFESTEAL"):
            heal_character(state, state.player_at(source_minion.owner), amount)
        return amount

    if isinstance(target, PlayerState):
        if target.hero_immune:
            return 0
        # absorve armadura primeiro
        absorbed = min(target.hero_armor, amount)
        target.hero_armor -= absorbed
        remaining = amount - absorbed
        target.hero_health -= remaining
        state.log_event({
            "type": "damage",
            "target_kind": "hero",
            "target_id": target.player_id,
            "amount": amount,
            "armor_absorbed": absorbed,
        })
        if source_minion and not source_minion.silenced and source_minion.has_tag("LIFESTEAL"):
            heal_character(state, state.player_at(source_minion.owner), amount)
        return amount

    return 0


def heal_character(state: GameState, target, amount: int) -> int:
    if amount <= 0:
        return 0
    if isinstance(target, Minion):
        before = target.health
        target.health = min(target.max_health, target.health + amount)
        healed = target.health - before
        if healed > 0:
            state.log_event({
                "type": "heal", "target_kind": "minion",
                "target_id": target.instance_id, "amount": healed,
            })
        return healed
    if isinstance(target, PlayerState):
        before = target.hero_health
        target.hero_health = min(target.hero_max_health, target.hero_health + amount)
        healed = target.hero_health - before
        if healed > 0:
            state.log_event({
                "type": "heal", "target_kind": "hero",
                "target_id": target.player_id, "amount": healed,
            })
        return healed
    return 0


def draw_card(state: GameState, player: PlayerState, n: int = 1):
    """Compra n cartas. Aplica fadiga se deck vazio."""
    for _ in range(n):
        if not player.deck:
            player.fatigue_counter += 1
            dmg = player.fatigue_counter
            damage_character(state, player, dmg, source_owner=player.player_id)
            state.log_event({"type": "fatigue", "player": player.player_id, "amount": dmg})
            continue
        card_id = player.deck.pop(0)
        if len(player.hand) >= MAX_HAND_SIZE:
            state.log_event({"type": "burn", "player": player.player_id, "card_id": card_id})
            continue
        new_card = CardInHand(instance_id=gen_id("h_"), card_id=card_id)
        player.hand.append(new_card)
        state.log_event({"type": "draw", "player": player.player_id, "instance_id": new_card.instance_id})


def summon_minion_from_card(state: GameState, owner: int, card_id: str,
                             position: Optional[int] = None,
                             stat_override: Optional[tuple[int, int]] = None) -> Optional[Minion]:
    """Cria um lacaio a partir de um card_id e o coloca em campo."""
    p = state.player_at(owner)
    if len(p.board) >= MAX_BOARD_SIZE:
        return None
    card = get_card(card_id)
    if card is None or card.get("type") != "MINION":
        return None
    atk = card.get("attack") or 0
    hp = card.get("health") or 1
    if stat_override:
        atk, hp = stat_override
    minion = Minion(
        instance_id=gen_id("m_"),
        card_id=card_id,
        name=card.get("name", card_id),
        attack=atk,
        health=hp,
        max_health=hp,
        tags=list(card.get("tags") or []),
        tribes=list(card.get("tribes") or []),
        effects=list(card.get("effects") or []),
        owner=owner,
        divine_shield="DIVINE_SHIELD" in (card.get("tags") or []),
        summoning_sick=True,
    )
    if position is None or position < 0 or position > len(p.board):
        position = len(p.board)
    p.board.insert(position, minion)
    state.log_event({
        "type": "summon", "owner": owner, "minion": minion.to_dict()
    })
    return minion


# ======================= HANDLERS DE AÇÃO =======================

@handler("DAMAGE")
def _damage(state, eff, source_owner, source_minion, ctx):
    amount = eff.get("amount", 0)
    targets = targeting.resolve_targets(state, eff.get("target") or {}, source_owner,
                                        source_minion, ctx.get("chosen_target"))
    is_spell = ctx.get("is_spell", False)
    for t in targets:
        damage_character(state, t, amount, source_owner, source_minion, is_spell=is_spell)


@handler("HEAL")
def _heal(state, eff, source_owner, source_minion, ctx):
    amount = eff.get("amount", 0)
    targets = targeting.resolve_targets(state, eff.get("target") or {}, source_owner,
                                        source_minion, ctx.get("chosen_target"))
    for t in targets:
        heal_character(state, t, amount)


@handler("HEAL_FULL")
def _heal_full(state, eff, source_owner, source_minion, ctx):
    targets = targeting.resolve_targets(state, eff.get("target") or {}, source_owner,
                                        source_minion, ctx.get("chosen_target"))
    for t in targets:
        if isinstance(t, Minion):
            heal_character(state, t, t.max_health)
        elif isinstance(t, PlayerState):
            heal_character(state, t, t.hero_max_health)


@handler("DRAW_CARD")
def _draw(state, eff, source_owner, source_minion, ctx):
    n = eff.get("amount", 1)
    targets = targeting.resolve_targets(state, eff.get("target") or {}, source_owner,
                                        source_minion, ctx.get("chosen_target"))
    if not targets:
        targets = [state.player_at(source_owner)]
    for t in targets:
        if isinstance(t, PlayerState):
            draw_card(state, t, n)


@handler("BUFF_ATTACK")
def _buff_attack(state, eff, source_owner, source_minion, ctx):
    amount = eff.get("amount", 0)
    targets = targeting.resolve_targets(state, eff.get("target") or {}, source_owner,
                                        source_minion, ctx.get("chosen_target"))
    for t in targets:
        if isinstance(t, Minion):
            t.attack += amount
            state.log_event({"type": "buff", "minion": t.instance_id,
                             "attack_delta": amount})


@handler("BUFF_HEALTH")
def _buff_health(state, eff, source_owner, source_minion, ctx):
    amount = eff.get("amount", 0)
    targets = targeting.resolve_targets(state, eff.get("target") or {}, source_owner,
                                        source_minion, ctx.get("chosen_target"))
    for t in targets:
        if isinstance(t, Minion):
            t.health += amount
            t.max_health += amount
            state.log_event({"type": "buff", "minion": t.instance_id,
                             "health_delta": amount})


@handler("BUFF_STATS")
def _buff_stats(state, eff, source_owner, source_minion, ctx):
    atk = eff.get("attack", 0)
    hp = eff.get("health", 0)
    targets = targeting.resolve_targets(state, eff.get("target") or {}, source_owner,
                                        source_minion, ctx.get("chosen_target"))
    for t in targets:
        if isinstance(t, Minion):
            t.attack += atk
            t.health += hp
            t.max_health += hp
            state.log_event({"type": "buff", "minion": t.instance_id,
                             "attack_delta": atk, "health_delta": hp})


@handler("DESTROY")
def _destroy(state, eff, source_owner, source_minion, ctx):
    targets = targeting.resolve_targets(state, eff.get("target") or {}, source_owner,
                                        source_minion, ctx.get("chosen_target"))
    for t in targets:
        if isinstance(t, Minion):
            t.health = 0
            state.log_event({"type": "destroy", "minion": t.instance_id})


@handler("ADD_TAG")
def _add_tag(state, eff, source_owner, source_minion, ctx):
    tag = eff.get("tag")
    if not tag:
        return
    targets = targeting.resolve_targets(state, eff.get("target") or {}, source_owner,
                                        source_minion, ctx.get("chosen_target"))
    for t in targets:
        if isinstance(t, Minion) and tag not in t.tags:
            t.tags.append(tag)
            if tag == "DIVINE_SHIELD":
                t.divine_shield = True


@handler("ADD_TAGS")
def _add_tags(state, eff, source_owner, source_minion, ctx):
    tags = eff.get("tags") or []
    targets = targeting.resolve_targets(state, eff.get("target") or {}, source_owner,
                                        source_minion, ctx.get("chosen_target"))
    for t in targets:
        if isinstance(t, Minion):
            for tag in tags:
                if tag not in t.tags:
                    t.tags.append(tag)
            if "DIVINE_SHIELD" in tags:
                t.divine_shield = True


@handler("REMOVE_TAG")
def _remove_tag(state, eff, source_owner, source_minion, ctx):
    tag = eff.get("tag")
    targets = targeting.resolve_targets(state, eff.get("target") or {}, source_owner,
                                        source_minion, ctx.get("chosen_target"))
    for t in targets:
        if isinstance(t, Minion) and tag in t.tags:
            t.tags.remove(tag)


@handler("SILENCE")
def _silence(state, eff, source_owner, source_minion, ctx):
    targets = targeting.resolve_targets(state, eff.get("target") or {}, source_owner,
                                        source_minion, ctx.get("chosen_target"))
    for t in targets:
        if isinstance(t, Minion):
            t.silenced = True
            t.divine_shield = False
            t.frozen = False
            t.cant_attack = False
            t.immune = False
            state.log_event({"type": "silence", "minion": t.instance_id})


@handler("FREEZE")
def _freeze(state, eff, source_owner, source_minion, ctx):
    targets = targeting.resolve_targets(state, eff.get("target") or {}, source_owner,
                                        source_minion, ctx.get("chosen_target"))
    for t in targets:
        if isinstance(t, Minion):
            t.frozen = True
        elif isinstance(t, PlayerState):
            t.hero_frozen = True


@handler("SUMMON")
def _summon(state, eff, source_owner, source_minion, ctx):
    card_data = eff.get("card") or {}
    card_id = card_data.get("id")
    n = eff.get("amount", 1)
    if not card_id:
        return
    for _ in range(n):
        summon_minion_from_card(state, source_owner, card_id)


@handler("SUMMON_TOKEN")
def _summon_token(state, eff, source_owner, source_minion, ctx):
    card_data = eff.get("card") or {}
    card_id = card_data.get("id")
    n = eff.get("amount", 1)
    if not card_id:
        return
    for _ in range(n):
        summon_minion_from_card(state, source_owner, card_id)


@handler("SUMMON_COPY")
def _summon_copy(state, eff, source_owner, source_minion, ctx):
    if not source_minion:
        return
    summon_minion_from_card(state, source_owner, source_minion.card_id)


@handler("ADD_CARD_TO_HAND")
def _add_card_hand(state, eff, source_owner, source_minion, ctx):
    card_data = eff.get("card") or {}
    card_id = card_data.get("id")
    n = eff.get("amount", 1)
    if not card_id:
        return
    targets = targeting.resolve_targets(state, eff.get("target") or {}, source_owner,
                                        source_minion, ctx.get("chosen_target"))
    if not targets:
        targets = [state.player_at(source_owner)]
    for t in targets:
        if isinstance(t, PlayerState):
            for _ in range(n):
                if len(t.hand) < MAX_HAND_SIZE:
                    new_card = CardInHand(instance_id=gen_id("h_"), card_id=card_id)
                    t.hand.append(new_card)


@handler("DISCARD_CARD")
def _discard(state, eff, source_owner, source_minion, ctx):
    n = eff.get("amount", 1)
    p = state.player_at(source_owner)
    for _ in range(n):
        if not p.hand:
            return
        idx = state.rng.randrange(len(p.hand))
        discarded = p.hand.pop(idx)
        state.log_event({"type": "discard", "player": p.player_id,
                         "instance_id": discarded.instance_id})


@handler("GAIN_TEMP_MANA")
def _gain_temp_mana(state, eff, source_owner, source_minion, ctx):
    amount = eff.get("amount", 1)
    p = state.player_at(source_owner)
    p.mana = min(p.mana + amount, 10)


@handler("SHUFFLE_DECK")
def _shuffle(state, eff, source_owner, source_minion, ctx):
    targets = targeting.resolve_targets(state, eff.get("target") or {}, source_owner,
                                        source_minion, ctx.get("chosen_target"))
    if not targets:
        targets = [state.player_at(source_owner)]
    for t in targets:
        if isinstance(t, PlayerState):
            state.rng.shuffle(t.deck)


@handler("CONDITIONAL_EFFECTS")
def _conditional(state, eff, source_owner, source_minion, ctx):
    """Aplica efeitos aninhados se a condição for satisfeita."""
    cond = eff.get("condition") or {}
    if not check_condition(state, cond, source_owner, source_minion):
        return
    for sub in eff.get("effects") or []:
        resolve_effect(state, sub, source_owner, source_minion, ctx)


@handler("SEQUENCE")
def _sequence(state, eff, source_owner, source_minion, ctx):
    for sub in eff.get("effects") or []:
        resolve_effect(state, sub, source_owner, source_minion, ctx)


def check_condition(state, cond: dict, source_owner: int,
                    source_minion: Optional[Minion]) -> bool:
    ctype = cond.get("type")
    me = state.player_at(source_owner)
    foe = state.opponent_of(source_owner)

    if ctype == "FRIENDLY_MINION_TRIBE_EXISTS":
        tribe = cond.get("tribe")
        exclude_self = cond.get("exclude_self", False)
        for m in me.board:
            if exclude_self and m is source_minion:
                continue
            if tribe in m.tribes:
                return True
        return False
    if ctype == "FRIENDLY_MINION_COUNT_GTE":
        return len(me.board) >= cond.get("amount", 0)
    if ctype == "ENEMY_MINION_COUNT_GTE":
        return len(foe.board) >= cond.get("amount", 0)
    if ctype == "HAND_SIZE_GTE":
        return len(me.hand) >= cond.get("amount", 0)
    # default: condições não tratadas falham silenciosamente como False
    return False


# ======================= RESOLVE GENÉRICO =======================

def resolve_effect(state: GameState, eff: dict, source_owner: int,
                   source_minion: Optional[Minion], ctx: dict):
    """Resolve um efeito (dict com 'action')."""
    action = eff.get("action")
    if not action:
        return
    h = HANDLERS.get(action)
    if h is None:
        UNIMPLEMENTED_ACTIONS.add(action)
        state.log_event({"type": "unimplemented_action", "action": action})
        return
    h(state, eff, source_owner, source_minion, ctx)


def resolve_card_effects(state: GameState, card: dict, source_owner: int,
                         trigger: str, source_minion: Optional[Minion] = None,
                         chosen_target: Optional[str] = None,
                         is_spell: bool = False):
    """Resolve todos os efeitos da carta que correspondem ao trigger dado."""
    ctx = {"chosen_target": chosen_target, "is_spell": is_spell}
    for eff in card.get("effects") or []:
        if eff.get("trigger") == trigger:
            resolve_effect(state, eff, source_owner, source_minion, ctx)


def fire_minion_trigger(state: GameState, minion: Minion, trigger: str,
                        extra_ctx: Optional[dict] = None):
    """Dispara triggers passivos de um lacaio (ex: ON_DEATH, AFTER_FRIENDLY_MINION_PLAY)."""
    if minion.silenced:
        return
    ctx = {"chosen_target": None, "is_spell": False}
    if extra_ctx:
        ctx.update(extra_ctx)
    for eff in minion.effects:
        if eff.get("trigger") == trigger:
            resolve_effect(state, eff, minion.owner, minion, ctx)
