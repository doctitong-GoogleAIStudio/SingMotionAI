"""Short status shown by START_SINGMOTION_AI.bat before the app starts (local only; no cloud calls)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from singmotion import cloud  # noqa: E402
from singmotion.config import CLOUD_ENABLED, MAX_JOB_COST_USD, TOTAL_BUDGET_USD  # noqa: E402


def main() -> None:
    spent = cloud.spent_usd()
    left = TOTAL_BUDGET_USD - spent
    e = cloud.estimate(cloud.DEFAULT_MODEL, 10, "Draft (480p)")
    fits = int(left // (e["usd"] * 1.3)) if e["usd"] else 0   # the budget guard keeps a 1.3x margin per job
    label = cloud.MODELS[cloud.DEFAULT_MODEL].label.split(" (")[0].replace(" — DEFAULT", "")
    print(f"  Default generator : {label}")
    print(f"  10 s video        : about ${e['usd']:.2f}, about {e['seconds'] / 60:.0f} min ({e['basis']})")
    print(f"  Cloud generation  : {'ENABLED' if CLOUD_ENABLED else 'DISABLED (SINGMOTION_CLOUD_ENABLED=0 in .env)'}"
          f", per-job cap ${MAX_JOB_COST_USD:g}")
    print(f"  Budget            : ${spent:.2f} spent of ${TOTAL_BUDGET_USD:g}, ${left:.2f} left"
          f" (about {fits} video{'s' if fits != 1 else ''} at the default)")
    if fits < 1:
        print("  NOTE: not enough budget left for another video. Raise SINGMOTION_TOTAL_BUDGET_USD in .env.")


if __name__ == "__main__":
    main()
