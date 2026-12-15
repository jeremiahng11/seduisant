from django.core.exceptions import PermissionDenied as DjPermissionDenied
from django.core.exceptions import ValidationError as DjValidationError
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_handler


class BusinessError(Exception):
    """A rule was broken. `code` is stable for the front end; `detail` is shown to the user."""

    def __init__(self, code, detail, status_code=400, extra=None):
        super().__init__(detail)
        self.code, self.detail, self.status_code, self.extra = code, detail, status_code, extra or {}


def exception_handler(exc, context):
    from django.core.exceptions import ObjectDoesNotExist
    from django.utils.datastructures import MultiValueDictKeyError
    if isinstance(exc, (MultiValueDictKeyError, KeyError)):
        key = str(exc.args[0]) if exc.args else "field"
        return Response({"code": "missing_field", "detail": f"'{key.strip(chr(39))}' is required"},
                        status=status.HTTP_400_BAD_REQUEST)
    if isinstance(exc, ObjectDoesNotExist):
        return Response({"code": "not_found", "detail": str(exc) or "Not found"}, status=status.HTTP_404_NOT_FOUND)
    from decimal import InvalidOperation
    if isinstance(exc, (ValueError, InvalidOperation)) and context.get("request") is not None:
        # bad user input (dates, numbers, ids). Real programming errors still surface as TypeError/AttributeError.
        return Response({"code": "bad_value", "detail": str(exc)[:200]}, status=status.HTTP_400_BAD_REQUEST)
    if isinstance(exc, BusinessError):
        return Response({"code": exc.code, "detail": exc.detail, **exc.extra}, status=exc.status_code)
    if isinstance(exc, DjPermissionDenied):
        return Response({"code": "forbidden", "detail": str(exc) or "Not allowed"}, status=status.HTTP_403_FORBIDDEN)
    if isinstance(exc, DjValidationError):
        return Response({"code": "invalid", "detail": exc.messages}, status=status.HTTP_400_BAD_REQUEST)
    return drf_handler(exc, context)
