"""Which clients a staff member may see.

Front desk / outlet managers (bookings.outlet) see their outlet; HQ, accounts (bookings.all / reports.group) see all.
Everyone else (beauticians and similar) follows the company setting STAFF_CLIENT_ACCESS, or their own override:
  OWN     clients assigned to them (consultant), tagged to them, or whom they have treated
  OUTLET  every client of their outlet (plus their own)
  ALL     every client
  NONE    can't browse clients (they can still pick a client on an invoice by exact mobile number or client code)
"""
from django.db.models import Q

from core import conf

LEVELS = ["OWN", "OUTLET", "ALL", "NONE"]


def company_default():
    v = str(conf.get("STAFF_CLIENT_ACCESS") or "OWN").upper()
    return v if v in LEVELS else "OWN"


def scope_for(user):
    if user.has_cap("bookings.all") or user.has_cap("reports.group"):
        return "ALL"
    if user.has_cap("bookings.outlet"):
        return "OUTLET"
    sp = getattr(user, "staff_profile", None)
    if sp is not None and sp.client_access in LEVELS:
        return sp.client_access
    return company_default()


def own_q(sp):
    return Q(consultant=sp) | Q(tagged_staff=sp) | Q(appointments__therapist=sp) | Q(appointments__performer=sp)


def outlet_q(outlet_id):
    return (Q(home_outlet_id=outlet_id) | Q(appointments__outlet_id=outlet_id)) if outlet_id else Q(pk=None)
