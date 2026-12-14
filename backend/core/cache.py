"""Short-lived shared cache for public, identical-for-everyone responses (catalog, outlets).

Bumping the version on any catalog/outlet write makes every cached copy stale at once.
"""
from django.core.cache import cache
from rest_framework.response import Response


def version(ns):
    return cache.get(f"ver:{ns}", 0)


def bump(ns):
    try:
        cache.incr(f"ver:{ns}")
    except ValueError:
        cache.set(f"ver:{ns}", 1, None)


class PublicCacheMixin:
    """Cache list/retrieve for clients and anonymous visitors (internal users always get live data)."""

    cache_ns = "catalog"
    cache_seconds = 60

    def _public(self, request):
        u = request.user
        return not (u.is_authenticated and u.is_internal)

    def _cached(self, request, fn, *args, **kwargs):
        if not self._public(request):
            return fn(request, *args, **kwargs)
        key = f"pub:{self.cache_ns}:{version(self.cache_ns)}:{request.get_full_path()}"
        data = cache.get(key)
        if data is None:
            data = fn(request, *args, **kwargs).data
            cache.set(key, data, self.cache_seconds)
        return Response(data)

    def list(self, request, *args, **kwargs):
        return self._cached(request, super().list, *args, **kwargs)

    def retrieve(self, request, *args, **kwargs):
        return self._cached(request, super().retrieve, *args, **kwargs)

    def perform_create(self, serializer):
        super().perform_create(serializer)
        bump(self.cache_ns)

    def perform_update(self, serializer):
        super().perform_update(serializer)
        bump(self.cache_ns)

    def perform_destroy(self, instance):
        super().perform_destroy(instance)
        bump(self.cache_ns)
