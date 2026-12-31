"""The customer code staff use for a client (e.g. MPJ227: outlet MP, initial J, number 227), as in the old system.
Staff can set it when adding a client or change it later; it must be unique. A next code is suggested from the codes
already used at her outlet."""
import re

from core.errors import BusinessError

CODE_RE = re.compile(r"^(.*?)(\d+)$")


def normalise(raw):
    s = re.sub(r"\s+", " ", str(raw or "")).strip().upper()
    if len(s) > 40:
        raise BusinessError("bad_code", "A customer code can be at most 40 characters")
    if s and not re.fullmatch(r"[A-Z0-9 ()/\-]+", s):
        raise BusinessError("bad_code", "Use letters and numbers only, e.g. MPJ227")
    return s


def check_free(code, exclude_pk=None):
    from people.models import Client
    if not code:
        return
    clash = Client.objects.filter(legacy_code__iexact=code).exclude(pk=exclude_pk).select_related("user").first()
    if clash:
        raise BusinessError("code_exists", f"Customer code {code} already belongs to {clash.user.name}", 409,
                            extra={"client_id": clash.pk})


def suggest(outlet_id, name):
    """Next code in the outlet's own pattern. Prefers codes that end in the client's initial (MPJ… for 'Joyce'),
    else the outlet's most used prefix (e.g. 'SEG 81128' -> 'SEG 81129')."""
    from people.models import Client
    initial = next((ch for ch in str(name or "").upper() if ch.isalpha()), "")
    codes = (Client.objects.filter(home_outlet_id=outlet_id).exclude(legacy_code="")
             .order_by("-id").values_list("legacy_code", flat=True)[:3000]) if outlet_id else []
    by_prefix = {}
    for c in codes:
        m = CODE_RE.match(c.upper().strip())
        if not m or len(m.group(1).strip()) < 2:
            continue
        p, n = m.group(1), m.group(2)
        cur = by_prefix.setdefault(p, [0, 0, len(n)])
        cur[0] += 1
        cur[1] = max(cur[1], int(n))
        cur[2] = max(cur[2], len(n))
    if not by_prefix:
        return ""
    mine = {p: v for p, v in by_prefix.items() if initial and p.rstrip().endswith(initial)}
    pool = mine or by_prefix
    if not mine and initial:
        # same family as the outlet's initial-based codes (e.g. MPA012, MPB044): swap in her initial
        fam = {}
        for p, v in by_prefix.items():
            if len(p) >= 3 and p[-1].isalpha() and not p.endswith(" "):
                fam.setdefault(p[:-1], 0)
                fam[p[:-1]] += v[0]
        if fam and sum(fam.values()) >= sum(v[0] for v in by_prefix.values()) / 2:
            base = max(fam, key=fam.get)
            return f"{base}{initial}{1:03d}"
    p = max(pool, key=lambda k: pool[k][0])
    _, top, width = pool[p]
    code = f"{p}{top + 1:0{width}d}"
    while Client.objects.filter(legacy_code__iexact=code).exists():
        top += 1
        code = f"{p}{top + 1:0{width}d}"
    return code
