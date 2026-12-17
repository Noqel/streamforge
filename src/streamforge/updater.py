"""
Streamforge automatic updater.

On startup, checks GitHub for the latest main-branch commit. If it differs
from the last-recorded commit, prints a notification. User runs
`streamforge --update` to apply.

Update flow:
  1. Download the archive ZIP of main
  2. Extract to a temp directory
  3. Copy files over the install, preserving user data
  4. Only reinstall dependencies if requirements.txt changed
  5. Record the new commit SHA
"""
from __future__ import annotations

import io
import json
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import requests

GITHUB_REPO = "Noqel/streamforge"
GITHUB_BRANCH = "main"

COMMIT_API  = f"https://api.github.com/repos/{GITHUB_REPO}/commits/{GITHUB_BRANCH}"
ARCHIVE_URL = f"https://github.com/{GITHUB_REPO}/archive/refs/heads/{GITHUB_BRANCH}.zip"

STATE_DIR  = Path.home() / ".streamforge"
STATE_FILE = STATE_DIR / "update_state.json"

# Never overwrite these when copying the new version over the install.
PRESERVE_DIRS = {
    ".venv", "venv", "env",                # virtualenv
    "Downloads", "downloads",              # user media
    "__pycache__", ".mypy_cache", ".pytest_cache",
    ".git",                                # git metadata (if any)
    "logs",
}
PRESERVE_FILES = {
    ".env",
    ".update_state.json",
    "config_local.py",                     # user-local config overrides
}
PRESERVE_SUFFIXES = {".pyc", ".pyo", ".log"}

CHECK_INTERVAL = 24 * 3600  # seconds between automatic checks


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _install_root() -> Path:
    """Return the project root (the dir containing src/ or streamforge/)."""
    here = Path(__file__).resolve()
    candidates = []

    # src layout: <root>/src/streamforge/updater.py
    if here.parent.name == "streamforge" and here.parent.parent.name == "src":
        candidates.append(here.parent.parent.parent)

    # flat layout: <root>/streamforge/updater.py
    if here.parent.name == "streamforge":
        candidates.append(here.parent.parent)

    # Sanity: root must have at least one of these markers
    for c in candidates:
        if any((c / marker).exists() for marker in
               ("setup.bat", "run.bat", "pyproject.toml", ".git")):
            return c

    raise RuntimeError(
        f"Cannot determine install root (updater.py at {here}). "
        f"Expected <root>/src/streamforge/ or <root>/streamforge/."
    )


def _is_git_checkout(root: Path) -> bool:
    return (root / ".git").exists()


def _load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save_state(state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def _fetch_remote_sha() -> str | None:
    """Return latest main-branch commit SHA, or None if unreachable."""
    try:
        resp = requests.get(
            COMMIT_API,
            headers={"Accept": "application/vnd.github+json"},
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json().get("sha")
    except (requests.RequestException, ValueError, AttributeError):
        return None


# ---------------------------------------------------------------------------
# Check
# ---------------------------------------------------------------------------

def check_for_update() -> dict | None:
    """
    Return a dict describing update status, or None if we couldn't check.

    Possible `status` values:
      - "first_run":          no previous SHA on record, just stored one
      - "up_to_date":         remote SHA matches local
      - "update_available":   remote is different from local
    """
    state = _load_state()
    now = time.time()

    # Rate-limit automatic checks: don't hit GitHub more than once per day
    if now - state.get("last_check", 0) < CHECK_INTERVAL:
        # Reuse cached answer
        cached = state.get("cached_result")
        if cached:
            return cached

    remote_sha = _fetch_remote_sha()
    if not remote_sha:
        return None

    local_sha = state.get("commit_sha")

    if local_sha is None:
        # First ever check - record the current remote SHA so future runs
        # can detect changes.
        state["commit_sha"]   = remote_sha
        state["last_check"]   = now
        state["cached_result"] = {
            "status": "first_run",
            "remote_sha": remote_sha,
        }
        _save_state(state)
        return state["cached_result"]

    if remote_sha == local_sha:
        result = {
            "status": "up_to_date",
            "remote_sha": remote_sha,
            "local_sha":  local_sha,
        }
    else:
        result = {
            "status": "update_available",
            "remote_sha": remote_sha,
            "local_sha":  local_sha,
        }

    state["last_check"] = now
    state["cached_result"] = result
    _save_state(state)
    return result


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------
def restart_process() -> None:
    """
    Spawn a fresh streamforge process and terminate the current one.
    Called after apply_update() succeeds. Does not return on success.
    """
    try:
        subprocess.Popen(
            [sys.executable, "-m", "streamforge"],
            cwd=str(_install_root()),
            close_fds=True,
        )
    except Exception as e:
        print(f"[update] Could not auto-restart: {e}")
        print("[update] Please restart Streamforge manually.")
        return
    # Child has inherited the console and is now running the new code.
    # Exit the parent; SystemExit propagates past any `except Exception` blocks.
    sys.exit(0)
  
def apply_update(new_sha: str) -> bool:
    """Download the latest ZIP, extract, copy files, update state."""
    root = _install_root()
    print(f"[update] install root: {root}")

    # Fast path: git checkout -> just pull
    if _is_git_checkout(root):
        print("[update] git checkout detected - running git pull")
        try:
            subprocess.run(
                ["git", "-C", str(root), "pull", "--ff-only"],
                check=True,
                capture_output=True,
                text=True,
            )
            _record_sha(new_sha)
            return True
        except subprocess.CalledProcessError as e:
            print(f"[update] git pull failed: {e.stderr.strip()}")
            return False

    # ZIP path
    print("[update] downloading latest zip...")
    try:
        resp = requests.get(ARCHIVE_URL, timeout=60)
        resp.raise_for_status()
    except requests.RequestException as e:
        print(f"[update] download failed: {e}")
        return False

    tmp = Path(tempfile.mkdtemp(prefix="streamforge_update_"))
    try:
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            zf.extractall(tmp)
    except zipfile.BadZipFile as e:
        print(f"[update] bad zip: {e}")
        shutil.rmtree(tmp, ignore_errors=True)
        return False

    # GitHub zips contain a single top-level folder like "streamforge-main"
    entries = [p for p in tmp.iterdir() if p.is_dir()]
    src = entries[0] if len(entries) == 1 else tmp

    # Compare requirements BEFORE overwriting
    req_before = _read_or_none(root / "requirements.txt")
    req_after  = _read_or_none(src  / "requirements.txt")
    deps_changed = req_before != req_after

    # Copy files, skipping preserved dirs/files
    copied, skipped = _copy_tree(src, root)
    print(f"[update] {copied} files updated, {skipped} preserved")

    # Remove stale .pyc caches so Python regenerates from new source
    for pycache in root.rglob("__pycache__"):
        shutil.rmtree(pycache, ignore_errors=True)

    shutil.rmtree(tmp, ignore_errors=True)

    _record_sha(new_sha)

    # Only run pip install if requirements.txt actually changed
    if deps_changed:
        print("[update] requirements.txt changed - reinstalling dependencies...")
        try:
            subprocess.run(
                [sys.executable, "-m", "pip", "install", "-r",
                 str(root / "requirements.txt")],
                check=True,
            )
        except subprocess.CalledProcessError as e:
            print(f"[update] pip install failed: {e}")
            return False
    else:
        print("[update] requirements.txt unchanged - skipping pip install")

    return True


def _copy_tree(src: Path, dst: Path) -> tuple[int, int]:
    """Copy all files from src over dst, respecting the preserve list."""
    copied = 0
    skipped = 0
    for item in src.rglob("*"):
        rel = item.relative_to(src)

        # Preserve by dir name (any path component)
        if any(part in PRESERVE_DIRS for part in rel.parts):
            skipped += 1
            continue

        # Preserve by filename (root-level or nested)
        if item.name in PRESERVE_FILES:
            skipped += 1
            continue

        # Preserve by suffix
        if item.suffix in PRESERVE_SUFFIXES:
            skipped += 1
            continue

        dest = dst / rel
        if item.is_dir():
            dest.mkdir(parents=True, exist_ok=True)
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, dest)
            copied += 1
    return copied, skipped


def _record_sha(new_sha: str) -> None:
    state = _load_state()
    state["commit_sha"] = new_sha
    state["last_check"] = time.time()
    state["cached_result"] = {"status": "up_to_date", "remote_sha": new_sha}
    _save_state(state)


def _read_or_none(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


# ---------------------------------------------------------------------------
# CLI-facing helpers
# ---------------------------------------------------------------------------

def notify_if_available() -> None:
    """
    Print a short update notice if one is available.
    Called from cli.py on startup. Silent if up-to-date or offline.
    """
    result = check_for_update()
    if not result:
        return
    if result["status"] != "update_available":
        return

    local  = result["local_sha"][:8]
    remote = result["remote_sha"][:8]
    print()
    print("=" * 60)
    print(f"  Streamforge update available  ({local} -> {remote})")
    print("  Run `streamforge --update` to install.")
    print("=" * 60)
    print()


def apply_update_flow(force: bool = False) -> int:
    """
    CLI entrypoint for `--update` (and `--force-update`).
    Returns shell exit code (0 = ok, 1 = failed).
    """
    remote_sha = _fetch_remote_sha()
    if not remote_sha:
        print("[update] Could not reach GitHub (offline?).")
        return 1

    if not force:
        state = _load_state()
        local_sha = state.get("commit_sha")
        if local_sha == remote_sha:
            print(f"[update] Already up to date ({remote_sha[:8]}).")
            return 0
        if local_sha is None:
            print(f"[update] First check - recording {remote_sha[:8]}. "
                  "Run `--update --force` to pull the current version.")
            _record_sha(remote_sha)
            return 0
        print(f"[update] {local_sha[:8]} -> {remote_sha[:8]}")

    ok = apply_update(remote_sha)
    if ok:
        print("[update] Done. Restart Streamforge to use the new version.")
        return 0
    print("[update] Update failed.")
    return 1
    
# ---------------------------------------------------------------------------
# Baseline recording (setup.bat calls this once)
# ---------------------------------------------------------------------------

def record_baseline() -> int:
    """
    Record the current install's commit SHA. Called once by setup.bat.

    - git checkout: uses `git rev-parse HEAD` (exact)
    - zip install : fetches remote SHA (assumes installed == current main)
    Returns shell exit code (0 = ok, 1 = fatal).
    """
    root = _install_root()
    state = _load_state()

    if _is_git_checkout(root):
        try:
            sha = subprocess.check_output(
                ["git", "-C", str(root), "rev-parse", "HEAD"],
                text=True,
            ).strip()
        except subprocess.CalledProcessError as e:
            print(f"[updater] git rev-parse failed: {e}")
            return 1

        state["commit_sha"] = sha
        state["last_check"] = time.time()
        state["cached_result"] = {"status": "up_to_date", "remote_sha": sha}
        _save_state(state)
        print(f"[updater] Baseline recorded (git): {sha[:8]}")
        return 0

    # Non-git install: fetch remote SHA (assume installed == current main)
    remote_sha = _fetch_remote_sha()
    if not remote_sha:
        print("[updater] Cannot reach GitHub - baseline not recorded.")
        print("[updater] Will record automatically on next check.")
        return 0  # not fatal; try again later

    state["commit_sha"] = remote_sha
    state["last_check"] = time.time()
    state["cached_result"] = {"status": "up_to_date", "remote_sha": remote_sha}
    _save_state(state)
    print(f"[updater] Baseline recorded: {remote_sha[:8]}")
    return 0


# ---------------------------------------------------------------------------
# Uncached check + blocking prompt (run.bat path)
# ---------------------------------------------------------------------------

def check_for_update_now() -> dict | None:
    """
    Real-time fetch of remote SHA (ignores the 24h cache).
    Returns:
      - None                              : offline / rate-limited
      - {"status": "no_baseline", ...}    : first-ever run without setup
      - {"status": "up_to_date", ...}     : same SHA
      - {"status": "update_available",…}  : different SHA
    """
    remote_sha = _fetch_remote_sha()
    if not remote_sha:
        return None

    state = _load_state()
    local_sha = state.get("commit_sha")

    if local_sha is None:
        return {"status": "no_baseline", "remote_sha": remote_sha}
    if remote_sha == local_sha:
        return {"status": "up_to_date",
                "remote_sha": remote_sha, "local_sha": local_sha}
    return {"status": "update_available",
            "remote_sha": remote_sha, "local_sha": local_sha}


def prompt_update_if_available() -> str:
    """
    Blocking prompt shown at CLI startup. Returns:
      - "updated"  : user chose to update -> caller should exit (needs restart)
      - "continue" : user skipped, or nothing to do -> proceed normally
    """
    result = check_for_update_now()
    if not result:
        return "continue"                       # offline / rate-limited

    if result["status"] == "no_baseline":
        # First run without setup.bat having recorded a baseline
        state = _load_state()
        state["commit_sha"] = result["remote_sha"]
        state["last_check"] = time.time()
        _save_state(state)
        return "continue"

    if result["status"] != "update_available":
        return "continue"

    local  = result["local_sha"][:8]
    remote = result["remote_sha"][:8]

    print()
    print("=" * 64)
    print(f"  Streamforge update available:  {local}  ->  {remote}")
    print("=" * 64)

    while True:
        try:
            choice = input("Update now? [Y/n/d]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return "continue"

        if choice in ("", "y", "yes"):
            print("[update] Applying update...")
            if apply_update(result["remote_sha"]):
                print("[update] Restarting Streamforge...")
                restart_process()
                # Only reached if the restart spawn failed (fallback message
                # already printed by restart_process). Parent exits cleanly.
                return "updated"
            print("[update] Update failed. Continuing with current version.")
            return "continue"

        if choice in ("n", "no"):
            print("[update] Skipped. Continuing with current version.\n")
            return "continue"

        if choice == "d":
            print()
            print(f"  Local  commit:  {result['local_sha']}")
            print(f"  Remote commit:  {result['remote_sha']}")
            print("  Review changes at:")
            print(f"    https://github.com/{GITHUB_REPO}"
                  f"/compare/{result['local_sha']}...{result['remote_sha']}")
            print()
            continue

        print(f"  Unknown option {choice!r}. Enter Y, N, or D.")
