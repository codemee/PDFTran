"""Persist the API key in the OS credential store (Windows Credential Manager / macOS Keychain / Secret Service)."""

from __future__ import annotations

SERVICE = "PDFTran"
ACCOUNT = "anthropic-api-key"


def load_key() -> str | None:
    try:
        import keyring

        return keyring.get_password(SERVICE, ACCOUNT) or None
    except Exception:  # noqa: BLE001 - no usable backend (e.g. headless Linux)
        return None


def save_key(key: str) -> bool:
    """Returns True if the key was stored; False if no credential store is available."""
    try:
        import keyring

        keyring.set_password(SERVICE, ACCOUNT, key)
        return True
    except Exception:  # noqa: BLE001
        return False


def delete_key() -> None:
    try:
        import keyring

        keyring.delete_password(SERVICE, ACCOUNT)
    except Exception:  # noqa: BLE001 - nothing stored / no backend
        pass
