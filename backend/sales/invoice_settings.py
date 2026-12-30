"""Invoice branding set by HQ in Settings: the logo printed on every invoice and the Terms & Conditions under it."""
import base64
import io

from django.core.cache import cache
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from core import audit
from core.errors import BusinessError
from core.permissions import HasCap, IsInternal

MAX_LOGO = 1024 * 1024
KEYS = {"logo": "INVOICE_LOGO", "terms": "INVOICE_TERMS"}


def _get(key):
    from core.models import SystemSetting
    v = cache.get(f"setting:{key}")
    if v is None:
        v = SystemSetting.objects.filter(key=key).values_list("value", flat=True).first() or ""
        cache.set(f"setting:{key}", v, 60)
    return v


def logo_bytes():
    """The logo as PNG bytes (or None)."""
    v = _get(KEYS["logo"])
    if not v or "," not in v:
        return None
    try:
        return base64.b64decode(v.split(",", 1)[1])
    except Exception:
        return None


def terms():
    return _get(KEYS["terms"]) or ""


def _clean_logo(f):
    """Any image → a PNG no wider than 1200 px, transparency kept."""
    from PIL import Image
    if f.size > 5 * MAX_LOGO:
        raise BusinessError("too_big", "The logo file is over 5 MB")
    try:
        im = Image.open(f)
        im.load()
    except Exception:
        raise BusinessError("bad_image", "That isn't an image (use PNG or JPG)")
    im = im.convert("RGBA")
    im.thumbnail((1200, 600))
    out = io.BytesIO()
    im.save(out, "PNG", optimize=True)
    if out.tell() > MAX_LOGO:
        raise BusinessError("too_big", "The logo is too detailed; use a smaller image")
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()


@api_view(["GET", "POST"])
@permission_classes([IsInternal])
def invoice_settings(request):
    """GET: logo and terms (any staff, for previews). POST (HQ / Owner, settings.manage): logo file, remove_logo, terms."""
    from core.models import SystemSetting
    if request.method == "POST":
        if not request.user.has_cap("settings.manage"):
            raise BusinessError("forbidden", "Only HQ can change invoice settings", 403)
        changed = {}
        if request.FILES.get("logo"):
            SystemSetting.objects.update_or_create(key=KEYS["logo"], defaults={"value": _clean_logo(request.FILES["logo"])})
            changed["logo"] = "new logo"
        elif str(request.data.get("remove_logo")).lower() in ("1", "true"):
            SystemSetting.objects.filter(key=KEYS["logo"]).delete()
            changed["logo"] = "removed"
        if "terms" in request.data:
            t = str(request.data.get("terms") or "").strip()
            if len(t) > 4000:
                raise BusinessError("too_long", "Terms & Conditions can be up to 4,000 characters")
            before = terms()
            SystemSetting.objects.update_or_create(key=KEYS["terms"], defaults={"value": t})
            if t != before:
                changed["terms"] = {"before": before[:500], "after": t[:500]}
        for k in KEYS.values():
            cache.delete(f"setting:{k}")
        if changed:
            audit.log("settings.invoice", actor=request.user, entity="SystemSetting", entity_id="INVOICE", after=changed)
    return Response({"logo": _get(KEYS["logo"]) or None, "terms": terms()})
