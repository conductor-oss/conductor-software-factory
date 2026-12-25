"""Policy for routing launches and accessing the worker's local resources."""
from importlib import import_module
import os


class WorkerPolicy:
    use_host_credentials = True

    def domain(self, preferred, hostname):
        return preferred or hostname or "worker"

    def selectable(self, domain):
        return True

    def admit(self, task, workflow, repo_path):
        return None

    def operation(self, name, args, handler):
        if handler:
            return handler(**args)
        raise ValueError(f"Unknown console operation: {name!r}")


module = os.getenv("FACTORY_WORKER_POLICY")
policy = import_module(module).policy if module else WorkerPolicy()
