import os
from datetime import datetime, time, timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone

os.environ.setdefault("DEBUG", "1")


@pytest.fixture(scope="session")
def django_db_setup(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        call_command("seed_demo")


@pytest.fixture(autouse=True)
def _settings(settings):
    settings.CELERY_TASK_ALWAYS_EAGER = True
    settings.IMPORT_INLINE = True
    # most older tests pay online with the mock provider; pay-at-outlet tests switch this off (fixture outlet_pay)
    settings.SEDUISANT = {**settings.SEDUISANT, "ONLINE_PAYMENTS": True}
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    from django.core.cache import cache
    cache.clear()
    from core.permissions import reset_role_cache
    reset_role_cache()


def user(phone):
    from core.models import User
    return User.objects.get(phone=phone)


@pytest.fixture
def owner(db):
    return user("+60120000001")


@pytest.fixture
def hq(db):
    return user("+60120000002")


@pytest.fixture
def hr(db):
    return user("+60120000003")


@pytest.fixture
def accounts(db):
    return user("+60120000004")


@pytest.fixture
def manager(db):
    return user("+60120000010")


@pytest.fixture
def frontdesk(db):
    return user("+60120000012")


@pytest.fixture
def cindy(db):
    return user("+60120000020")


@pytest.fixture
def wendy(db):
    return user("+60120000021")


@pytest.fixture
def tess(db):
    return user("+60123381029")


@pytest.fixture
def jb(db):
    from core.models import Outlet
    return Outlet.objects.get(code="JB")


@pytest.fixture
def api():
    from rest_framework.test import APIClient

    def make(u=None):
        c = APIClient()
        if u:
            c.force_authenticate(u)
        return c
    return make


def at(day_offset, hh, mm=0):
    d = timezone.localdate() + timedelta(days=day_offset)
    return datetime.combine(d, time(hh, mm), tzinfo=timezone.get_current_timezone())


@pytest.fixture
def svc(db):
    from catalog.models import Service
    return {s.sku: s for s in Service.objects.all()}


@pytest.fixture
def pay_at_booking(db):
    """The older rule: clients may book any app treatment and pay when booking."""
    from core.models import SystemSetting
    SystemSetting.objects.update_or_create(key="CLIENT_BOOK_OWNED_ONLY", defaults={"value": False})
    from django.core.cache import cache
    cache.delete("setting:CLIENT_BOOK_OWNED_ONLY")


@pytest.fixture
def outlet_pay(db):
    from core.models import SystemSetting
    SystemSetting.objects.update_or_create(key="ONLINE_PAYMENTS", defaults={"value": False})
    from django.core.cache import cache
    cache.delete("setting:ONLINE_PAYMENTS")
