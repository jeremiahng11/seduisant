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

    def handle(self, *args, **opts):
        phone = re.sub(r"[\s-]", "", os.environ.get("OWNER_PHONE", ""))
        password = os.environ.get("OWNER_PASSWORD", "")
        if phone:
            if User.objects.filter(phone=phone).exists():
                self.stdout.write(f"Owner {phone} already exists, left unchanged.")
            elif len(password) < 10:
                self.stdout.write(self.style.ERROR("OWNER_PASSWORD must be at least 10 characters; Owner not created."))
            elif not re.fullmatch(r"\+\d{9,15}", phone):
                self.stdout.write(self.style.ERROR("OWNER_PHONE must look like +60123456789; Owner not created."))
            else:
                User.objects.create_superuser(phone, password, name=os.environ.get("OWNER_NAME") or "Owner")
                self.stdout.write(self.style.SUCCESS(f"Owner {phone} created."))
        if os.environ.get("SEED_DEMO") == "1":
            if Outlet.objects.exists():
                self.stdout.write("SEED_DEMO=1 ignored: the database already has outlets.")
            else:
                call_command("seed_demo")
                call_command("seed_activity")
                self.stdout.write(self.style.SUCCESS("Demo data loaded (demo staff password: Seduisant#2026)."))
