"""Supporting-document validation.

Checks the extension, the size and the file's real signature ("magic
bytes"), so a renamed executable or script cannot be uploaded as a PDF.
Files are saved under random names in PRIVATE_MEDIA_ROOT and only served
through an authorised download view.
"""
from pathlib import Path

from core.models import PortalSettings

SIGNATURES = {
    "pdf": [b"%PDF-"],
    "png": [b"\x89PNG\r\n\x1a\n"],
    "jpg": [b"\xff\xd8\xff"],
    "jpeg": [b"\xff\xd8\xff"],
}
CONTENT_TYPES = {"pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg"}


def validate_upload(upload, settings_obj=None):
    """Return a list of human-readable problems with one uploaded file (empty = OK)."""
    cfg = settings_obj or PortalSettings.load()
    problems = []
    name = Path(upload.name).name
    ext = Path(name).suffix.lower().lstrip(".")
    allowed = cfg.extension_list
    if ext not in allowed:
        problems.append(f"“{name}” is not an accepted file type. Allowed: {', '.join(e.upper() for e in allowed)}.")
        return problems
    limit = cfg.max_upload_mb * 1024 * 1024
    if upload.size > limit:
        problems.append(f"“{name}” is larger than {cfg.max_upload_mb} MB.")
        return problems
    if upload.size == 0:
        problems.append(f"“{name}” is empty.")
        return problems
    head = upload.read(16)
    upload.seek(0)
    if not any(head.startswith(sig) for sig in SIGNATURES[ext]):
        problems.append(f"“{name}” does not look like a genuine {ext.upper()} file.")
    return problems


def content_type_for(name):
    return CONTENT_TYPES.get(Path(name).suffix.lower().lstrip("."), "application/octet-stream")
