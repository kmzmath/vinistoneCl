"""
Engine principal do jogo. Encapsula o fluxo das partidas, valida ações dos jogadores
e dispara efeitos. Esta é a "fonte da verdade" do estado de cada partida.
"""
from __future__ import annotations
import random
from typing import Optional
from .state import (
    GameState, PlayerState, Minion, CardInHand, gen_id,
    STARTING_HEALTH, MAX_MANA, MAX_HAND_SIZE, MAX_BOARD_SIZE, DECK_SIZE,
    STARTING_HAND_FIRST, STARTING_HAND_SECOND,
)
from .cards import get_card, load_cards
from . import effects
from . import targeting


def new_game(player_a_name: str, deck_a: list[str],
             player_b_name: str, deck_b: list[str],
             seed: Optional[int] = None) -> GameState:
    """Cria um novo jogo. deck_a e deck_b são listas de card_ids (já validadas)."""
    load_cards()
    rng = random.Random(seed)

    # decide quem começa
    first = rng.randint(0, 1)

    p0 = PlayerState(player_id=0, name=player_a_name, deck=list(deck_a))
    p1 = PlayerState(player_id=1, name=player_b_name, deck=list(deck_b))
    rng.shuffle(p0.deck)
    rng.shuffle(p1.deck)

    state = GameState(
        game_id=gen_id("g_"),
        players=[p0, p1],
        current_player=first,
        turn_number=0,
        rng=rng,
        phase="MULLIGAN",
    )

    # mão inicial: primeiro jogador 3 cartas, segundo 4 cartas + a Moeda no início do jogo (turno 1)
    n_first = STARTING_HAND_FIRST
    n_second = STARTING_HAND_SECOND
    for _ in range(n_first):
        if state.players[first].deck:
            cid = state.players[first].deck.pop(0)
            state.players[first].hand.append(CardInHand(instance_id=gen_id("h_"), card_id=cid))
    second = 1 - first
    for _ in range(n_second):
        if state.players[second].deck:
            cid = state.players[second].deck.pop(0)
            state.players[second].hand.append(CardInHand(instance_id=gen_id("h_"), card_id=cid))

    state.log_event({"type": "game_start", "first_player": first})
    return state


def confirm_mulligan(state: GameState, player_id: int, swap_instance_ids: list[str]):
    """Troca cartas escolhidas no mulligan. Após ambos confirmarem, o jogo começa."""
    if state.phase != "MULLIGAN":
        return
    if state.mulligan_done[player_id]:
        return
    p = state.players[player_id]
    # remove as escolhidas e devolve ao deck
    swapped: list[CardInHand] = []
    new_hand: list[CardInHand] = []
    for c in p.hand:
        if c.instance_id in swap_instance_ids:
            swapped.append(c)
        else:
            new_hand.append(c)
    # adiciona swapped ao deck e embaralha
    for c in swapped:
        p.deck.append(c.card_id)
    state.rng.shuffle(p.deck)
    # compra novas
    for _ in range(len(swapped)):
        if p.deck:
            cid = p.deck.pop(0)
            new_hand.append(CardInHand(instance_id=gen_id("h_"), card_id=cid))
    p.hand = new_hand
    state.mulligan_done[player_id] = True
    state.log_event({"type": "mulligan_done", "player": player_id, "swapped": len(swapped)})

    if all(state.mulligan_done):
        # dá a Moeda pro segundo jogador e começa o turno 1
        second = 1 - state.current_player
        if len(state.players[second].hand) < MAX_HAND_SIZE:
            state.players[second].hand.append(CardInHand(instance_id=gen_id("h_"), card_id="coin"))
        start_turn(state)


def start_turn(state: GameState):
    state.phase = "PLAYING"
    state.turn_number += 1
    p = state.players[state.current_player]

    # ganha mana
    p.max_mana = min(MAX_MANA, p.max_mana + 1)
    p.mana = p.max_mana

    # destrava lacaios e remove freeze (regra simplificada: descongela no início do próprio turno
    # SE o lacaio não atacou no turno anterior; vamos simplificar: descongela sempre no início)
    for m in p.board:
        m.attacks_this_turn = 0
        m.summoning_sick = False
        if m.frozen:
            m.frozen = False
    p.hero_attacks_this_turn = 0
    p.hero_frozen = False

    # compra carta
    effects.draw_card(state, p, 1)

    # dispara START_OF_TURN
    for m in list(p.board):
        effects.fire_minion_trigger(state, m, "START_OF_TURN")
        effects.fire_minion_trigger(state, m, "ON_TURN_START")

    state.log_event({"type": "turn_start", "player": p.player_id, "turn": state.turn_number})

    cleanup(state)


def end_turn(state: GameState, player_id: int):
    if state.current_player != player_id or state.phase != "PLAYING":
        return False
    p = state.players[player_id]
    # dispara END_OF_TURN nos lacaios do jogador
    for m in list(p.board):
        effects.fire_minion_trigger(state, m, "END_OF_TURN")
        effects.fire_minion_trigger(state, m, "END_OF_YOUR_TURN")
        effects.fire_minion_trigger(state, m, "ON_END_TURN")

    cleanup(state)

    # passa o turno
    state.current_player = 1 - state.current_player
    start_turn(state)
    return True


def play_card(state: GameState, player_id: int, hand_instance_id: str,
              chosen_target: Optional[str] = None,
              board_position: Optional[int] = None) -> tuple[bool, str]:
    """Joga uma carta da mão. Retorna (sucesso, mensagem)."""
    if state.current_player != player_id or state.phase != "PLAYING":
        return False, "Não é seu turno"
    p = state.players[player_id]
    card_in_hand = next((c for c in p.hand if c.instance_id == hand_instance_id), None)
    if card_in_hand is None:
        return False, "Carta não está na mão"
    card = get_card(card_in_hand.card_id)
    if card is None:
        return False, "Carta inválida"

    cost = card_in_hand.cost_override if card_in_hand.cost_override is not None else card.get("cost", 0)
    if p.mana < cost:
        return False, f"Mana insuficiente ({p.mana}/{cost})"

    is_minion = card.get("type") == "MINION"
    if is_minion and len(p.board) >= MAX_BOARD_SIZE:
        return False, "Campo cheio"

    # valida alvo se necessário
    chosen_desc = targeting.needs_chosen_target(card)
    if chosen_desc is not None:
        # Se NÃO existem alvos válidos, a carta é jogada sem alvo:
        # o efeito de targeting vira no-op, mas o restante (entrar em campo,
        # gastar mana) acontece normalmente. Isso evita que cartas com efeito
        # condicional fiquem travadas na mão por falta de alvo.
        if not targeting.has_valid_chosen_target(state, chosen_desc, player_id):
            chosen_target = None  # força no-op no resolver
            state.log_event({
                "type": "no_targets_available",
                "card_name": card.get("name"),
            })
        else:
            if chosen_target is None:
                return False, "Esta carta exige um alvo"

    # paga mana e remove da mão
    p.mana -= cost
    p.hand.remove(card_in_hand)
    state.log_event({
        "type": "play_card",
        "player": player_id,
        "card_id": card.get("id"),
        "card_name": card.get("name"),
        "cost": cost,
    })

    if is_minion:
        atk = card.get("attack") or 0
        hp = card.get("health") or 1
        new_minion = Minion(
            instance_id=gen_id("m_"),
            card_id=card.get("id"),
            name=card.get("name"),
            attack=atk,
            health=hp,
            max_health=hp,
            tags=list(card.get("tags") or []),
            tribes=list(card.get("tribes") or []),
            effects=list(card.get("effects") or []),
            owner=player_id,
            divine_shield="DIVINE_SHIELD" in (card.get("tags") or []),
            summoning_sick=True,
        )
        if board_position is None or board_position < 0 or board_position > len(p.board):
            board_position = len(p.board)
        p.board.insert(board_position, new_minion)
        state.log_event({"type": "summon", "owner": player_id, "minion": new_minion.to_dict()})

        # dispara battlecry/ON_PLAY do próprio lacaio
        effects.resolve_card_effects(state, card, player_id, "ON_PLAY",
                                     source_minion=new_minion,
                                     chosen_target=chosen_target,
                                     is_spell=False)
        # triggers em outros lacaios: AFTER_FRIENDLY_MINION_PLAY / AFTER_YOU_PLAY_MINION
        for m in list(p.board):
            if m is new_minion:
                continue
            effects.fire_minion_trigger(state, m, "AFTER_FRIENDLY_MINION_PLAY",
                                        extra_ctx={"played_minion": new_minion.instance_id})
            effects.fire_minion_trigger(state, m, "ON_FRIENDLY_MINION_PLAYED",
                                        extra_ctx={"played_minion": new_minion.instance_id})
            effects.fire_minion_trigger(state, m, "AFTER_YOU_PLAY_MINION",
                                        extra_ctx={"played_minion": new_minion.instance_id})

    else:  # SPELL
        effects.resolve_card_effects(state, card, player_id, "ON_PLAY",
                                     source_minion=None,
                                     chosen_target=chosen_target,
                                     is_spell=True)
        # dispara em lacaios: AFTER_YOU_PLAY_CARD / OPPONENT_SPELL_PLAYED no oponente
        for m in list(p.board):
            effects.fire_minion_trigger(state, m, "AFTER_YOU_PLAY_CARD",
                                        extra_ctx={"card_type": "SPELL"})
        for m in list(state.opponent_of(player_id).board):
            effects.fire_minion_trigger(state, m, "OPPONENT_SPELL_PLAYED")

    cleanup(state)
    return True, "OK"


def attack(state: GameState, player_id: int, attacker_instance_id: str,
           target_id: str) -> tuple[bool, str]:
    """attacker_instance_id é id de minion. target_id pode ser 'hero:0', 'hero:1' ou id de minion."""
    if state.current_player != player_id or state.phase != "PLAYING":
        return False, "Não é seu turno"
    p = state.players[player_id]
    foe = state.opponent_of(player_id)

    # localiza atacante
    attacker = next((m for m in p.board if m.instance_id == attacker_instance_id), None)
    if attacker is None:
        return False, "Atacante inválido"
    if not attacker.can_attack():
        return False, "Lacaio não pode atacar agora"

    # localiza alvo
    if target_id.startswith("hero:"):
        target_pid = int(target_id.split(":")[1])
        if target_pid == player_id:
            return False, "Não pode atacar próprio herói"
        target = foe
    else:
        tgt = state.find_minion(target_id)
        if tgt is None:
            return False, "Alvo inválido"
        target_minion, target_owner = tgt
        if target_owner == player_id:
            return False, "Não pode atacar próprios lacaios"
        target = target_minion

    # valida TAUNT no inimigo: se houver lacaio com TAUNT, deve atacar ele primeiro
    enemy_taunts = [m for m in foe.board if m.has_tag("TAUNT") and not m.has_tag("STEALTH")]
    if enemy_taunts:
        if isinstance(target, PlayerState):
            return False, "Há lacaios com Provocar"
        if isinstance(target, Minion) and not target.has_tag("TAUNT"):
            return False, "Há lacaios com Provocar"

    # valida STEALTH no alvo
    if isinstance(target, Minion) and target.has_tag("STEALTH"):
        return False, "Lacaio camuflado não pode ser atacado"

    # Rush não pode atacar herói no turno em que entra
    if isinstance(target, PlayerState):
        if not attacker.can_attack_hero():
            return False, "Lacaio com Investida (Rush) não pode atacar heróis no turno em que entra"

    # valida imune
    if isinstance(target, Minion) and target.immune:
        return False, "Alvo imune"
    if isinstance(target, PlayerState) and target.hero_immune:
        return False, "Herói imune"

    # quebra stealth do atacante
    if attacker.has_tag("STEALTH"):
        attacker.tags.remove("STEALTH")

    # aplica dano em ambos os lados (lacaio vs lacaio: troca dano simultânea)
    attacker_atk = attacker.attack
    if isinstance(target, Minion):
        target_atk = target.attack
        # atacante sofre dano da defesa
        effects.damage_character(state, target, attacker_atk, source_owner=player_id,
                                 source_minion=attacker)
        effects.damage_character(state, attacker, target_atk, source_owner=foe.player_id,
                                 source_minion=target)
        state.log_event({
            "type": "attack",
            "attacker": attacker.instance_id,
            "target": target.instance_id,
        })
    else:  # herói
        effects.damage_character(state, target, attacker_atk, source_owner=player_id,
                                 source_minion=attacker)
        state.log_event({
            "type": "attack",
            "attacker": attacker.instance_id,
            "target": f"hero:{target.player_id}",
        })

    attacker.attacks_this_turn += 1

    # triggers AFTER_ATTACK
    effects.fire_minion_trigger(state, attacker, "AFTER_ATTACK")
    if isinstance(target, Minion):
        effects.fire_minion_trigger(state, target, "ON_ATTACK_MINION")

    cleanup(state)
    return True, "OK"


def cleanup(state: GameState):
    """Remove lacaios mortos, dispara deathrattles, checa fim de jogo. Pode iterar."""
    iterations = 0
    while iterations < 50:
        iterations += 1
        # coleta mortos
        dead: list[tuple[Minion, int]] = []
        for p in state.players:
            for m in list(p.board):
                if m.health <= 0:
                    dead.append((m, p.player_id))
        if not dead:
            break
        # processa deathrattles em ordem
        for minion, owner in dead:
            # remove do campo
            owner_p = state.players[owner]
            if minion in owner_p.board:
                owner_p.board.remove(minion)
            state.log_event({"type": "death", "minion": minion.instance_id, "owner": owner})
            # ON_DEATH
            effects.fire_minion_trigger(state, minion, "ON_DEATH")

    # checa fim de jogo
    p0_dead = state.players[0].is_dead()
    p1_dead = state.players[1].is_dead()
    if p0_dead and p1_dead:
        state.phase = "ENDED"
        state.winner = -1
        state.log_event({"type": "game_end", "winner": -1})
    elif p0_dead:
        state.phase = "ENDED"
        state.winner = 1
        state.log_event({"type": "game_end", "winner": 1})
    elif p1_dead:
        state.phase = "ENDED"
        state.winner = 0
        state.log_event({"type": "game_end", "winner": 0})


# ======================= AÇÕES LEGAIS (pra UI / IA) =======================

def list_playable_cards(state: GameState, player_id: int) -> list[str]:
    """Retorna instance_ids de cartas que o jogador pode jogar agora."""
    if state.current_player != player_id or state.phase != "PLAYING":
        return []
    p = state.players[player_id]
    out = []
    for c in p.hand:
        card = get_card(c.card_id)
        if not card:
            continue
        cost = c.cost_override if c.cost_override is not None else card.get("cost", 0)
        if p.mana < cost:
            continue
        if card.get("type") == "MINION" and len(p.board) >= MAX_BOARD_SIZE:
            continue
        chosen_desc = targeting.needs_chosen_target(card)
        if chosen_desc and not targeting.has_valid_chosen_target(state, chosen_desc, player_id):
            if card.get("type") == "SPELL":
                continue
        out.append(c.instance_id)
    return out


def list_legal_attack_targets(state: GameState, player_id: int,
                               attacker_id: str) -> list[str]:
    if state.current_player != player_id or state.phase != "PLAYING":
        return []
    p = state.players[player_id]
    foe = state.opponent_of(player_id)
    attacker = next((m for m in p.board if m.instance_id == attacker_id), None)
    if not attacker or not attacker.can_attack():
        return []

    enemy_taunts = [m for m in foe.board if m.has_tag("TAUNT") and not m.has_tag("STEALTH")]
    targets = []
    if enemy_taunts:
        for m in enemy_taunts:
            targets.append(m.instance_id)
    else:
        for m in foe.board:
            if m.has_tag("STEALTH"):
                continue
            if m.immune:
                continue
            targets.append(m.instance_id)
        if attacker.can_attack_hero() and not foe.hero_immune:
            targets.append(f"hero:{foe.player_id}")
    return targets
