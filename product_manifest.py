"""Production input inventory for local build fingerprints and verification."""
from pathlib import Path


def python_sources(root):
    root = Path(root)
    # Flat engine/application modules plus the entire GUI package. Tests, tools,
    # local settings and user presets do not become runtime code.
    return sorted([p.relative_to(root).as_posix() for p in root.glob("*.py")
                   if p.name != "product_manifest.py"]
                  + [p.relative_to(root).as_posix() for p in (root / "gui").rglob("*.py")])


def packaged_sources(root):
    return python_sources(root) + ["spec/spec.json", "i18n/glossary.json",
                                   "assets/weaknet.ico", "packaging/WeakNet.spec",
                                   "product_manifest.py", "tools/build_manifest.py", "tools/gen_exe_version.py"]


def android_sources(root):
    root = Path(root)
    return sorted(["android/AndroidManifest.xml", "android/build.sh", "spec/spec.json", "version.py",
                   "product_manifest.py", "tools/build_manifest.py"]
                  + [p.relative_to(root).as_posix() for folder in ("src", "res")
                     for p in (root / "android" / folder).rglob("*") if p.is_file()])
