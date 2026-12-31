"""The simple swarm: an architect plans and judges, a team of agents builds in one shared tree.

The harness only provisions (a private clone, sessions, the board), fans out, measures the
architect's checks, and loops. Everything that needs judgment (splitting work, committing and
combining it, git refusals, port or file conflicts, wrong checks) is the agents' to reason about."""

from .tasks import (swarm_authoring, swarm_assemble, swarm_design_dispatch, swarm_design_fold, swarm_dispatch, swarm_gap_dispatch, swarm_finish, swarm_formal, swarm_gate, swarm_gate_apply, swarm_gate_plan, swarm_gate_reproduce,  # noqa: F401
                    swarm_item_prep, swarm_item_release, swarm_item_reviewing, swarm_verify_fork,
                    swarm_round, swarm_setup)
from .link import swarm_ci, swarm_delivery, swarm_intake, swarm_pr_ready, swarm_publish  # noqa: F401,E402
from .approval import swarm_permissions  # noqa: F401,E402
from .memory import repo_memory_read, repo_memory_write  # noqa: F401,E402
from .retro import retro_evidence, retro_propose, retro_proposed, retro_record  # noqa: F401,E402
from .qa import qa_kept, qa_kept_again, qa_measure, qa_measure_plan, qa_prepare, qa_round  # noqa: F401,E402
from .qa_runs import qa_live_check, qa_test_run  # noqa: F401,E402
from .product import product_prepare, product_round  # noqa: F401,E402
from .deploy import deploy_build, deploy_prepare, deploy_release, deploy_settle  # noqa: F401,E402
from .console_ops import console_op  # noqa: F401,E402
from .supervisor import supervisor_act, supervisor_deliver, supervisor_gather  # noqa: F401,E402
from .measure import check_run, swarm_patch, measure_alone, measure_build, measure_finish, measure_prepare, measure_settle  # noqa: F401,E402
from .chores import chore_collect, chore_intake, chore_lead, chore_prepare, chore_run  # noqa: F401,E402
from .coder import swarm_coder_evidence, swarm_coder_graph, swarm_coder_resume  # noqa: F401,E402
from .coder_plan import swarm_coder_sections, swarm_coder_assemble  # noqa: F401,E402
from .coder_pass import swarm_coder_checkpoint  # noqa: F401,E402
from .commit import swarm_commit  # noqa: F401,E402
from .spec_check import swarm_spec_check  # noqa: F401,E402
from .coder_components import component_test, swarm_coder_check_components, swarm_coder_component_graph, swarm_coder_component_map, swarm_coder_build_review, swarm_coder_fan_out, swarm_coder_statements  # noqa: F401,E402
