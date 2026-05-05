# Card Game (Hearthstone-like custom)

Jogo de cartas digital 1v1 inspirado em Hearthstone, com 240 cartas customizadas,
pensado para hospedar no [Render](https://render.com) e jogar de forma privada
entre amigos.

Todos os jogadores têm acesso a todas as 240 cartas. Cada um monta seu próprio
deck de 30 cartas (até 2 cópias por carta), entra numa sala via código, e joga
uma partida 1v1 em tempo real via WebSocket.

## Stack

- **Backend:** Python 3.11 + FastAPI + WebSocket nativo
- **Banco:** SQLite por padrão; PostgreSQL opcional via `DATABASE_URL`
- **Frontend:** HTML + CSS + JS vanilla (sem framework, sem build)
- **Deploy:** um único Web Service no Render servindo API + WebSocket + estáticos

## Estrutura do projeto

```
cardgame/
├── game/                  # Engine pura, sem dependência de rede
│   ├── state.py           # Modelos: GameState, PlayerState, Minion, CardInHand
│   ├── cards.py           # Loader do JSON de cartas
│   ├── targeting.py       # Sistema de targeting (CHOSEN, RANDOM_*, ALL_*, etc)
│   ├── effects.py         # Resolver de efeitos com handlers registrados
│   ├── engine.py          # new_game, start_turn, end_turn, play_card, attack, cleanup
│   └── data/cards.json    # As 240 cartas + token "Moeda"
├── server/                # Camada web
│   ├── db.py              # SQLAlchemy: User, Deck
│   ├── lobby.py           # Lobby em memória, salas, broadcast de estado
│   └── main.py            # FastAPI: /api/* + /ws/match/{id}
├── static/                # Frontend
│   ├── index.html         # Login / Registro
│   ├── lobby.html         # Saguão
│   ├── deckbuilder.html   # Construtor de decks
│   ├── game.html          # Tela de partida
│   └── css/main.css
├── tests/test_engine.py
├── requirements.txt
├── render.yaml
├── Procfile
├── runtime.txt
└── README.md
```

## Rodando localmente

Pré-requisitos: Python 3.11+ instalado.

```bash
# Clone o projeto e entre na pasta
cd cardgame

# Crie um virtualenv (recomendado)
python -m venv venv
source venv/bin/activate          # Linux/Mac
# venv\Scripts\activate           # Windows

# Instale as dependências
pip install -r requirements.txt

# Suba o servidor
uvicorn server.main:app --reload --host 127.0.0.1 --port 8000
```

Abra <http://127.0.0.1:8000> no navegador. Crie duas contas (em duas abas
anônimas/navegadores diferentes), monte um deck em cada, e crie/entre numa sala
no lobby usando o código gerado.

### Rodando os testes

```bash
pip install pytest
pytest -v
```

Os 13 testes cobrem: carga de cartas, mulligan, mãos iniciais, mana progressiva,
ataque entre lacaios, ataque ao herói, TAUNT, DIVINE_SHIELD, CHARGE,
summoning sickness, vitória, e uma simulação automatizada de 80 turnos.

## Deploy no Render

A forma mais simples (Blueprint via `render.yaml`):

1. Suba o projeto pra um repo no GitHub.
2. No Render, vá em **New → Blueprint** e aponte para o repo.
3. O Render lê o `render.yaml` e cria um Web Service Python free com:
   - Build: `pip install -r requirements.txt`
   - Start: `uvicorn server.main:app --host 0.0.0.0 --port $PORT`
   - Health check em `/healthz`
   - `SESSION_SECRET` gerado automaticamente
4. Aguarde o build (~3 min). O serviço fica disponível em
   `https://cardgame-XXXX.onrender.com`.

### Forma manual (sem Blueprint)

1. **New → Web Service** no Render, conecte ao repo.
2. **Runtime:** Python 3
3. **Build Command:** `pip install -r requirements.txt`
4. **Start Command:** `uvicorn server.main:app --host 0.0.0.0 --port $PORT`
5. **Health Check Path:** `/healthz`
6. (Opcional) Adicione a env var `SESSION_SECRET` com qualquer string longa
   aleatória.

### Persistência: SQLite vs Postgres

Por padrão o app usa SQLite num arquivo local — simples, mas o plano free do
Render limpa o disco a cada redeploy, então **as contas e decks somem**
quando você redeploya.

Pra persistir, use Postgres:

1. No Render, **New → PostgreSQL** (plano free dura 30 dias e depois precisa
   ser recriado, ou você upgrade pra pago).
2. No painel do Web Service, em **Environment**, adicione:
   - `DATABASE_URL` = a connection string interna do banco (`postgresql://...`)
3. Redeploy.

Ou descomente os blocos no `render.yaml` que já preparei pra isso.

### Variáveis de ambiente

| Variável | Padrão | Descrição |
|---|---|---|
| `PORT` | (Render injeta) | Porta do HTTP |
| `SESSION_SECRET` | gerado | Salt extra dos tokens de sessão |
| `DATABASE_URL` | `sqlite:///./cardgame.db` | Conexão SQLAlchemy |

## Imagens das cartas e dos heróis

Coloque as imagens em duas pastas:

- `static/cards/{card_id}.png` (ou `.jpg`, `.webp`) — imagem da carta. O
  `card_id` é o `id` da carta no `game/data/cards.json` (ex.: `vini_zumbi.png`).
  No campo, o lacaio mostra essa imagem dentro de um anel redondo estilo
  Hearthstone. Na mão, ela aparece no topo da carta.
- `static/heroes/{username}.png` — avatar do herói/jogador. O `username` é o
  nickname em minúsculas (ex.: `lucas.png` para o jogador "Lucas").

**Não é preciso ter as 240 imagens prontas** — adicione aos poucos. Quando uma
imagem está ausente, o cliente mostra automaticamente um fallback colorido com
a inicial do nome dentro do anel. O servidor expõe `GET /api/card-images` que
lista exatamente quais arquivos existem, então não há requests 404 no console.

### Resolução recomendada

- **Cartas:** 512×512px (ou maior), formato PNG ou WebP. A imagem é cortada num
  círculo no campo de batalha, então deixe o sujeito centralizado.
- **Heróis:** mesmo formato, 512×512px ou maior.

## Indicadores visuais de keyword

No campo, os lacaios mostram suas habilidades de forma visual, sem texto:

| Keyword | Indicador |
|---|---|
| **Provocar** | Anel prata grosso pontilhado girando ao redor |
| **Escudo Divino** | Brilho dourado pulsante no anel |
| **Furtividade** | Anel pontilhado com névoa cobrindo o lacaio |
| **Congelado** | Anel azul gélido |
| **Pode atacar** | Anel verde brilhante pulsante |
| **Último Suspiro** | Selo dourado com ✠ no canto |
| **Roubo de Vida** | Selo vermelho com ♥ |
| **Veneno** | Selo verde com ☠ |
| **Fúria dos Ventos** | Selo azul com ≫ |

Passar o mouse sobre o lacaio mostra o nome, o texto da carta e a lista de
keywords ativas em tooltip.

## Animações em combate

- **Atacando**: o lacaio "salta" em direção ao alvo e volta para a posição
- **Recebendo dano**: tremor com flash branco/vermelho + número flutuante (`-N`)
  em vermelho
- **Curando**: número flutuante (`+N`) em verde
- **Escudo Divino quebrado**: símbolo `✦` flutuando em dourado
- **Lacaio morrendo**: encolhe e desaparece com leve rotação
- **Lacaio entrando em campo**: cresce de zero com rotação de boas-vindas



### Regras implementadas

- 30 HP iniciais, mana progressiva (1 a 10), mão máxima de 10, campo máximo de 7
- Mulligan inicial (3 cartas pro primeiro jogador, 4 + Moeda pro segundo)
- Compra de uma carta no início de cada turno + dano de fadiga progressivo
- Lacaios com `attack`, `health`, `summoning sickness`
- Tags suportadas: `TAUNT`, `CHARGE`, `RUSH`, `DIVINE_SHIELD`, `LIFESTEAL`,
  `POISONOUS`, `STEALTH`, `WINDFURY`, `BATTLECRY`, `DEATHRATTLE`, `FREEZE`
- Trocas de dano simultâneas, mortes em cadeia via cleanup iterativo,
  triggers de `ON_DEATH` (deathrattle), `START_OF_TURN`, `END_OF_TURN`,
  `AFTER_FRIENDLY_MINION_PLAY`, etc.
- Vitória/derrota/empate quando vida do herói chega a 0

### Cobertura de ações

O JSON tem **156 ações distintas** entre as 240 cartas. Esta versão implementa
**22 handlers** (`DAMAGE`, `HEAL`, `HEAL_FULL`, `DRAW_CARD`, `BUFF_ATTACK`,
`BUFF_HEALTH`, `BUFF_STATS`, `DESTROY`, `ADD_TAG`, `ADD_TAGS`, `REMOVE_TAG`,
`SILENCE`, `FREEZE`, `SUMMON`, `SUMMON_TOKEN`, `SUMMON_COPY`,
`ADD_CARD_TO_HAND`, `DISCARD_CARD`, `GAIN_TEMP_MANA`, `SHUFFLE_DECK`,
`CONDITIONAL_EFFECTS`, `SEQUENCE`), o que cobre **~42% das instâncias de uso**.

Ações com handler ausente **não quebram o jogo**: a carta entra normalmente em
campo (se for lacaio) ou é gasta a mana (se for feitiço), e o efeito é
registrado como `unimplemented_action` no log da partida (visível no painel
direito do cliente).

### Adicionando novos handlers

Tudo ficou em `game/effects.py`. O padrão é simples:

```python
@handler("REDUCE_COST")
def _reduce_cost(state, eff, source_owner, source_minion, ctx):
    """Reduz o custo de mana de cartas na mão."""
    amount = eff.get("amount", 1)
    targets = targeting.resolve_targets(
        state, eff.get("target") or {},
        source_owner, source_minion, ctx.get("chosen_target")
    )
    for t in targets:
        if isinstance(t, CardInHand):
            t.cost_modifier -= amount
            state.log_event({
                "type": "cost_reduced",
                "card": t.instance_id,
                "amount": amount,
            })
```

Cada handler recebe:
- `state` — `GameState` da partida
- `eff` — o dict do efeito vindo do JSON da carta
- `source_owner` — id do jogador que disparou (0 ou 1)
- `source_minion` — `Minion` que disparou, ou `None` se foi feitiço/herói
- `ctx` — contexto da resolução (`chosen_target`, `is_spell`, etc)

A lista das 134 ações faltantes (top 15 por frequência) está no log do
servidor: cada vez que uma carta com handler ausente é jogada, vai um
`logger.warning("unimplemented_action: NOME_DA_ACAO")`. Pra rodar localmente
e descobrir prioridades, jogue partidas de teste e ordene os warnings.

## Protocolo WebSocket

Cliente → servidor:
```json
{ "action": "play_card", "hand_id": "h_xxx", "target": "hero:1", "position": 2 }
{ "action": "attack",    "attacker_id": "m_xxx", "target_id": "m_yyy" }
{ "action": "end_turn" }
{ "action": "mulligan",  "swap": ["h_a", "h_b"] }
{ "action": "concede" }
```

Servidor → cliente:
```json
{ "type": "joined",  "you": 0, "opponent": "Bob" }
{ "type": "state",   "state": { ... estado completo censurado ... } }
{ "type": "error",   "msg": "..." }
{ "type": "opponent_disconnected" }
```

O estado mandado pra cada jogador esconde a mão e o deck do oponente
(só revela contagens), conforme a especificação de informação parcial.

## Limitações conhecidas

- **Auth simples:** SHA-256 com salt estático e tokens em memória. Adequado pra
  jogo entre amigos privado, **não pra produção pública**. Se você quiser abrir
  o serviço, troque por algo decente (Argon2 + JWT/cookies seguros).
- **Lobby em memória:** salas e estados de partida vivem só no processo. Se o
  Render reiniciar o serviço (ele faz isso ocasionalmente no plano free), todas
  as partidas em andamento são perdidas. Decks e contas persistem no banco.
- **Sleep do plano free:** o Render hiberna o serviço gratuito após 15 min sem
  tráfego. A primeira request depois acorda em ~30 s. Pra jogar, abra o link e
  espere a página carregar antes de chamar os amigos.
- **134 ações sem handler:** ver seção acima.
- **Sem armas, sem poder heroico:** o JSON de cartas que você mandou não inclui
  cartas de tipo `WEAPON` nem heróis customizáveis. Se quiser adicionar, é
  estender `state.py` (campo `weapon`) e `engine.py` (lógica de durabilidade).

## Licença

Projeto privado para uso entre amigos. As 240 cartas são de autoria do
proprietário do repositório.
