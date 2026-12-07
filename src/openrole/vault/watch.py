"""CLI: python -m openrole.vault.watch"""

from openrole.vault.watcher import run_watcher

if __name__ == "__main__":
    run_watcher(block=True)
