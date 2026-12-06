#!/usr/bin/env python3
"""Record the installed Ollama model's digest and `ollama show` details into config/models.lock.json.

  python scripts/record_model.py              # the app's configured model
  python scripts/record_model.py qwen3:14b
  python scripts/record_model.py qwen3:8b --accept-new   # re-pin after the tag moved upstream

Does not download anything (use fetch_model.py for that). Details come from Ollama's /api/show (the same data
as `ollama show <tag>`): parameter size, quantization, context length, the Modelfile PARAMETER lines, and
SHA-256 hashes of the chat template and license text, so a silent template change is visible in a diff.
Only the lock file is written; config/models.json is left alone (copy the digest there by hand if wanted).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_model as fm  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("model", nargs="?")
    ap.add_argument("--accept-new", action="store_true", help="Overwrite a different pinned digest (old one kept in previous_digests).")
    a = ap.parse_args(argv)
    settings = fm.effective_settings()
    model = a.model or settings.get("model")
    tag, backend = fm.resolve_tag(model)
    if tag is None:
        print(f"Model '{model}' uses the '{backend}' backend; nothing to record.")
        return fm.EXIT_OK
    base = fm.ollama_url(settings)
    try:
        installed = fm.find_installed(fm.list_models(base), tag)
    except fm.Unreachable as e:
        print(f"ERROR: Ollama is not reachable at {base} ({e}).", file=sys.stderr)
        return fm.EXIT_UNREACHABLE
    if installed is None:
        print(f"ERROR: {tag} is not installed. Run: python scripts/fetch_model.py {tag}", file=sys.stderr)
        return fm.EXIT_MISSING
    lock = fm.load_lock()
    pinned = (fm.lock_entry(lock, tag) or {}).get("digest")
    got = installed.get("digest")
    if pinned and pinned != got and not a.accept_new:
        print(fm.mismatch_message(tag, pinned, got), file=sys.stderr)
        return fm.EXIT_MISMATCH
    rec = fm.build_record(base, tag, installed)
    fm.write_record(lock, tag, rec, accept_new=bool(pinned and pinned != got))
    d = rec.get("details") or {}
    print(f"Recorded {tag}: digest {fm.short(got)}, {d.get('parameter_size')}, {d.get('quantization_level')}, "
          f"template sha256 {fm.short(d.get('template_sha256'))}")
    if pinned and pinned != got:
        print(fm.EVAL_REMINDER)
    return fm.EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
