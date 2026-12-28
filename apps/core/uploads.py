from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
DOC_EXT = IMAGE_EXT | {".pdf"}


def _check(upload, allowed):
    if Path(upload.name).suffix.lower() not in allowed:
        raise ValidationError(f"Formato no admitido. Usá: {', '.join(sorted(e[1:] for e in allowed))}.")
    if upload.size > settings.MAX_UPLOAD_MB * 1024 * 1024:
        raise ValidationError(f"El archivo supera los {settings.MAX_UPLOAD_MB} MB.")


def validate_image(upload):
    _check(upload, IMAGE_EXT)


def validate_document(upload):
    _check(upload, DOC_EXT)
