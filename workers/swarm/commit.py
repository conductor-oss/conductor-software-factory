"""swarm_commit: commit what was built to the run's branch."""
from conductor.client.worker.worker_task import worker_task
from common import git
from common.results import fail, ok


def commit(work, branch, base, message):
    """The branch's latest commit and what changed since `base`. A retry gives the same answer."""
    current = git.git(work, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    if current != branch:
        raise ValueError(f"{work} is on {current}, not on the run's branch {branch}")
    git.stage_all(work)
    if git.git(work, "diff", "--cached", "--quiet", check=False).code:
        git.git(work, "commit", "--quiet", "--no-verify", "-m", message)
    head = git.head(work)
    changes = git.git(work, "diff", "--name-status", "--no-renames", base, head).stdout.splitlines()
    count = lambda *kinds: sum(line.startswith(kinds) for line in changes)
    return dict(branch=branch, base=base, commit=head, changed=head != base,
                files=dict(added=count("A"), modified=count("M", "T"), deleted=count("D")))


@worker_task(task_definition_name="swarm_commit")
def swarm_commit(task):
    try:
        i = task.input_data
        return ok(task, commit(i["workdir"], i["branch"], i["base"], i["message"]))
    except Exception as exc:
        return fail(task, "swarm_commit", exc)
