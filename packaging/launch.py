"""Entry point for the packaged app (PyInstaller needs a script). During development use `uv run pdftran`."""
from pdftran.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
