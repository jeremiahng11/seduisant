"""Database file storage: the default when no S3 bucket is configured.

Render's own disks are wiped on every deploy and aren't shared between the two API instances, so files kept there
would disappear. Here files live in Postgres (StoredFile), which persists and is backed up with everything else.
Public files (product photos) are served openly; everything else (selfies, MC documents) only through signed,
short-lived links.
"""
import mimetypes
import os

from django.core import signing
from django.core.files.base import ContentFile
from django.core.files.storage import Storage
from django.utils.deconstruct import deconstructible

PUBLIC_PREFIXES = ("products/",)
LINK_SECONDS = 600


@deconstructible
class DatabaseStorage(Storage):
    def _model(self):
        from core.models import StoredFile
        return StoredFile

    def _open(self, name, mode="rb"):
        f = self._model().objects.filter(name=name).first()
        if f is None:
            raise FileNotFoundError(name)
        return ContentFile(bytes(f.data), name=name)

    def _save(self, name, content):
        content.seek(0)
        data = content.read()
        ctype = getattr(content, "content_type", None) or mimetypes.guess_type(name)[0] or "application/octet-stream"
        self._model().objects.create(name=name, data=data, size=len(data), content_type=ctype[:100])
        return name

    def exists(self, name):
        return self._model().objects.filter(name=name).exists()

    def delete(self, name):
        self._model().objects.filter(name=name).delete()

    def size(self, name):
        return self._model().objects.filter(name=name).values_list("size", flat=True).first() or 0

    def url(self, name):
        base = os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/")
        if name.startswith(PUBLIC_PREFIXES):
            return f"{base}/api/files/{name}"
        return f"{base}/api/files/{name}?s={signing.dumps(name, salt='file')}"


def serve(request, name):
    """GET /api/files/<name> — public for product photos, otherwise a valid signed link is required."""
    from django.http import Http404, HttpResponse
    from core.models import StoredFile
    if not name.startswith(PUBLIC_PREFIXES):
        try:
            if signing.loads(request.GET.get("s", ""), salt="file", max_age=LINK_SECONDS) != name:
                raise Http404
        except signing.BadSignature:
            raise Http404
    f = StoredFile.objects.filter(name=name).first()
    if f is None:
        raise Http404
    r = HttpResponse(bytes(f.data), content_type=f.content_type or "application/octet-stream")
    r["Content-Length"] = f.size
    r["Cache-Control"] = "public, max-age=31536000, immutable" if name.startswith(PUBLIC_PREFIXES) else "private, max-age=300"
    r["X-Content-Type-Options"] = "nosniff"
    return r
