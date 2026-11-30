"""Serveur MCP qui expose l'outil de synthèse Yosys à un agent IA.

Un agent (LLM) connecté à ce serveur peut lister des designs Verilog,
les lire, les vérifier (lint), les synthétiser et écrire une version
corrigée. Le serveur ne fait qu'exposer des outils : il ne contient
aucun LLM, ce qui le rend utilisable avec n'importe quel modèle.

Lancement (transport stdio, utilisé par les clients MCP) :
    .venv/bin/python server.py
"""
from __future__ import annotations

import re
import shutil
import subprocess
import uuid
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

ROOT = Path(__file__).resolve().parent
DESIGNS = ROOT / "designs"
YOSYS = shutil.which("yowasp-yosys") or str(ROOT / ".venv" / "bin" / "yowasp-yosys")
TIMEOUT_S = 120
MAX_SOURCE_CHARS = 20_000

mcp = MCPServer("verilog-tools")


# ---------------------------------------------------------------------------
# Fonctions internes
# ---------------------------------------------------------------------------
def _safe_path(filename: str) -> Path:
    """Garde-fou : n'accepte qu'un fichier .v directement dans designs/.

    ToolError = erreur volontaire : son message est renvoyé à l'agent,
    qui peut alors corriger son appel.
    """
    if not re.fullmatch(r"[A-Za-z0-9_\-]+\.v", filename):
        raise ToolError("Nom de fichier invalide : lettres, chiffres, _ ou -, extension .v, sans dossier.")
    return DESIGNS / filename


def _run_yosys(script: str) -> tuple[int, str]:
    """Lance Yosys avec un script et renvoie (code de retour, journal complet).

    Le journal est écrit dans un fichier (-l) plutôt que lu sur la sortie
    standard : la version WebAssembly de Yosys tronque sa sortie standard
    après l'étape ABC, alors que le fichier de journal reste complet.
    """
    tmp = ROOT / ".yosys_tmp"
    tmp.mkdir(exist_ok=True)
    log = tmp / f"{uuid.uuid4().hex}.log"
    try:
        proc = subprocess.run(
            [YOSYS, "-q", "-l", str(log.relative_to(ROOT)), "-p", script],
            cwd=ROOT, capture_output=True, text=True, timeout=TIMEOUT_S,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        raise ToolError(f"Yosys n'a pas terminé en {TIMEOUT_S} s.")
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        text = ""
    finally:
        log.unlink(missing_ok=True)
    return proc.returncode, text + proc.stderr


def _messages(output: str) -> dict[str, list[str]]:
    """Extrait les avertissements et erreurs de la sortie de Yosys."""
    warnings = sorted({l.strip() for l in output.splitlines() if l.strip().startswith("Warning:")})
    errors = sorted({l.strip() for l in output.splitlines() if l.strip().startswith("ERROR:")})
    return {"warnings": warnings, "errors": errors}


def _modules(source: str) -> list[str]:
    return re.findall(r"^\s*module\s+([A-Za-z_]\w*)", source, flags=re.M)


# ---------------------------------------------------------------------------
# Outils exposés à l'agent
# ---------------------------------------------------------------------------
@mcp.tool()
def list_designs() -> list[dict]:
    """Liste les fichiers Verilog disponibles et les modules qu'ils contiennent."""
    return [
        {"file": p.name, "modules": _modules(p.read_text(encoding="utf-8"))}
        for p in sorted(DESIGNS.glob("*.v"))
    ]


@mcp.tool()
def read_design(filename: str) -> str:
    """Renvoie le code source Verilog d'un fichier de designs/ (ex. 'alu.v')."""
    path = _safe_path(filename)
    if not path.exists():
        raise ToolError(f"{filename} n'existe pas. Utilise list_designs pour voir les fichiers.")
    return path.read_text(encoding="utf-8")


@mcp.tool()
def lint_design(filename: str) -> dict:
    """Vérifie un design avec Yosys sans le synthétiser complètement.

    Détecte notamment les latches inférés (cas oubliés dans un case),
    les fils non pilotés et les erreurs de syntaxe.
    Renvoie {"ok": bool, "warnings": [...], "errors": [...]}.
    """
    path = _safe_path(filename)
    code, out = _run_yosys(f"read_verilog {path.relative_to(ROOT)}; hierarchy -check -auto-top; proc; check")
    msgs = _messages(out)
    return {"file": filename, "ok": code == 0 and not msgs["warnings"] and not msgs["errors"], **msgs}


@mcp.tool()
def synthesize_design(filename: str, top: str | None = None) -> dict:
    """Synthétise un design avec Yosys et renvoie des statistiques.

    Renvoie le nombre total de cellules logiques, leur répartition par
    type (portes AND, XOR, bascules...), le nombre de fils, et les
    avertissements. 'top' est le module principal (détecté si absent).
    """
    path = _safe_path(filename)
    top_opt = f"-top {top}" if top else "-auto-top"
    if top and not re.fullmatch(r"[A-Za-z_]\w*", top):
        raise ToolError("Nom de module invalide.")
    code, out = _run_yosys(f"read_verilog {path.relative_to(ROOT)}; synth {top_opt}; stat")
    msgs = _messages(out)
    if code != 0:
        return {"file": filename, "ok": False, **msgs}

    stat = out[out.rfind("Printing statistics"):]
    cells_by_type = {name: int(n) for n, name in re.findall(r"^\s+(\d+)\s+(\$\w+)\s*$", stat, flags=re.M)}
    total = re.search(r"^\s+(\d+)\s+cells\s*$", stat, flags=re.M)
    wires = re.search(r"^\s+(\d+)\s+wires\s*$", stat, flags=re.M)
    return {
        "file": filename,
        "ok": True,
        "total_cells": int(total.group(1)) if total else None,
        "wires": int(wires.group(1)) if wires else None,
        "cells_by_type": cells_by_type,
        **msgs,
    }


@mcp.tool()
def write_design(filename: str, source: str) -> dict:
    """Écrit un NOUVEAU fichier Verilog dans designs/ (ex. une version corrigée).

    Par sécurité, l'outil refuse d'écraser un fichier existant :
    choisis un nouveau nom, par exemple 'buggy_mux_fixed.v'.
    """
    path = _safe_path(filename)
    if path.exists():
        raise ToolError(f"{filename} existe déjà : choisis un autre nom.")
    if len(source) > MAX_SOURCE_CHARS:
        raise ToolError("Source trop longue.")
    if not _modules(source):
        raise ToolError("Le code ne contient aucune déclaration 'module'.")
    path.write_text(source, encoding="utf-8")
    return {"written": filename, "modules": _modules(source)}


if __name__ == "__main__":
    mcp.run()  # transport stdio par défaut
