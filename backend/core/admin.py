from django.contrib import admin

from core import models as m

for model in (m.Outlet, m.OperatingHours, m.Closure, m.Room, m.Notification, m.PinRequest, m.SystemSetting,):
    admin.site.register(model)

from core.models import AuditLog  # noqa: E402


@admin.register(AuditLog)
class AuditAdmin(admin.ModelAdmin):
    list_display = ("at", "actor", "action", "entity", "entity_id", "outlet", "pin_used")
    list_filter = ("action", "outlet")
    readonly_fields = [f.name for f in AuditLog._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(m.User)
class UserAdmin(admin.ModelAdmin):
    list_display = ("name", "phone", "role", "outlet", "is_active")
    list_filter = ("role", "outlet", "is_active")
    search_fields = ("name", "phone", "staff_code")
    exclude = ("password", "groups", "user_permissions")
