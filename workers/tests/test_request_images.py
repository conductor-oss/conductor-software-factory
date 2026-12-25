import base64
import io
import json
from pathlib import Path

from PIL import Image
import pytest

from common import git, request_images


def jpeg(color):
    buffer = io.BytesIO()
    Image.new("RGB", (20, 20), color).save(buffer, "JPEG")
    return request_images.PREFIX + base64.b64encode(buffer.getvalue()).decode()


def test_a_pasted_image_reaches_the_checkout_and_the_blind_verifier_without_entering_git(tmp_path):
    repo, scratch = tmp_path / "repo", tmp_path / "verifier"
    git.ensure_ready(str(repo))
    scratch.mkdir()
    images = [jpeg("blue"), jpeg("white")]
    request_images.materialize(str(repo), images)
    request_images.copy_to(str(repo), str(scratch))
    for ix, data in enumerate(request_images.validate(images), 1):
        path = Path(request_images.FOLDER) / f"image-{ix}.jpg"
        assert (repo / path).read_bytes() == (scratch / path).read_bytes() == data
    assert not git.git(str(repo), "status", "--porcelain").stdout


def test_corrupt_oversized_or_excess_images_are_rejected():
    for images in (["data:text/html;base64,WA=="], [request_images.PREFIX + "WA=="],
                   [request_images.PREFIX + "A" * 600000], [jpeg("red")] * 5):
        with pytest.raises(ValueError):
            request_images.validate(images)


def test_images_cannot_be_written_through_a_repository_symlink(tmp_path):
    repo = tmp_path / "repo"
    git.ensure_ready(str(repo))
    (repo / ".cc-cache").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(OSError):
        request_images.materialize(str(repo), [jpeg("red")])
    assert not (tmp_path / "description-images").exists()


@pytest.mark.parametrize("workflow,task", [
    ("swarm","swarm_setup"), ("qa","swarm_setup"), ("product","swarm_setup"),
    ("deploy","swarm_setup"), ("pr_review","pr_checkout"), ("chore","chore_intake")])
def test_each_launch_passes_its_reference_images_to_the_worker_that_owns_the_checkout(workflow, task):
    wf = json.loads((Path(__file__).parents[1] / "workflows" / (workflow + ".json")).read_text())
    assert wf["inputTemplate"]["descriptionImages"] == []
    target = next(step for step in wf["tasks"] if step["name"] == task)
    assert target["inputParameters"]["descriptionImages"] == "${workflow.input.descriptionImages}"
