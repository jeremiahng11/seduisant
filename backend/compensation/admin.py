from django.contrib import admin

from compensation import models as m


class PayrollOnly(admin.ModelAdmin):
    """Salary data: only users with payroll.view (Owner by default) can see these in Django admin."""

    def has_module_permission(self, request):
        return request.user.is_active and request.user.has_cap("payroll.view")

    has_view_permission = lambda self, request, obj=None: request.user.has_cap("payroll.view")  # noqa: E731
    has_change_permission = lambda self, request, obj=None: request.user.has_cap("payroll.manage")  # noqa: E731
    has_add_permission = lambda self, request: request.user.has_cap("payroll.manage")  # noqa: E731
    has_delete_permission = lambda self, request, obj=None: request.user.has_cap("payroll.manage")  # noqa: E731


admin.site.register(m.CommissionRule)
admin.site.register(m.MonthlyTarget)
for model in (m.CommissionStatement, m.SalaryProfile, m.PayItem, m.Payslip):
    admin.site.register(model, PayrollOnly)
