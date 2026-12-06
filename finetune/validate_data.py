#!/usr/bin/env python3
"""Validate fine-tuning data before any training run.

Checks
  - schema: {"id","messages":[{"role":"system|user|assistant","content":str}],"approved_by","approved_at","behavior","split"}
  - refuses rows that are not approved (missing approved_by / approved_at) and FORMAT EXAMPLE rows
  - unique ids; exact-duplicate rows in train are dropped (reported); near-duplicates inside train are reported
  - NO overlap between train and held-out data, and between train and eval/direct_cases.jsonl (if present):
    exact (normalized text) and near-duplicate (word n-gram Jaccard >= threshold) on the user-side text
On success writes finetune/out/validated/train.jsonl + manifest.json. train_qlora.py refuses to run unless that
manifest exists and still matches the data (so data edited after validation is caught).

  python finetune/validate_data.py                          # approved/ + heldout/ + eval cases
  python finetune/validate_data.py --format-check finetune/data/example.format.jsonl   # schema check only
Exit code 0 = passed, 1 = failed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DATA = HERE / "data"
OUT = HERE / "out" / "validated"
VALIDATOR_VERSION = 1
ROLES = {"system", "user", "assistant"}
SPLITS = {"train", "heldout"}
REQUIRED = ("id", "messages", "approved_by", "approved_at", "behavior", "split")

_AR_DIACRITICS = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭـ]")  # tashkeel + tatweel
_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)


# ----------------------------------------------------------------------------- text utils
def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "").lower()
    t = _AR_DIACRITICS.sub("", t)
    t = t.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")  # alef forms
    t = _PUNCT.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip()


def shingles(text: str, n: int = 3) -> set:
    w = normalize(text).split()
    if len(w) < n:
        return {" ".join(w)} if w else set()
    return {" ".join(w[i:i + n]) for i in range(len(w) - n + 1)}


def jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def user_text(row: dict) -> str:
    """The prompt side of a row: user turns of a chat row, or 'prompt' / history of an eval case."""
    if isinstance(row.get("messages"), list):
        return "\n".join(m.get("content", "") for m in row["messages"]
                         if isinstance(m, dict) and m.get("role") == "user" and isinstance(m.get("content"), str))
    parts = []
    if isinstance(row.get("prompt"), str):
        parts.append(row["prompt"])
    for key in ("history", "turns"):
        for m in row.get(key) or []:
            if isinstance(m, dict) and m.get("role", "user") == "user" and isinstance(m.get("content"), str):
                parts.append(m["content"])
    return "\n".join(parts)


def full_text(row: dict) -> str:
    return "\n".join(f"{m.get('role')}: {m.get('content')}" for m in row.get("messages", []) if isinstance(m, dict))


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ----------------------------------------------------------------------------- loading / schema
def read_jsonl(path: Path, errors: list[str]) -> list[tuple[str, dict]]:
    rows = []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        loc = f"{path.name}:{i}"
        try:
            obj = json.loads(line)
        except ValueError as e:
            errors.append(f"{loc}: not valid JSON ({e})")
            continue
        if not isinstance(obj, dict):
            errors.append(f"{loc}: each line must be a JSON object")
            continue
        rows.append((loc, obj))
    return rows


def jsonl_files(p: Path) -> list[Path]:
    if p.is_file():
        return [p]
    if p.is_dir():
        return sorted(x for x in p.glob("*.jsonl") if x.is_file())
    return []


def check_schema(loc: str, row: dict, expect_split: str | None, allow_format_examples: bool) -> list[str]:
    errs = []
    if row.get("_format_example") and not allow_format_examples:
        return [f"{loc}: FORMAT EXAMPLE row - not training data. Write your own approved examples."]
    for k in REQUIRED:
        if k not in row:
            errs.append(f"{loc}: missing field '{k}'")
    if errs:
        return errs
    if not isinstance(row["id"], str) or not row["id"].strip():
        errs.append(f"{loc}: 'id' must be a non-empty string")
    if not isinstance(row["approved_by"], str) or not row["approved_by"].strip():
        errs.append(f"{loc}: NOT APPROVED - 'approved_by' is empty; unapproved rows are refused")
    try:
        dt.datetime.fromisoformat(str(row["approved_at"]).replace("Z", "+00:00"))
    except ValueError:
        errs.append(f"{loc}: NOT APPROVED - 'approved_at' must be an ISO date like 2026-12-06 or 2026-12-06T10:00:00Z")
    if not isinstance(row["behavior"], str) or not row["behavior"].strip():
        errs.append(f"{loc}: 'behavior' must name the target behavior")
    if row["split"] not in SPLITS:
        errs.append(f"{loc}: 'split' must be one of {sorted(SPLITS)}")
    elif expect_split and row["split"] != expect_split:
        errs.append(f"{loc}: split is '{row['split']}' but this folder holds '{expect_split}' rows")
    msgs = row["messages"]
    if not isinstance(msgs, list) or not msgs:
        return errs + [f"{loc}: 'messages' must be a non-empty list"]
    for j, m in enumerate(msgs):
        if not isinstance(m, dict) or set(m) - {"role", "content"} or "role" not in m or "content" not in m:
            errs.append(f"{loc}: messages[{j}] must be {{\"role\", \"content\"}} only")
            continue
        if m["role"] not in ROLES:
            errs.append(f"{loc}: messages[{j}].role '{m['role']}' must be system|user|assistant")
        if not isinstance(m["content"], str) or not m["content"].strip():
            errs.append(f"{loc}: messages[{j}].content must be non-empty text")
        if m["role"] == "system" and j != 0:
            errs.append(f"{loc}: a system message is only allowed first")
    roles = [m.get("role") for m in msgs if isinstance(m, dict)]
    if "user" not in roles:
        errs.append(f"{loc}: needs at least one user message")
    if roles and roles[-1] != "assistant":
        errs.append(f"{loc}: the last message must be the assistant answer to learn")
    return errs


# ----------------------------------------------------------------------------- main checks
def validate(approved: Path, heldout: Path, eval_cases: Path | None, threshold: float, ngram: int,
             write: bool = True, out_dir: Path = OUT) -> tuple[bool, dict]:
    errors: list[str] = []
    warnings: list[str] = []
    train_files, held_files = jsonl_files(approved), jsonl_files(heldout)

    train: list[tuple[str, dict]] = []
    for f in train_files:
        train += read_jsonl(f, errors)
    held: list[tuple[str, dict]] = []
    for f in held_files:
        held += read_jsonl(f, errors)
    if not train:
        errors.append(f"No approved training examples found in {approved}. Training is refused until approved "
                      f"examples exist (see finetune/data/README.md).")
    if not held:
        warnings.append(f"No held-out examples in {heldout}. You need them to compare base vs adapter.")

    for loc, r in train:
        errors += check_schema(loc, r, "train", False)
    for loc, r in held:
        errors += check_schema(loc, r, "heldout", False)

    ids: dict[str, str] = {}
    for loc, r in train + held:
        rid = r.get("id")
        if isinstance(rid, str):
            if rid in ids:
                errors.append(f"{loc}: duplicate id '{rid}' (also at {ids[rid]})")
            ids.setdefault(rid, loc)

    # exact dedupe inside train
    seen: dict[str, str] = {}
    unique: list[tuple[str, dict]] = []
    dropped = 0
    for loc, r in train:
        key = normalize(full_text(r))
        if key in seen:
            warnings.append(f"{loc}: exact duplicate of {seen[key]} - dropped")
            dropped += 1
            continue
        seen[key] = loc
        unique.append((loc, r))

    # near duplicates inside train (reported only)
    sh = [(loc, shingles(user_text(r), ngram), normalize(user_text(r))) for loc, r in unique]
    for i in range(len(sh)):
        for j in range(i + 1, len(sh)):
            s = jaccard(sh[i][1], sh[j][1])
            if s >= threshold:
                warnings.append(f"{sh[i][0]} and {sh[j][0]}: near-duplicate prompts inside train (Jaccard {s:.2f})")

    # overlap: train vs held-out and train vs eval cases
    others: list[tuple[str, str]] = [(f"heldout {loc}", user_text(r)) for loc, r in held]
    eval_n = 0
    if eval_cases and eval_cases.exists():
        for loc, r in read_jsonl(eval_cases, errors):
            others.append((f"eval {loc}", user_text(r)))
            eval_n += 1
    other_sh = [(name, shingles(t, ngram), normalize(t)) for name, t in others if t.strip()]
    overlaps = 0
    for loc, s_train, n_train in sh:
        if not n_train:
            continue
        for name, s_other, n_other in other_sh:
            if n_train == n_other:
                errors.append(f"{loc}: LEAK - identical prompt in {name}")
                overlaps += 1
            else:
                s = jaccard(s_train, s_other)
                contained = (len(n_train) > 40 and n_train in n_other) or (len(n_other) > 40 and n_other in n_train)
                if s >= threshold or contained:
                    errors.append(f"{loc}: LEAK - near-duplicate of {name} (Jaccard {s:.2f}{', contained' if contained else ''})")
                    overlaps += 1

    behaviors = sorted({r.get("behavior") for _, r in unique if isinstance(r.get("behavior"), str)})
    summary = {"validator_version": VALIDATOR_VERSION, "status": "passed" if not errors else "failed",
               "validated_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
               "train_rows": len(unique), "train_duplicates_dropped": dropped, "heldout_rows": len(held),
               "eval_cases_checked": eval_n, "overlaps": overlaps, "behaviors": behaviors,
               "near_dup_threshold": threshold, "ngram": ngram,
               "sources": {str(p.relative_to(ROOT) if p.is_relative_to(ROOT) else p): sha256_file(p)
                           for p in train_files + held_files + ([eval_cases] if eval_cases and eval_cases.exists() else [])},
               "errors": errors, "warnings": warnings}
    ok = not errors
    if write:
        out_dir.mkdir(parents=True, exist_ok=True)
        manifest = out_dir / "manifest.json"
        train_out = out_dir / "train.jsonl"
        if ok:
            train_out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for _, r in unique), encoding="utf-8")
            summary["train_file"] = train_out.name
            summary["train_sha256"] = sha256_file(train_out)
        else:
            train_out.unlink(missing_ok=True)
        manifest.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return ok, summary


def verify_manifest(out_dir: Path = OUT) -> tuple[bool, str, dict]:
    """Used by train_qlora.py: the data gate. Returns (ok, reason, manifest)."""
    mf = out_dir / "manifest.json"
    if not mf.exists():
        return False, "No validation manifest. Run: python finetune/validate_data.py", {}
    m = json.loads(mf.read_text(encoding="utf-8"))
    if m.get("status") != "passed":
        return False, "The last validation FAILED. Fix the errors and re-run validate_data.py.", m
    tf = out_dir / m.get("train_file", "train.jsonl")
    if not tf.exists() or sha256_file(tf) != m.get("train_sha256"):
        return False, "Validated train.jsonl is missing or was modified after validation. Re-run validate_data.py.", m
    for rel, h in m.get("sources", {}).items():
        p = Path(rel) if Path(rel).is_absolute() else ROOT / rel
        if not p.exists() or sha256_file(p) != h:
            return False, f"Source file changed since validation: {rel}. Re-run validate_data.py.", m
    if m.get("train_rows", 0) < 1:
        return False, "No training rows.", m
    return True, "ok", m


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Validate fine-tuning data (schema, approval, dedupe, leakage).")
    ap.add_argument("--approved", type=Path, default=DATA / "approved", help="Folder or .jsonl with approved train rows.")
    ap.add_argument("--heldout", type=Path, default=DATA / "heldout", help="Folder or .jsonl with held-out rows.")
    ap.add_argument("--eval-cases", type=Path, default=ROOT / "eval" / "direct_cases.jsonl")
    ap.add_argument("--threshold", type=float, default=0.6, help="Near-duplicate Jaccard threshold (word n-grams).")
    ap.add_argument("--ngram", type=int, default=3)
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--no-write", action="store_true", help="Only report; don't write train.jsonl/manifest.json.")
    ap.add_argument("--format-check", type=Path, metavar="FILE",
                    help="Schema-check a file that may contain FORMAT EXAMPLE rows (nothing is written).")
    a = ap.parse_args(argv)

    if a.format_check:
        errors: list[str] = []
        rows = read_jsonl(a.format_check, errors)
        marked = 0
        for loc, r in rows:
            errors += check_schema(loc, r, None, True)
            marked += bool(r.get("_format_example"))
        for e in errors:
            print("ERROR", e)
        print(f"{len(rows)} row(s), {marked} marked as FORMAT EXAMPLE (never used for training). "
              f"Schema: {'OK' if not errors else 'FAILED'}")
        return 0 if not errors else 1

    ok, s = validate(a.approved, a.heldout, a.eval_cases, a.threshold, a.ngram, write=not a.no_write, out_dir=a.out)
    for w in s["warnings"]:
        print("WARNING", w)
    for e in s["errors"]:
        print("ERROR  ", e)
    print(f"\ntrain rows: {s['train_rows']} (dropped {s['train_duplicates_dropped']} duplicates), "
          f"heldout rows: {s['heldout_rows']}, eval cases checked: {s['eval_cases_checked']}, behaviors: {s['behaviors']}")
    print("VALIDATION PASSED" if ok else "VALIDATION FAILED - training is refused until this passes")
    if not a.no_write:
        print(f"manifest: {a.out / 'manifest.json'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
