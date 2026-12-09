"""Check the distribution contains setup files and excludes local state."""
import sys
from pathlib import PurePosixPath
from zipfile import ZipFile

with ZipFile(sys.argv[1]) as archive:
    names = {str(PurePosixPath(name)) for name in archive.namelist()}
    required = {".env.example", "pyproject.toml", "uv.lock", "README.md",
                "deploy/rexs.service", "docs/deployment.md", "rexs/static/index.html",
                "data/property-registry.json", ".github/workflows/ci.yml"}
    missing = required - names
    forbidden = []
    for name in names:
        parts = PurePosixPath(name).parts
        if (any(part in {".venv", ".git", "__pycache__", ".pytest_cache", ".audit",
                         "scrape-cache", "property-memory", ".playwright-browsers",
                         "browsers", "artifacts"} for part in parts)
                or any((part == ".env" or part.startswith(".env."))
                       and part != ".env.example" for part in parts)
                or name.endswith((".zip", ".DS_Store", "geocode-cache.json"))):
            forbidden.append(name)
    if missing or forbidden:
        raise SystemExit(f"Invalid archive: missing={sorted(missing)}, forbidden={sorted(forbidden)}")
print("Distribution contents passed.")
