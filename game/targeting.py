"""
Sistema de targeting. Resolve descrições de "target" em listas de entidades concretas.

Modos de target suportados (subset prático dos usados nas cartas):
- SELF: o próprio lacaio que disparou o efeito (para minions)
- SELF_PLAYER: o jogador dono do efeito
- OPPONENT_PLAYER: o jogador adversário
- SELF_HERO: herói do dono
- OPPONENT_HERO: herói adversário
- ALL_FRIENDLY_MINIONS / FRIENDLY_MINIONS / SELF_BOARD
- ALL_ENEMY_MINIONS / ENEMY_MINIONS
- ALL_OTHER_FRIENDLY_MINIONS / OTHER_FRIENDLY_MINIONS
- ALL_MINIONS / ALL_OTHER_MINIONS
- ALL_CHARACTERS / ALL_ENEMIES
- RANDOM_ENEMY_MINION / RANDOM_FRIENDLY_MINION / RANDOM_MINION
- RANDOM_ENEMY_CHARACTER
- CHOSEN: o usuário deve escolher um alvo (com filtros em "valid")
- SAME_AS_PREVIOUS_TARGET: reutiliza o último alvo resolvido no mesmo contexto
- SELF_DECK / SELF_DECK_TOP / OPPONENT_DECK
- SELF_HAND / OPPONENT_HAND
"""
from __future__ import annotations
from typing import Optional
from .state import GameState, Minion, PlayerState, CardInHand


def _passes_common_filters(target_desc: dict, candidate, source_owner: int,
                           source_minion: Optional[Minion] = None) -> bool:
    """Filtros compartilhados por targets diretos e CHOSEN."""
    required_tribe = target_desc.get("required_tribe")
    if required_tribe:
        if not isinstance(candidate, Minion):
            return False
        if required_tribe not in candidate.tribes:
            return False

    required_tag = target_desc.get("required_tag")
    if required_tag:
        if not isinstance(candidate, Minion):
            return False
        if not candidate.has_tag(required_tag):
            return False

    valid = target_desc.get("valid") or []
    if valid and not _passes_valid_filter(valid, candidate, source_owner, source_minion):
        return False

    # Oponente não pode direcionar lacaio furtivo via CHOSEN/efeitos direcionados.
    if isinstance(candidate, Minion):
        if candidate.owner != source_owner and candidate.has_tag("STEALTH"):
            return False
        if candidate.immune:
            return False
    elif isinstance(candidate, PlayerState):
        if candidate.player_id != source_owner and candidate.hero_immune:
            return False

    return True


def _passes_valid_filter(valid: list[str], candidate, source_owner: int,
                         source_minion: Optional[Minion] = None) -> bool:
    """Verifica apenas o campo target.valid."""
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

    if isinstance(candidate, CardInHand):
        for v in valid:
            if v in ("CARD", "ANY_CARD"):
                return True
        return False

    return False


def is_valid_target(state: GameState, target_desc: dict, candidate, source_owner: int,
                    source_minion: Optional[Minion] = None) -> bool:
    """Verifica se um candidato concreto satisfaz os filtros do target."""
    return _passes_common_filters(target_desc, candidate, source_owner, source_minion)


def _filter_targets(target_desc: dict, targets: list, source_owner: int,
                    source_minion: Optional[Minion]) -> list:
    return [
        t for t in targets
        if _passes_common_filters(target_desc, t, source_owner, source_minion)
    ]


def resolve_targets(state: GameState, target_desc: dict, source_owner: int,
                    source_minion: Optional[Minion] = None,
                    chosen_target_id: Optional[str] = None,
                    ctx: Optional[dict] = None) -> list:
    """
    Retorna lista de entidades alvo.

    Pode retornar Minion, PlayerState ou CardInHand, dependendo do modo.
    Para CHOSEN, usa chosen_target_id que vem do cliente.
    Para SAME_AS_PREVIOUS_TARGET, usa ctx["previous_targets"].
    """
    if not target_desc:
        return []

    ctx = ctx or {}
    mode = target_desc.get("mode", "")
    me = state.player_at(source_owner)
    foe = state.opponent_of(source_owner)

    targets = None

    if mode == "SELF":
        targets = [source_minion] if source_minion else []
    elif mode == "SELF_PLAYER":
        targets = [me]
    elif mode == "OPPONENT_PLAYER":
        targets = [foe]
    elif mode == "SELF_HERO":
        targets = [me]
    elif mode == "OPPONENT_HERO":
        targets = [foe]
    elif mode in ("ALL_FRIENDLY_MINIONS", "FRIENDLY_MINIONS", "SELF_BOARD"):
        targets = list(me.board)
    elif mode in ("ALL_OTHER_FRIENDLY_MINIONS", "OTHER_FRIENDLY_MINIONS"):
        targets = [m for m in me.board if m is not source_minion]
    elif mode in ("ALL_ENEMY_MINIONS", "ENEMY_MINIONS"):
        targets = list(foe.board)
    elif mode == "ALL_MINIONS":
        targets = list(me.board) + list(foe.board)
    elif mode == "ALL_OTHER_MINIONS":
        targets = [m for m in me.board if m is not source_minion] + list(foe.board)
    elif mode == "ALL_CHARACTERS":
        targets = [me, foe] + list(me.board) + list(foe.board)
    elif mode == "ALL_ENEMIES":
        targets = [foe] + list(foe.board)
    elif mode == "SELF_HAND":
        targets = list(me.hand)
    elif mode == "OPPONENT_HAND":
        targets = list(foe.hand)
    elif mode in ("SELF_DECK", "SELF_DECK_TOP"):
        # Handlers de deck precisam do PlayerState para manipular a lista de card_ids.
        targets = [me]
    elif mode == "OPPONENT_DECK":
        targets = [foe]
    elif mode == "SAME_AS_PREVIOUS_TARGET":
        targets = list(ctx.get("previous_targets") or [])

    if targets is not None:
        return _filter_targets(target_desc, targets, source_owner, source_minion)

    if mode == "RANDOM_ENEMY_MINION":
        pool = _filter_targets(target_desc, list(foe.board), source_owner, source_minion)
        return [state.rng.choice(pool)] if pool else []
    if mode == "RANDOM_FRIENDLY_MINION":
        pool = [m for m in me.board if m is not source_minion]
        pool = _filter_targets(target_desc, pool, source_owner, source_minion)
        return [state.rng.choice(pool)] if pool else []
    if mode == "RANDOM_MINION":
        pool = _filter_targets(target_desc, state.all_minions(), source_owner, source_minion)
        return [state.rng.choice(pool)] if pool else []
    if mode == "RANDOM_ENEMY_CHARACTER":
        pool = _filter_targets(target_desc, [foe] + list(foe.board), source_owner, source_minion)
        return [state.rng.choice(pool)] if pool else []

    if mode == "CHOSEN":
        if chosen_target_id is None:
            return []

        found = state.find_minion(chosen_target_id)
        if found:
            m, _ = found
            return [m] if is_valid_target(state, target_desc, m, source_owner, source_minion) else []

        if chosen_target_id == f"hero:{me.player_id}":
            return [me] if is_valid_target(state, target_desc, me, source_owner, source_minion) else []
        if chosen_target_id == f"hero:{foe.player_id}":
            return [foe] if is_valid_target(state, target_desc, foe, source_owner, source_minion) else []
        return []

    return []


def needs_chosen_target(card: dict) -> Optional[dict]:
    """Se a carta requer escolha de alvo ao ser jogada, retorna o target_desc.
    Caso contrário, None.
    """
    for eff in card.get("effects") or []:
        if eff.get("trigger") != "ON_PLAY":
            continue
        tgt = eff.get("target") or {}
        if tgt.get("mode") == "CHOSEN":
            return tgt
        # CONDITIONAL_EFFECTS/SEQUENCE/CHOOSE_ONE podem ter CHOSEN aninhado,
        # mas isso exige UI específica de múltiplos alvos/escolhas e fica fora deste lote.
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

    return any(is_valid_target(state, target_desc, c, source_owner) for c in candidates)
