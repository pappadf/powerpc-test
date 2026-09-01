"""Write vector files in the on-disk layout of spec/FORMAT.md §1.

Two things here are less arbitrary than they look:

* The layout -- header pretty-printed, then one vector object per line -- is
  what makes the CI model-bump review (CI item 3) produce a readable diff.
  A semantic model change has to be *visible* as changed expected outputs and
  reviewed like a snapshot test, and that only works if one vector is one line.
* Provenance is written from the live repository state, never from
  configuration, so a released file cannot claim a model commit it was not
  generated against. CI re-checks it against the submodule pointer (CI item 4).
"""

from __future__ import annotations

import gzip
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FORMAT_VERSION = "1.0"

# Decision D7 (docs/DECISIONS.md §5).
DEFAULT_MEM_WINDOW = {"base": "0x00100000", "size": "0x00010000"}


def escape_mnemonic(mnemonic: str) -> str:
    """Base mnemonic -> file stem, per FORMAT.md §1.2.

    The only character needing escape in the 601 set is a trailing `.`, which
    is part of the opcode for `addic.`, `andi.`, `andis.` and `stwcx.` rather
    than an Rc suffix -- so `addic.json.gz` and `addic_dot.json.gz` are two
    different instructions, and the mnemonic is never inferable from the name.
    """
    stem = mnemonic.replace(".", "_dot")
    if not all(c.isalnum() or c == "_" for c in stem):
        raise ValueError(f"mnemonic needs an escaping rule not yet defined: {mnemonic!r}")
    return stem


def _git_commit(repo: Path) -> str:
    try:
        out = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True,
        )
        return out.stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown"


def _git_dirty(repo: Path) -> bool:
    try:
        out = subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain"],
            capture_output=True, text=True, check=True,
        )
        return bool(out.stdout.strip())
    except (subprocess.CalledProcessError, FileNotFoundError):
        return True


def build_provenance(
    instruction: str,
    tier: str,
    count: int,
    seed: int,
    version: str,
    mem_window: dict | None = None,
    normative: bool = True,
    generated: str | None = None,
    allow_dirty: bool = False,
    core: str = "p601",
) -> dict:
    """Provenance header per FORMAT.md, read from the live repo state."""
    model_repo = REPO_ROOT / "powerpc-sail"
    if not allow_dirty and _git_dirty(model_repo):
        raise RuntimeError(
            "refusing to stamp provenance: the powerpc-sail submodule is dirty. "
            "A released vector must be reproducible from a pushed model commit "
            "(the submodule-pinning rule in CONTRIBUTING.md). Commit and push upstream, or pass allow_dirty=True "
            "for local experiments."
        )
    prov = {
        "generator": {
            "repo": "powerpc-test",
            "commit": _git_commit(REPO_ROOT),
            "version": version,
        },
        # `core` is what makes the file self-describing: the architected
        # state vocabulary, the implemented MSR bits and the exception vector
        # table all differ between the cores the model covers, so a vector is
        # only meaningful against the one it came from (FORMAT.md section 8).
        # Always emitted, even for p601 -- a reader may DEFAULT to p601 when
        # the key is absent, but a file this generator writes should say.
        "model": {
            "repo": "powerpc-sail",
            "commit": _git_commit(model_repo),
            "core": core,
        },
        "seed": f"0x{seed:016X}",
        "generated": generated or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mem_window": mem_window or dict(DEFAULT_MEM_WINDOW),
        "tier": tier,
        # Decision D6: model-choice/ ships, but a runner MUST NOT score it.
        # Always present, never inferred from the tier, so that a file read in
        # isolation states its own status.
        "normative": normative,
        "instruction": instruction,
        "count": count,
    }
    return prov


def render(provenance: dict, vectors: list[dict]) -> str:
    """Serialize to the FORMAT.md §1.4 layout: readable header, one vector per line."""
    head = json.dumps(
        {"format": FORMAT_VERSION, "provenance": provenance}, indent=2, sort_keys=False
    )
    # Splice the vectors array into the pretty-printed header object: drop its
    # closing brace, append the array, close again.
    head = head.rstrip()
    if not head.endswith("}"):
        raise ValueError("unexpected JSON layout while rendering header")
    head = head[:-1].rstrip()

    body = ",\n".join(
        "    " + json.dumps(v, separators=(",", ":"), sort_keys=False) for v in vectors
    )
    text = head + ',\n  "vectors": [\n' + body + ("\n" if body else "") + "  ]\n}"
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return text + "\n"


def write_file(
    path: Path, provenance: dict, vectors: list[dict], compress: bool = True
) -> Path:
    """Write a vector file, gzip level 9 when compressed (FORMAT.md §1.4)."""
    text = render(provenance, vectors)
    path.parent.mkdir(parents=True, exist_ok=True)
    if compress:
        if path.suffix != ".gz":
            path = path.with_suffix(path.suffix + ".gz")
        # mtime=0 and an empty stored filename, so identical content yields
        # byte-identical output regardless of when or where it was written --
        # otherwise every regeneration looks like a change to the model-bump
        # diff (CI item 3), which is the one review that must show only real
        # semantic changes.
        with open(path, "wb") as raw:
            with gzip.GzipFile(
                filename="", mode="wb", compresslevel=9, fileobj=raw, mtime=0
            ) as fh:
                fh.write(text.encode("utf-8"))
    else:
        path.write_text(text, encoding="utf-8")
    return path


def read_file(path: Path) -> dict:
    """Read a vector file, transparently handling .json and .json.gz."""
    if str(path).endswith(".gz"):
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            return json.load(fh)
    return json.loads(Path(path).read_text(encoding="utf-8"))
