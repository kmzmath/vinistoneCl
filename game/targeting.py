"""
Sistema de targeting. Resolve descrições de "target" em listas de entidades concretas.

Modos de target suportados (subset prático dos usados nas cartas):
- SELF: o próprio lacaio que disparou o efeito (para minions)
- SELF_PLAYER: o jogador dono do efeito
- OPPONENT_PLAYER: o jogador adversário
- SELF_HERO: herói do dono
- OPPONENT_HERO: herói adversário
- ALL_FRIENDLY_MINIONS / ALL_ENEMY_MINIONS / ALL_MINIONS
- ALL_OTHER_FRIENDLY_MINIONS
- ALL_CHARACTERS / ALL_ENEMIES
- RANDOM_ENEMY_MINION / RANDOM_FRIENDLY_MINION / RANDOM_MINION
- RANDOM_ENEMY_CHARACTER
- CHOSEN: o usuário deve escolher um alvo (com filtros em "valid")
- SELF_DECK / SELF_DECK_TOP / OPPONENT_DECK
- SELF_HAND / OPPONENT_HAND
"""
from __future__ import annotations
from typing import Optional
from .state import GameState, Minion, PlayerState


def is_valid_target(state: GameState, target_desc: dict, candidate, source_owner: int,
                    source_minion: Optional[Minion] = None) -> bool:
    """Verifica se um candidato concreto satisfaz o filtro 'valid' do target."""
    valid = target_desc.get("valid") or []
    if not valid:
        return True

    if isinstance(candidate, Minion):
        m = candidate
        for v in valid:
            if v == "FRIENDLY_MINION" and m.owner == source_owner:
                return True
            if v == "ENEMY_MINION" and m.owner != source_owner:
                return True
            if v == "ANY_MINION":
                return True
            if v == "OTHER_FRIENDLY_MINION" and m.owner == source_owner and m is not source_minion:
                return True
        return False

    if isinstance(candidate, PlayerState):
        for v in valid:
            if v == "FRIENDLY_HERO" and candidate.player_id == source_owner:
                return True
            if v == "ENEMY_HERO" and candidate.player_id != source_owner:
                return True
            if v == "ANY_HERO":
                return True
        return False

    return False


def resolve_targets(state: GameState, target_desc: dict, source_owner: int,
                    source_minion: Optional[Minion] = None,
                    chosen_target_id: Optional[str] = None) -> list:
    """
    Retorna lista de entidades alvo (Minion ou PlayerState).
    Para CHOSEN, usa chosen_target_id que vem do cliente.
    """
    if not target_desc:
        return []
    mode = target_desc.get("mode", "")
    me = state.player_at(source_owner)
    foe = state.opponent_of(source_owner)

    if mode == "SELF":
        return [source_minion] if source_minion else []
    if mode == "SELF_PLAYER":
        return [me]
    if mode == "OPPONENT_PLAYER":
        return [foe]
    if mode == "SELF_HERO":
        return [me]
    if mode == "OPPONENT_HERO":
        return [foe]
    if mode == "ALL_FRIENDLY_MINIONS":
        return list(me.board)
    if mode == "ALL_OTHER_FRIENDLY_MINIONS":
        return [m for m in me.board if m is not source_minion]
    if mode == "ALL_ENEMY_MINIONS":
        return list(foe.board)
    if mode == "ALL_MINIONS":
        return list(me.board) + list(foe.board)
    if mode == "ALL_OTHER_MINIONS":
        return [m for m in me.board if m is not source_minion] + list(foe.board)
    if mode == "ALL_CHARACTERS":
        return [me, foe] + list(me.board) + list(foe.board)
    if mode == "ALL_ENEMIES":
        return [foe] + list(foe.board)

    if mode == "RANDOM_ENEMY_MINION":
        if foe.board:
            return [state.rng.choice(foe.board)]
        return []
    if mode == "RANDOM_FRIENDLY_MINION":
        pool = [m for m in me.board if m is not source_minion]
        if pool:
            return [state.rng.choice(pool)]
        return []
    if mode == "RANDOM_MINION":
        pool = state.all_minions()
        if pool:
            return [state.rng.choice(pool)]
        return []
    if mode == "RANDOM_ENEMY_CHARACTER":
        pool = [foe] + list(foe.board)
        return [state.rng.choice(pool)] if pool else []

    if mode == "CHOSEN":
        if chosen_target_id is None:
            return []
        # busca lacaio
        found = state.find_minion(chosen_target_id)
        if found:
            m, _ = found
            if is_valid_target(state, target_desc, m, source_owner, source_minion):
                return [m]
            return []
        # busca herói
        if chosen_target_id == f"hero:{me.player_id}":
            return [me] if is_valid_target(state, target_desc, me, source_owner, source_minion) else []
        if chosen_target_id == f"hero:{foe.player_id}":
            return [foe] if is_valid_target(state, target_desc, foe, source_owner, source_minion) else []
        return []

    # Não tratados aqui: SELF_DECK, SELF_HAND etc são tratados pelas próprias actions
    return []


def needs_chosen_target(card: dict) -> Optional[dict]:
    """Se a carta requer escolha de alvo ao ser jogada, retorna o target_desc.
    Caso contrário, None."""
    for eff in card.get("effects") or []:
        if eff.get("trigger") != "ON_PLAY":
            continue
        tgt = eff.get("target") or {}
        if tgt.get("mode") == "CHOSEN":
            return tgt
        # CONDITIONAL_EFFECTS pode ter target chosen aninhado, mas por simplicidade tratamos depois
    return None


def has_valid_chosen_target(state: GameState, target_desc: dict, source_owner: int) -> bool:
    """Existe ao menos um alvo legal pra esse target_desc?"""
    me = state.player_at(source_owner)
    foe = state.opponent_of(source_owner)
    valid = target_desc.get("valid") or []
    if not valid:
        return True

    candidates = []
    for v in valid:
        if v == "FRIENDLY_MINION":
            candidates.extend(me.board)
        elif v == "ENEMY_MINION":
            candidates.extend(foe.board)
        elif v == "ANY_MINION":
            candidates.extend(state.all_minions())
        elif v == "FRIENDLY_HERO":
            candidates.append(me)
        elif v == "ENEMY_HERO":
            candidates.append(foe)
        elif v == "ANY_HERO":
            candidates.extend([me, foe])
        elif v == "OTHER_FRIENDLY_MINION":
            candidates.extend(me.board)

    # Filtra alvos protegidos por STEALTH (opp), IMMUNE etc
    out = []
    for c in candidates:
        if isinstance(c, Minion):
            if c.owner != source_owner and c.has_tag("STEALTH"):
                continue
            if c.immune:
                continue
        elif isinstance(c, PlayerState):
            if c.player_id != source_owner and c.hero_immune:
                continue
        out.append(c)

    return len(out) > 0
