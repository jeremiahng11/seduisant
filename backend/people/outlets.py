"""Staff who work at more than one outlet: a main outlet (pay, leave approval, her manager) plus the outlets she
also works at. Anyone rostered at an outlet also counts as working there for that period."""
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone


def staff_at(outlet_id, day_from=None, day_to=None):
    """Q for StaffProfile: works at this outlet (main, also works at, or rostered there in the period)."""
    today = timezone.localdate()
    day_from, day_to = day_from or today - timedelta(days=7), day_to or today + timedelta(days=21)
    return (Q(user__outlet_id=outlet_id) | Q(other_outlets__id=outlet_id)
            | Q(shifts__outlet_id=outlet_id, shifts__date__gte=day_from, shifts__date__lte=day_to))


def works_at(staff, outlet_id, day=None):
    from people.models import Shift
    if staff.user.outlet_id == outlet_id or staff.other_outlets.filter(pk=outlet_id).exists():
        return True
    return Shift.objects.filter(staff=staff, outlet_id=outlet_id, date=day or timezone.localdate()).exists()
