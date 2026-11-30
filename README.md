# eda-mcp-agent : un agent IA qui pilote un outil de synthèse de circuits via MCP

Mini-projet d'exploration : connecter un **LLM** à un **outil de conception de circuits numériques** (Yosys) grâce au protocole **MCP** (Model Context Protocol), avec une architecture **indépendante du fournisseur de modèle**.

```
 ┌───────────────┐   API "OpenAI-compatible"  ┌──────────────────────────┐
 │  LLM          │◀──────────────────────────▶│  agent.py                │
 │  (Ollama      │   (changer de modèle =     │  boucle de l'agent       │
 │   local, ou   │    changer 2 variables     │  + trace JSON            │
 │   API cloud,  │    d'environnement)        └────────────┬─────────────┘
 │   ou interne) │                                          │ protocole MCP (stdio)
 └───────────────┘                                          ▼
                                              ┌──────────────────────────┐
                                              │  server.py (serveur MCP) │
                                              │  5 outils + garde-fous   │
                                              └────────────┬─────────────┘
                                                           │ sous-processus
                                                           ▼
                                              ┌──────────────────────────┐
                                              │  Yosys (synthèse logique)│
                                              │  designs/*.v (Verilog)   │
                                              └──────────────────────────┘
```

## Pourquoi MCP ?

Sans standard, chaque combinaison « modèle × outil » demande un connecteur spécifique. **MCP** définit une interface commune :
- un **serveur MCP** expose des outils, avec leur nom, leur description et le schéma JSON de leurs paramètres ;
- n'importe quel **client MCP** (un agent, Claude Desktop, un IDE…) peut les **découvrir** et les **appeler**.

L'outil métier (ici Yosys) est donc branché **une seule fois** et devient utilisable par tous les modèles et tous les agents.

## Les outils exposés

| Outil | Rôle |
|---|---|
| `list_designs()` | Liste les fichiers Verilog et leurs modules |
| `read_design(filename)` | Renvoie le code source d'un design |
| `lint_design(filename)` | Vérifie le design : latches inférés, fils non pilotés, erreurs de syntaxe |
| `synthesize_design(filename, top?)` | Synthétise avec Yosys : nombre de cellules, répartition par type de porte, fils |
| `write_design(filename, source)` | Écrit un **nouveau** fichier, par exemple une version corrigée |

**Garde-fous :**
- noms de fichiers contrôlés, pour empêcher de sortir du dossier `designs/` ;
- interdiction d'écraser un fichier existant ;
- taille maximale du code écrit ;
- délai maximal pour Yosys.

Les erreurs volontaires (`ToolError`) sont **renvoyées à l'agent**, qui peut corriger son appel.

## Lancer le projet

```bash
uv venv .venv --python 3.10
uv pip install --python .venv/bin/python mcp yowasp-yosys openai pytest

# Tests du serveur, sans LLM : un vrai client MCP appelle chaque outil
PATH=$PWD/.venv/bin:$PATH .venv/bin/python -m pytest -q

# Agent avec un modèle local Ollama (par défaut : llama3.2:3b sur localhost)
.venv/bin/python agent.py "Synthétise alu.v et donne le nombre de cellules"

# Même agent, autre modèle ou autre fournisseur : seules les variables changent
LLM_MODEL=gemma4:e4b .venv/bin/python agent.py "Corrige buggy_mux.v"
LLM_BASE_URL=https://api.mistral.ai/v1 LLM_API_KEY=... LLM_MODEL=mistral-small-latest .venv/bin/python agent.py "..."
```

Yosys est installé via `yowasp-yosys`, une version WebAssembly qui ne demande aucun droit administrateur. Chaque exécution de l'agent écrit une **trace JSON** dans `traces/` : question, modèle, chaque appel d'outil avec ses arguments et son résultat, réponse finale.

## Résultats observés

Tests réalisés avec des modèles **locaux** (Ollama, sur un PC portable) et deux tâches. Les traces sont dans [`examples/`](examples/).

| Modèle | Tâche 1 : synthétiser `alu.v` | Tâche 2 : corriger `buggy_mux.v` |
|---|---|---|
| llama3.2:3b | ✅ 3 appels, chiffres exacts (118 cellules) | ❌ passe le texte `"read_design"` comme code source et tourne en rond |
| mistral:7b | ❌ décrit les appels en texte au lieu de les exécuter | non testé |
| gemma4:e4b | non testé | ✅ 4 appels : lint → lecture → correction (`default` dans le `case`) → nouveau lint. Environ 5 min 30 |

**Ce que montrent ces essais :**
- **Le serveur est la partie fiable.** Les 7 tests passent, et les chiffres rapportés par les agents qui réussissent viennent bien des outils.
- **La capacité du modèle à appeler des outils varie énormément**, même entre modèles de taille proche. Il faut **évaluer chaque modèle sur des tâches de référence** avant de l'adopter.
- **La correction de gemma4 n'est que partielle.** Le latch a disparu, mais le fil `unused` reste non piloté. L'agent l'a bien signalé, et c'est la boucle « corriger puis revérifier avec l'outil » qui a rendu l'erreur visible.
- **Les petits modèles locaux échouent sur les tâches en plusieurs étapes.** Pistes d'amélioration : un plus gros modèle, ou un **workflow plus guidé** (étapes imposées par le code, le LLM ne faisant que la correction).

## Limites et suites possibles

- **Les designs sont jouets.** Un vrai flux comporterait aussi la simulation (Icarus / Verilator), l'analyse temporelle et des contraintes.
- **Pas encore de jeu d'évaluation automatique.** Il faudrait un ensemble de designs buggés avec la correction attendue, pour mesurer un taux de réussite par modèle.
- **Les outils ne renvoient que du texte.** Ils pourraient aussi exposer des **ressources MCP**, comme les rapports de synthèse.
- **Confidentialité.** Avec des designs propriétaires, un modèle **local ou interne** évite d'envoyer le code chez un fournisseur. C'est l'intérêt de l'architecture indépendante du fournisseur.

## Stack

Python 3.10 · SDK MCP Python 2.3 (`MCPServer`) · Yosys 0.71 (`yowasp-yosys`) · client `openai` (API compatible : Ollama, Mistral, OpenAI, vLLM…) · pytest
