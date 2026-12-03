"""Write the paid-provider API keys into this project's .env (hidden input; nothing is printed or logged).

  .venv\\Scripts\\python scripts\\set_keys.py

Press Enter on a prompt to keep the current value. Only the three key lines are changed; the rest of .env is kept.
"""
from __future__ import annotations

import getpass
import re
from pathlib import Path

ENV = Path(__file__).resolve().parent.parent / ".env"
KEYS = [("FAL_KEY", "fal.ai key (fal.ai dashboard -> Keys)"),
        ("WAVESPEED_API_KEY", "WaveSpeedAI key (wavespeed.ai -> Access Keys)"),
        ("HEDRA_API_KEY", "Hedra API key (hedra.com -> API; usually key_id:secret)")]


def main():
    text = ENV.read_text(encoding="utf-8-sig") if ENV.exists() else ""
    lines = text.splitlines()
    current = {m.group(1): m.group(2).strip() for l in lines if (m := re.match(r"\s*([A-Z_]+)\s*=(.*)", l))}
    print(f"Writing to {ENV}\nInput is hidden. Press Enter to keep the current value.\n")
    changed = {}
    for name, hint in KEYS:
        state = "set" if current.get(name) else "empty"
        v = getpass.getpass(f"{name} ({hint}) [currently {state}]: ").strip().strip('"').strip("'")
        if v:
            if any(c.isspace() for c in v):
                print("  contains spaces or line breaks; skipped, try again")
                continue
            changed[name] = v
    for name, v in changed.items():
        for i, l in enumerate(lines):
            if re.match(rf"\s*{name}\s*=", l):
                lines[i] = f"{name}={v}"
                break
        else:
            lines.append(f"{name}={v}")
    if changed:
        ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")
    final = {m.group(1): m.group(2).strip() for l in lines if (m := re.match(r"\s*([A-Z_]+)\s*=(.*)", l))}
    print()
    for name, _ in KEYS:
        print(f"  {name}: {'SET' if final.get(name) else 'still empty'}")
    if final.get("HEDRA_API_KEY") and ":" not in final["HEDRA_API_KEY"]:
        print("  note: the Hedra key has no ':'; the v3 API usually expects key_id:secret")
    print("\nSaved." if changed else "\nNothing changed.")


if __name__ == "__main__":
    main()
