"""USB owner journal storage, isolated from ADB and takeover side effects."""
import json
from wn_store import atomic_json, file_transaction


def load(path, version):
    for candidate in (path, str(path) + ".bak"):
        try:
            with open(candidate, encoding="utf-8") as stream:
                state = json.load(stream)
            if not isinstance(state, dict) or state.get("version") != version:
                continue
            if not isinstance(state.get("devices"), dict):
                state["devices"] = {}
            return state
        except (OSError, ValueError, TypeError):
            continue
    return {"version": version, "devices": {}}


def save(path, state):
    try:
        with file_transaction(str(path) + ".lock"):
            atomic_json(path, state, backup=True)
        return True
    except (OSError, ValueError, TimeoutError):
        return False
