"""Record content hashes of inputs; contains no user settings or signing data."""
import argparse
import hashlib
import json
import platform
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from product_manifest import android_sources, packaged_sources  # noqa: E402
from version import BUILD, VERSION  # noqa: E402
from wn_store import atomic_json  # noqa: E402


def build(target):
    sources = android_sources(ROOT) if target == "android" else packaged_sources(ROOT)
    hashes = {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in sources}
    digest = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    return {"schema_version": 1, "target": target, "version": VERSION, "build": BUILD,
            "python": platform.python_version(), "platform": platform.platform(),
            "source_sha256": digest, "files": hashes}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("target", choices=("windows", "android"))
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    manifest = build(args.target)
    atomic_json(args.output, manifest)
    print("source_sha256=" + manifest["source_sha256"])


if __name__ == "__main__":
    main()
