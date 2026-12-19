#!/usr/bin/env python3
"""Read-only fresh-install registry and physical Git repository verification."""
import json
from pathlib import Path
import subprocess
import sys

STANDARD_REPOSITORIES = {
    "works", "tablegit", "binary", "rootskills", "mcpgitsystem", "safegit", "systemconfig"
}
RUNTIME_DIRECTORIES = {".mcpgit-runtime"}
LOCAL_TABLEGIT = "localtablegit"


def is_git_repository(path):
    if path.is_symlink():
        return False
    if (path / ".git").is_dir():
        result = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--show-toplevel"],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False,
        )
        return result.returncode == 0 and Path(result.stdout.strip()).resolve() == path.resolve()
    # TableGit may use a bare backing. HEAD alone is not proof of a repository:
    # require Git's explicit bare identity and validate its refs/object graph.
    if not (path / "objects").is_dir() or not (path / "refs").is_dir():
        return False
    command = ["git", "--git-dir=" + str(path)]
    result = subprocess.run(
        command + ["rev-parse", "--is-bare-repository"],
        text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False,
    )
    if result.returncode != 0 or result.stdout.strip() != "true":
        return False
    return subprocess.run(
        command + ["fsck", "--connectivity-only", "--no-reflogs", "--no-dangling"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
    ).returncode == 0


def inspect_layout(root):
    root = Path(root)
    registry = {}
    duplicates = []
    for path in sorted((root / "systemconfig/data/tables/system_repositories/rows").rglob("*.json")):
        envelope = json.loads(path.read_text())
        row = envelope.get("row") or {}
        if envelope.get("deleted") or row.get("status", "active") != "active":
            continue
        name = row.get("repository_id")
        if not isinstance(name, str) or name in registry:
            duplicates.append(name)
        registry[name] = row.get("path")
    directories = {path.name for path in root.iterdir() if path.is_dir()}
    physical = directories - RUNTIME_DIRECTORIES
    git_repositories = set()
    for name in physical:
        path = root / name
        if is_git_repository(path):
            git_repositories.add(name)
    local_repositories = physical & {LOCAL_TABLEGIT}
    managed = physical - local_repositories
    expected_repositories = STANDARD_REPOSITORIES | local_repositories
    # Older immutable releases may lack this backing. If present, it must
    # be a valid bare repository without a registered identity or a remote.
    local = root / LOCAL_TABLEGIT
    local_valid = not local.exists() and not local.is_symlink()
    if LOCAL_TABLEGIT in git_repositories and not (local / ".git").exists():
        remotes = subprocess.run(
            ["git", "--git-dir=" + str(local), "remote"],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False,
        )
        local_valid = remotes.returncode == 0 and not remotes.stdout.strip()
    shared = root.parent / "storage" / "instance.git"
    hybrid = shared.exists() or shared.is_symlink() or str(shared) in registry.values()
    pair = {"works", "tablegit"} if hybrid else set()
    valid_shared = True
    if hybrid:
        valid_shared = (
            shared.resolve() == shared.absolute()
            and is_git_repository(shared)
            and not (shared / ".git").exists()
            and not (shared / "objects/info/alternates").exists()
            and not any((root / k).exists() or (root / k).is_symlink() for k in pair)
        )
        def query(*args):
            r = subprocess.run(["git", "--git-dir=" + str(shared), *args],
                               capture_output=True, text=True, check=False)
            return r.stdout.strip() if r.returncode == 0 else None

        if valid_shared:
            valid_shared = (
                query("config", "--local", "--get", "mcpgit.organization") == "default"
                and query("remote") == ""
                and query("symbolic-ref", "HEAD") == "refs/heads/r/works/main"
                and all(query("cat-file", "-t", "refs/heads/r/" + k + "/main") == "commit"
                        and query("for-each-ref", "--format=%(symref)", "refs/heads/r/" + k + "/main") == ""
                        for k in pair)
            )
    checks = {
        "standard_repos_initialized": (
            git_repositories == expected_repositories - pair and local_valid and valid_shared
        ),
        "registry_matches_physical_repos": (
            not duplicates and set(registry) == STANDARD_REPOSITORIES
            and managed == STANDARD_REPOSITORIES - pair
            and all(registry[name] == str(shared if name in pair else root / name)
                    for name in STANDARD_REPOSITORIES)
        ),
    }
    return {
        "storage_layout": "hybrid" if hybrid else "multi",
        "shared_logical_repositories": sorted(pair),
        "registered_repositories": registry,
        "physical_repositories": sorted(physical),
        "git_repositories": sorted(git_repositories),
        "local_repositories": sorted(local_repositories),
        "runtime_directories": sorted(directories & RUNTIME_DIRECTORIES),
        "checks": checks,
    }


if __name__ == "__main__":
    print(json.dumps(inspect_layout(sys.argv[1]), sort_keys=True))
