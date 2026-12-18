"""Runs on every deploy (Render preDeployCommand), after migrations. Safe to repeat.

- OWNER_PHONE / OWNER_NAME / OWNER_PASSWORD: creates the Owner account if that phone number
  doesn't exist yet. It never changes an existing account, so you can remove OWNER_PASSWORD
  from the environment after the first deploy.
- SEED_DEMO=1: loads the demo outlets, staff, clients and bookings, only into an empty database
  (no outlets yet). For demos and testing, never for the real go-live.
"""
import os
import re

from django.core.management import BaseCommand, call_command

from core.models import Outlet, User


class Command(BaseCommand):
    help = "Create the Owner from environment variables and optionally load demo data (idempotent)."

    @staticmethod
    def _unused_client(u):
        """A client account with no bookings, invoices or packages (e.g. made by an early sign-in)."""
        if u.role != "CLIENT" or not hasattr(u, "client"):
            return False
        c = u.client
        return not (c.appointments.exists() or c.invoices.exists() or c.packages.exists())

    def handle(self, *args, **opts):
        from core.api import normalise_phone
        raw = os.environ.get("OWNER_PHONE", "").strip()
        phone = normalise_phone(raw) if raw else ""      # 012-345 6789 / 60123456789 / +60 12... all work
        if phone and not phone.startswith("+"):
            phone = "+" + phone
        if not raw:
            self.stdout.write("OWNER_PHONE is not set: no Owner created.")
        password = os.environ.get("OWNER_PASSWORD", "")
        if phone:
            existing = User.objects.filter(phone=phone).first()
            if existing and self._unused_client(existing) and len(password) >= 10:
                # Someone signed in with this number before the Owner existed, which made an empty
                # client account. Turn that account into the Owner.
                existing.client.delete()
                existing.role, existing.is_staff, existing.is_superuser = "OWNER", True, True
                existing.name = os.environ.get("OWNER_NAME") or existing.name
                existing.set_password(password)
                existing.save()
                from people.models import StaffProfile
                from workforce.services import ensure_entitlements
                sp, _ = StaffProfile.objects.get_or_create(user=existing, defaults={"is_beautician": False})
                ensure_entitlements(sp)
                from core import audit
                audit.log("user.role_change", actor=None, entity="User", entity_id=existing.pk,
                          before={"role": "CLIENT"}, after={"role": "OWNER", "via": "bootstrap (deploy)"})
                self.stdout.write(self.style.SUCCESS(f"Owner {phone} created from an unused client sign-up."))
            elif existing and existing.role == "CLIENT":
                self.stdout.write(self.style.ERROR(
                    f"{phone} is a client account with bookings or purchases, so it was not turned into the Owner. "
                    "Use a different OWNER_PHONE, or ask Rudra Tech to convert it."))
            elif existing:
                self.stdout.write(f"Owner {phone} already exists ({existing.role}), left unchanged.")
            elif len(password) < 10:
                self.stdout.write(self.style.ERROR("OWNER_PASSWORD must be at least 10 characters; Owner not created."))
            elif not re.fullmatch(r"\+\d{9,15}", phone):
                self.stdout.write(self.style.ERROR("OWNER_PHONE must look like +60123456789; Owner not created."))
            else:
                owner = User.objects.create_superuser(phone, password, name=os.environ.get("OWNER_NAME") or "Owner")
                from core import audit
                audit.log("user.create", actor=None, entity="User", entity_id=owner.pk,
                          after={"name": owner.name, "phone": phone, "role": owner.role, "via": "bootstrap (deploy)"})
                self.stdout.write(self.style.SUCCESS(f"Owner {phone} created."))
        if os.environ.get("SEED_DEMO") == "1":
            if Outlet.objects.exists():
                self.stdout.write("SEED_DEMO=1 ignored: the database already has outlets.")
            else:
                call_command("seed_demo")
                call_command("seed_activity")
                self.stdout.write(self.style.SUCCESS("Demo data loaded (demo staff password: Seduisant#2026)."))
