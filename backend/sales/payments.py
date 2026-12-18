"""Payment gateway adapter. `mock` completes instantly (development / demo).

To go live, add a provider class (e.g. iPay88, Razer Merchant Services, Billplz or Stripe FPX) with:
  checkout(appointment, method) -> {"redirect_url": ..., "ref": ...}
  verify_webhook(request) -> (ref, paid: bool)
and set PAYMENT_PROVIDER. The webhook then calls bookings.services.pay_booking.
"""
import secrets

from django.conf import settings


class MockProvider:
    def checkout(self, obj, method):
        """obj: an appointment or an invoice (anything with a code and an amount)."""
        return {"completed": True, "ref": f"MOCK-{secrets.token_hex(4).upper()}", "method": method}


PROVIDERS = {"mock": MockProvider}


def provider():
    return PROVIDERS[settings.SEDUISANT["PAYMENT_PROVIDER"]]()
