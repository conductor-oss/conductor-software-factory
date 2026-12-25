"""Bounded raster attachments supplied with a run description."""
import base64
import binascii
import io
import os
from contextlib import contextmanager
from pathlib import Path
import uuid

from common import git

FOLDER = ".cc-cache/description-images"
NOTE = f"Reference images for this request are in `{FOLDER}/`. Open them to inspect the visual details."
MAX_IMAGES = 4
MAX_BYTES = 384 * 1024
PREFIX = "data:image/jpeg;base64,"


def validate(images):
    if images is None or images == []:
        return []
    if not isinstance(images, list) or not 1 <= len(images) <= MAX_IMAGES:
        raise ValueError("Attach up to four images per description.")
    from PIL import Image
    total = 0
    decoded = []
    for value in images:
        if not isinstance(value, str) or not value.startswith(PREFIX) or len(value) > len(PREFIX) + MAX_BYTES * 4 // 3:
            raise ValueError("Invalid or oversized pasted image.")
        try:
            data = base64.b64decode(value[len(PREFIX):], validate=True)
            total += len(data)
            if total > MAX_BYTES:
                raise ValueError("The pasted images exceed 384 KiB in total.")
            with Image.open(io.BytesIO(data), formats=["JPEG"]) as image:
                if max(image.size) > 2048:
                    raise ValueError("The pasted image exceeds 2048 pixels.")
                image.load()
        except (OSError, binascii.Error, Image.DecompressionBombError) as exc:
            raise ValueError("Could not decode the pasted image.") from exc
        decoded.append(data)
    return decoded


def attach(values, images, field="description"):
    validate(images)
    if images:
        values["descriptionImages"] = images
        text = str(values.get(field) or "").removesuffix(NOTE).rstrip()
        values[field] = (text + "\n\n" + NOTE).strip()


@contextmanager
def directory(work):
    fd = os.open(work, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in FOLDER.split("/"):
            try:
                os.mkdir(part, mode=0o700, dir_fd=fd)
            except FileExistsError:
                pass
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def materialize(work, images):
    data = validate(images)
    if not data:
        return
    _write(work, data)


def _write(work, data, *, repository=True):
    if repository and git.git(work, "ls-files", "--", FOLDER).stdout:
        raise ValueError("The repository already uses the description image directory.")
    if repository:
        git.exclude_path(work, "/" + FOLDER + "/")
    with directory(work) as fd:
        for ix, raw in enumerate(data, 1):
            tmp = uuid.uuid4().hex
            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd), "wb") as f:
                f.write(raw)
            os.replace(tmp, f"image-{ix}.jpg", src_dir_fd=fd, dst_dir_fd=fd)


def copy_to(work, destination):
    source = Path(work) / FOLDER
    if source.parent.is_symlink() or source.is_symlink() or not source.is_dir():
        return
    images = []
    with directory(work) as fd:
        for ix in range(1, MAX_IMAGES + 1):
            try:
                blob = os.open(f"image-{ix}.jpg", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            except FileNotFoundError:
                break
            with os.fdopen(blob, "rb") as f:
                raw = f.read(MAX_BYTES + 1)
            images.append(PREFIX + base64.b64encode(raw).decode("ascii"))
    if images:
        _write(destination, validate(images), repository=False)
