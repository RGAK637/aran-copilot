"""CLI entrypoint for running causal fraud scoring and NetworkX ring detection."""

import json

from app.scoring.service import run_scoring_on_db


def main() -> None:
    summary = run_scoring_on_db()
    print(json.dumps(summary.model_dump(), indent=2))


if __name__ == "__main__":
    main()
