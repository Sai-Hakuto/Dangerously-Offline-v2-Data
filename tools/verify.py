"""Read-only verification for a world archive directory or the local build inputs."""
import argparse
import hashlib
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def verify(folder, kind):
    manifest = json.loads((ROOT / "catalog" / (kind + ".json")).read_text(encoding="utf-8"))
    rows = manifest["archives" if kind == "world" else "files"]
    errors = []
    for entry in rows:
        name = entry.get("name") or entry["file"]
        path = folder / name
        if Path(name).name != name or not path.is_file() or path.is_symlink():
            errors.append(f"{name} missing or not a regular file")
            continue
        if path.stat().st_size != entry["size"]:
            errors.append(f"{name} size mismatch")
            continue
        with path.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != entry["sha256"]:
                errors.append(f"{name} SHA-256 mismatch")
                continue
        if kind == "world":
            with zipfile.ZipFile(path) as archive:
                if len(archive.infolist()) != entry["entries"]:
                    errors.append(f"{name} member count mismatch")
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"Verified {len(rows)} {kind} files")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=["world", "local"])
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    verify(args.folder, args.kind)
