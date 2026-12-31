"""Keep ownership of one check's processes even if its Python poller is killed.

In cf186a0a a detached adapter went on building GCC after Conductor had already
finished recovery. The kernel drops an exclusive file lock even on SIGKILL. A
small observer in its own session waits for that event. It never polls Conductor.
A later worker can collect the same record if the observer also died.
"""
import fcntl
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

log = logging.getLogger(__name__)
DIRECTORY = "CSF_LAUNCH_DIRECTORY"


def directory():
    from common import csf_home
    return Path(csf_home.cache("launches"))


def container_cpu(marker):
    """CPU shares of this launch's disposable containers, including Docker Desktop's VM."""
    if not marker or not (directory() / marker).with_suffix(".docker").exists():
        return 0.
    try:
        ids = subprocess.run(["docker", "ps", "-q", "--no-trunc", "--filter", "label=csf.check=" + marker],
                             capture_output=True, check=True, text=True, timeout=10).stdout.split()
        # An empty argument list would sample every unrelated container on this host.
        if not ids or not all(re.fullmatch("[a-f0-9]{64}", cid) for cid in ids):
            return 0.
        stats = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.CPUPerc}}", *ids],
                               capture_output=True, check=True, text=True, timeout=10)
        return sum(float(value.rstrip("%")) for value in stats.stdout.split() if value.endswith("%")) / 100
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        log.debug("No Docker CPU sample for %s: %s", marker, exc)
        return 0.


def _docker(path):
    # A CLI can die before the daemon removes its container. Only transient
    # containers bearing this launch's random label are ours.
    notice = path.with_suffix(".docker")
    if not notice.exists():
        return True
    try:
        ids = subprocess.run(["docker", "ps", "-aq", "--no-trunc", "--filter", "label=csf.check=" + path.name],
                             capture_output=True, check=True, text=True, timeout=10).stdout.split()
        for cid in ids:
            if not re.fullmatch("[a-f0-9]{64}", cid):
                return False
            inspect = subprocess.run(["docker", "inspect", "--format", "{{.HostConfig.AutoRemove}}", cid],
                                     capture_output=True, text=True, timeout=10)
            if inspect.returncode:
                if "No such" in inspect.stderr:
                    continue
                return False
            if inspect.stdout.strip() != "true":
                continue
            removed = subprocess.run(["docker", "rm", "-f", cid], capture_output=True, text=True, timeout=15)
            if removed.returncode and "No such container" not in removed.stderr:
                return False
        notice.unlink(missing_ok=True)
        return True
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("Docker cleanup pending for %s: %s", path.name, exc)
        return False


def collect(path, *, wait=False):
    """Only the winner of the lock can clean up. An active or draining owner keeps its lock."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return
    with os.fdopen(fd, "rb") as record:
        try:
            fcntl.flock(record, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            return
        if not path.exists() or not os.path.samestat(path.stat(), os.fstat(fd)):
            return
        from common import check_execution
        check_execution.reap_marked(path.name)
        if not check_execution._marked_pids(path.name) and _docker(path):
            path.unlink(missing_ok=True)


def sweep():
    folder = directory()
    if folder.exists():
        for path in folder.iterdir():
            if re.fullmatch("[0-9a-f]{32}", path.name) and not path.is_symlink():
                try:
                    collect(path)
                except OSError:
                    log.exception("Could not collect launch %s, will retry", path.name)


class Guard:
    def __init__(self, marker):
        self.marker = marker
        self.path = directory() / marker
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Publish only after locking. An overlapping startup sweep cannot take
        # a newly created record in the interval before its owner locks it.
        tmp = self.path.with_suffix(".starting")
        self.record = tmp.open("xb")
        try:
            fcntl.flock(self.record, fcntl.LOCK_EX)
            tmp.rename(self.path)
            # No task descriptors, process group, or project import path.
            self.observer = subprocess.Popen(
                [sys.executable, "-IS", str(Path(__file__).resolve()), str(self.path)],
                cwd="/", stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
        except BaseException:
            self.record.close()
            tmp.unlink(missing_ok=True)
            self.path.unlink(missing_ok=True)
            raise

    def configure(self, env):
        from common import csf_home, docker_relay, tool_shims
        env[DIRECTORY] = str(self.path.parent)
        # A plain command or a source-only checkout may have no project tool bin.
        # Never give a command Docker if its original PATH did not provide it.
        path = env.get("PATH", os.defpath)
        docker = shutil.which("docker", path=path)
        if docker and not env.get(docker_relay.ASK_ENV):
            try:
                with open(docker, "rb") as stream:
                    if b"(workers/common/docker_relay.py)" in stream.read(192):
                        return
            except PermissionError:
                pass  # An execute-only Docker binary still works.
            wrapper, = tool_shims.install(csf_home.cache("launch-tools"), ("docker",), docker_relay.SHIM)
            env["PATH"] = str(Path(wrapper).parent) + os.pathsep + path

    def close(self):
        if self.record.closed:
            return
        try:
            if sys.exc_info()[0] is None and _docker(self.path):
                self.path.unlink(missing_ok=True)
        finally:
            self.record.close()
            self.observer.wait()


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    collect(Path(sys.argv[1]), wait=True)
