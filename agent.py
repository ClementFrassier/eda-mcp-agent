"""Agent minimal qui utilise le serveur MCP verilog-tools.

L'agent est INDÉPENDANT DU FOURNISSEUR de modèle : il parle le format
d'API "OpenAI-compatible", proposé par Ollama (local), Mistral, OpenAI,
vLLM ou un modèle interne d'entreprise. On change de modèle avec des
variables d'environnement, sans toucher au code :

    LLM_BASE_URL  (défaut : http://localhost:11434/v1, c'est-à-dire Ollama)
    LLM_MODEL     (défaut : llama3.2:3b)
    LLM_API_KEY   (défaut : "ollama", ignoré par Ollama)

Exemple :
    .venv/bin/python agent.py "Vérifie buggy_mux.v et propose une version corrigée"
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from openai import OpenAI

ROOT = Path(__file__).resolve().parent
MAX_STEPS = 8

SYSTEM_PROMPT = """Tu es un assistant de conception de circuits numériques.
Tu disposes d'outils qui pilotent l'outil de synthèse Yosys.
Règles :
- Appuie-toi UNIQUEMENT sur les résultats des outils, n'invente jamais de chiffres.
- Commence par list_designs si tu ne connais pas les fichiers.
- Pour corriger un design : lis-le, analyse les avertissements de lint_design,
  écris une version corrigée avec write_design sous un NOUVEAU nom, puis relance
  lint_design sur ce nouveau fichier pour vérifier la correction.
- Termine par une réponse courte en français qui cite les résultats des outils."""


def mcp_tool_to_openai(tool) -> dict:
    """Traduit la description d'un outil MCP au format 'tools' de l'API OpenAI."""
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description or "",
            "parameters": tool.input_schema,
        },
    }


async def run_agent(question: str) -> str:
    llm = OpenAI(
        base_url=os.getenv("LLM_BASE_URL", "http://localhost:11434/v1"),
        api_key=os.getenv("LLM_API_KEY", "ollama"),
    )
    model = os.getenv("LLM_MODEL", "llama3.2:3b")
    server = StdioServerParameters(command=sys.executable, args=[str(ROOT / "server.py")])
    trace = {"question": question, "model": model, "steps": []}

    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            print(f"[MCP] {len(tools)} outils découverts : {', '.join(t.name for t in tools)}")
            openai_tools = [mcp_tool_to_openai(t) for t in tools]

            messages = [{"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": question}]

            for step in range(1, MAX_STEPS + 1):
                reply = llm.chat.completions.create(
                    model=model, messages=messages, tools=openai_tools, temperature=0,
                ).choices[0].message

                if not reply.tool_calls:                       # le modèle a fini
                    trace["answer"] = reply.content
                    break

                messages.append(reply.model_dump(exclude_none=True))
                for call in reply.tool_calls:
                    args = json.loads(call.function.arguments or "{}")
                    print(f"[étape {step}] appel {call.function.name}({args})")
                    try:
                        result = await session.call_tool(call.function.name, args)
                        content = "\n".join(c.text for c in result.content if hasattr(c, "text"))
                    except Exception as exc:                   # l'erreur est renvoyée au modèle
                        content = f"ERREUR : {exc}"
                    print(f"           -> {content[:300]}{'...' if len(content) > 300 else ''}")
                    trace["steps"].append({"tool": call.function.name, "args": args, "result": content})
                    messages.append({"role": "tool", "tool_call_id": call.id, "content": content})
            else:
                trace["answer"] = "Arrêt : nombre maximal d'étapes atteint."

    out = ROOT / "traces" / f"trace_{int(time.time())}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[trace] {out.relative_to(ROOT)}")
    return trace["answer"]


if __name__ == "__main__":
    q = " ".join(sys.argv[1:]) or "Quels designs sont disponibles ? Synthétise alu.v et donne le nombre de cellules."
    print("\n" + asyncio.run(run_agent(q)))
