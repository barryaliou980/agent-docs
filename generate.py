#!/usr/bin/env python3
"""Agent IA de génération de documentation automatique.

Génère 3 types de documentation (Process, System, User) pour chaque repo
en utilisant l'API Claude avec des prompts système adaptés à chaque audience.

Usage:
    python generate.py                    # Génère tout
    python generate.py --repo frontend    # Un seul repo
    python generate.py --doc system       # Un seul type de doc
    python generate.py --repo backend --doc user  # Combiné
"""

import argparse
import glob
import os
import subprocess
import sys
from pathlib import Path

import anthropic
import yaml

# Répertoire de base du script
SCRIPT_DIR = Path(__file__).resolve().parent


def load_config() -> dict:
    """Charge la configuration depuis config.yaml."""
    config_path = SCRIPT_DIR / "config.yaml"
    with open(config_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def collect_files(repo_path: Path, include_patterns: list[str]) -> dict[str, str]:
    """Collecte le contenu des fichiers selon les patterns glob.

    Args:
        repo_path: Chemin absolu du repo.
        include_patterns: Liste de patterns glob relatifs au repo.

    Returns:
        Dictionnaire {chemin_relatif: contenu}.
    """
    files = {}
    for pattern in include_patterns:
        full_pattern = str(repo_path / pattern)
        for filepath in sorted(glob.glob(full_pattern, recursive=True)):
            rel_path = os.path.relpath(filepath, repo_path)
            try:
                with open(filepath, "r", encoding="utf-8") as f:
                    content = f.read()
                # Limiter les fichiers trop gros (max 500 lignes)
                lines = content.split("\n")
                if len(lines) > 500:
                    content = "\n".join(lines[:500])
                    content += f"\n\n... (tronqué, {len(lines)} lignes au total)"
                files[rel_path] = content
            except (UnicodeDecodeError, IsADirectoryError):
                continue
    return files


def get_git_info(repo_path: Path) -> str:
    """Récupère les informations Git du repo."""
    info_parts = []
    try:
        # Branches
        result = subprocess.run(
            ["git", "branch", "-a"],
            cwd=repo_path, capture_output=True, text=True, timeout=10,
        )
        if result.returncode == 0:
            info_parts.append(f"## Branches\n```\n{result.stdout.strip()}\n```")

        # Derniers commits
        result = subprocess.run(
            ["git", "log", "--oneline", "-10"],
            cwd=repo_path, capture_output=True, text=True, timeout=10,
        )
        if result.returncode == 0:
            info_parts.append(f"## Derniers commits\n```\n{result.stdout.strip()}\n```")

        # Structure du projet
        result = subprocess.run(
            ["find", ".", "-type", "f",
             "-not", "-path", "./.git/*",
             "-not", "-path", "./node_modules/*",
             "-not", "-path", "./__pycache__/*",
             "-not", "-path", "./.next/*",
             "-not", "-name", "*.pyc",
             ],
            cwd=repo_path, capture_output=True, text=True, timeout=10,
        )
        if result.returncode == 0:
            tree = result.stdout.strip()
            # Limiter à 100 lignes
            lines = tree.split("\n")
            if len(lines) > 100:
                tree = "\n".join(lines[:100]) + f"\n... ({len(lines)} fichiers au total)"
            info_parts.append(f"## Structure du projet\n```\n{tree}\n```")

    except (subprocess.TimeoutExpired, FileNotFoundError):
        pass

    return "\n\n".join(info_parts)


def build_user_message(
    repo_name: str,
    doc_type: str,
    files: dict[str, str],
    git_info: str,
    project_name: str,
    project_desc: str,
) -> str:
    """Construit le message utilisateur avec le contexte du repo."""
    parts = [
        f"# Projet : {project_name}",
        f"**Description :** {project_desc}",
        f"**Repo :** {repo_name}",
        f"**Type de documentation à générer :** {doc_type}",
        "",
        "---",
        "",
        "# Informations Git",
        git_info,
        "",
        "---",
        "",
        "# Code source",
        "",
    ]

    for filepath, content in files.items():
        parts.append(f"## `{filepath}`")
        # Détecter le langage pour le bloc de code
        ext = Path(filepath).suffix
        lang_map = {
            ".py": "python", ".ts": "typescript", ".tsx": "tsx",
            ".js": "javascript", ".json": "json", ".yaml": "yaml",
            ".yml": "yaml", ".md": "markdown", ".css": "css",
        }
        lang = lang_map.get(ext, "")
        parts.append(f"```{lang}\n{content}\n```")
        parts.append("")

    parts.extend([
        "---",
        "",
        "# Contexte supplémentaire",
        "",
        "- **Qodo** est intégré sur les PR pour l'analyse de code et la génération de tests unitaires automatiques.",
        "- **Un agent IA Claude** génère automatiquement la documentation (process, système, utilisateur) à chaque PR mergée.",
        "- Le frontend est déployé sur **Vercel**, le backend sur **Render**.",
        "- C'est un projet éducatif pour le cours INF 716 — Intelligence Artificielle à l'Université de Sherbrooke (Hiver 2026).",
        "",
        "Génère maintenant le document en Markdown. Sois complet et précis.",
    ])

    return "\n".join(parts)


def generate_doc(
    client: anthropic.Anthropic,
    system_prompt: str,
    user_message: str,
    model: str,
    max_tokens: int,
) -> str:
    """Appelle l'API Claude pour générer la documentation."""
    message = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        system=system_prompt,
        messages=[{"role": "user", "content": user_message}],
    )
    return message.content[0].text


def main():
    parser = argparse.ArgumentParser(description="Génère la documentation du projet ChronoPredict")
    parser.add_argument("--repo", choices=["frontend", "backend"], help="Générer pour un seul repo")
    parser.add_argument("--doc", choices=["process", "system", "user"], help="Générer un seul type de doc")
    parser.add_argument("--dry-run", action="store_true", help="Afficher les infos sans appeler l'API")
    args = parser.parse_args()

    # Vérifier la clé API
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key and not args.dry_run:
        print("Erreur : ANTHROPIC_API_KEY non définie.")
        print("Export ta clé : export ANTHROPIC_API_KEY='sk-ant-...'")
        sys.exit(1)

    config = load_config()
    model = config.get("model", "claude-sonnet-4-6")
    max_tokens = config.get("max_tokens", 8000)

    # Filtrer les repos et docs si spécifié
    repos = config["repos"]
    if args.repo:
        repos = {args.repo: repos[args.repo]}

    docs = config["docs"]
    if args.doc:
        docs = [d for d in docs if d["type"] == args.doc]

    client = None if args.dry_run else anthropic.Anthropic(api_key=api_key)

    total = len(repos) * len(docs)
    current = 0

    for repo_name, repo_config in repos.items():
        repo_path = (SCRIPT_DIR / repo_config["path"]).resolve()

        if not repo_path.exists():
            print(f"Repo introuvable : {repo_path}")
            continue

        print(f"\n{'='*60}")
        print(f"  Repo : {repo_name} ({repo_path})")
        print(f"{'='*60}")

        # Collecter les fichiers
        files = collect_files(repo_path, repo_config["include"])
        print(f"  Fichiers collectés : {len(files)}")
        for f in files:
            print(f"    - {f}")

        # Infos Git
        git_info = get_git_info(repo_path)

        for doc_config in docs:
            current += 1
            doc_type = doc_config["type"]
            output_filename = doc_config["output"]

            print(f"\n  [{current}/{total}] Génération : {repo_name}/{output_filename}")

            # Charger le prompt système
            prompt_path = SCRIPT_DIR / doc_config["prompt"]
            with open(prompt_path, "r", encoding="utf-8") as f:
                system_prompt = f.read()

            # Construire le message
            user_message = build_user_message(
                repo_name=repo_name,
                doc_type=doc_type,
                files=files,
                git_info=git_info,
                project_name=config["project_name"],
                project_desc=config["description"],
            )

            if args.dry_run:
                print(f"    Prompt système : {len(system_prompt)} chars")
                print(f"    Message utilisateur : {len(user_message)} chars")
                print(f"    Sortie : output/{repo_name}/{output_filename}")
                continue

            # Appeler Claude
            print(f"    Appel API Claude ({model})...")
            try:
                result = generate_doc(client, system_prompt, user_message, model, max_tokens)
            except anthropic.APIError as e:
                print(f"    Erreur API : {e}")
                continue

            # Sauvegarder
            output_dir = SCRIPT_DIR / "output" / repo_name
            output_dir.mkdir(parents=True, exist_ok=True)
            output_path = output_dir / output_filename

            with open(output_path, "w", encoding="utf-8") as f:
                f.write(result)

            print(f"    Sauvegardé : {output_path}")
            print(f"    Taille : {len(result)} caractères")

    print(f"\n{'='*60}")
    print(f"  Génération terminée ! ({current} documents)")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
