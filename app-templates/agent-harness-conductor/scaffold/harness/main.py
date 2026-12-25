"""Run every worker of the harness: `uv run python -m harness.main` (CONDUCTOR_SERVER_URL names the server)."""
from conductor.client.automator.task_handler import TaskHandler
from conductor.client.configuration.configuration import Configuration


def main() -> None:
    with TaskHandler(configuration=Configuration(), scan_for_annotated_workers=True,
                     import_modules=["harness.workers"]) as handler:
        handler.start_processes()
        handler.join_processes()


if __name__ == "__main__":
    main()
