"""Run every worker of the pipeline: `uv run python -m mlpipeline.main` (CONDUCTOR_SERVER_URL names the server)."""

from __future__ import annotations

import logging
import os
import sys

from conductor.client.automator.task_handler import TaskHandler
from conductor.client.configuration.configuration import Configuration

log = logging.getLogger(__name__)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if not os.environ.get("CONDUCTOR_SERVER_URL"):
        # Without a server the workers would poll a default address forever; say what is missing instead.
        log.error(
            "CONDUCTOR_SERVER_URL is not set: the workers poll a Conductor server "
            "(python -m mlpipeline.run runs the pipeline without one)"
        )
        return 2
    with TaskHandler(
        configuration=Configuration(), scan_for_annotated_workers=True, import_modules=["mlpipeline.workers"]
    ) as handler:
        handler.start_processes()
        handler.join_processes()
    return 0


if __name__ == "__main__":
    sys.exit(main())
