"""Short status shown by START_SINGMOTION_AI.bat before the app starts. Reads Modal's bill for this month (the
budget renews on the 1st, like the Modal usage limit it mirrors) and keeps the phone API's budget in step with .env."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from singmotion import cloud  # noqa: E402
from singmotion.config import CLOUD_ENABLED, MAX_JOB_COST_USD, TOTAL_BUDGET_USD  # noqa: E402


def sync_phone_budget() -> str:
    """If the budget in .env differs from the one the phone API uses, copy it over (sync-api)."""
    try:
        import modal
        cfg = modal.Dict.from_name("singmotion-api-config", create_if_missing=True)
        if float(cfg.get("SINGMOTION_TOTAL_BUDGET_USD", -1)) == TOTAL_BUDGET_USD and \
                float(cfg.get("SINGMOTION_MAX_JOB_COST_USD", -1)) == MAX_JOB_COST_USD:
            return "in step with .env"
        cloud.sync_api_secret()
        return f"updated to ${TOTAL_BUDGET_USD:g} from .env"
    except SystemExit as e:   # e.g. no SINGMOTION_API_TOKEN yet
        return f"not updated ({e})"
    except Exception as e:
        return f"not updated ({type(e).__name__})"


def main() -> None:
    spent = cloud.budget_spent_usd()
    left = TOTAL_BUDGET_USD - spent
    e = cloud.estimate(cloud.DEFAULT_MODEL, 10, "Draft (480p)")
    fits = max(0, int(left // (e["usd"] * 1.3))) if e["usd"] else 0   # the budget guard keeps a 1.3x margin
    label = cloud.MODELS[cloud.DEFAULT_MODEL].label.split(" (")[0].replace(" — DEFAULT", "")
    print(f"  Default generator : {label}")
    print(f"  10 s video        : about ${e['usd']:.2f}, about {e['seconds'] / 60:.0f} min ({e['basis']})")
    print(f"  Cloud generation  : {'ENABLED' if CLOUD_ENABLED else 'DISABLED (SINGMOTION_CLOUD_ENABLED=0 in .env)'}"
          f", per-job cap ${MAX_JOB_COST_USD:g}")
    print(f"  Budget this month : ${spent:.2f} spent of ${TOTAL_BUDGET_USD:g} (Modal bill, PC + phone), "
          f"${left:.2f} left (about {fits} video{'s' if fits != 1 else ''} at the default)")
    print(f"  Phone app budget  : {sync_phone_budget()}")
    if fits < 1:
        print("  NOTE: not enough budget left this month. Raise the Modal usage limit and SINGMOTION_TOTAL_BUDGET_USD"
              " in .env to the same amount.")


if __name__ == "__main__":
    main()
