"""Download hospital price files, one connection per host, resumable.

Usage: python -m pricing.download            (the smaller "starter" files)
       python -m pricing.download --all      (every registered hospital, ~2.6 GB)
       python -m pricing.download ID [ID...]
"""
import json
import subprocess
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
SOURCES = json.loads((Path(__file__).parent / "sources.json").read_text())


def fetch_host(items):
    out = []
    for h in items:
        dest = RAW / h["file"]
        status = "cached"
        if not dest.exists():
            part = dest.with_name(dest.name + ".part")
            r = subprocess.run(["curl", "-sSfL", "--retry", "3", "-C", "-", "-A", SOURCES["user_agent"],
                                "-o", str(part), h["url"]], capture_output=True, text=True)
            status = "ok" if r.returncode == 0 else r.stderr.strip() or f"curl exit {r.returncode}"
            if r.returncode == 0:
                part.rename(dest)
        out.append((h["id"], status))
        print(h["id"], status, flush=True)
    return out


def main(args):
    RAW.mkdir(parents=True, exist_ok=True)
    known = {h["id"] for h in SOURCES["hospitals"]}
    ids = known if "--all" in args else set(args) or {h["id"] for h in SOURCES["hospitals"] if h.get("starter")}
    if ids - known:
        raise SystemExit(f"Unknown hospital id: {', '.join(sorted(ids - known))}")
    by_host = defaultdict(list)
    for h in SOURCES["hospitals"]:
        if h["id"] in ids:
            by_host[urlsplit(h["url"]).netloc].append(h)
    with ThreadPoolExecutor(8) as pool:
        results = [r for rs in pool.map(fetch_host, by_host.values()) for r in rs]
    return int(any(s not in ("ok", "cached") for _, s in results))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
