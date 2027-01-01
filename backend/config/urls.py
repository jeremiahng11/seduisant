from django.conf import settings
from sales import transactions as tx
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenRefreshView

from bookings import api as bookings
from catalog import api as catalog
from compensation import api as comp
from core import api as core
from core import access_api as access
from people import api as people
from sales import api as sales
from sales import einvoice_api as einv
from sales import payments_api as pay
from sales import shop_api as shop
from core import passkeys
from core.session_refresh import Refresh
from catalog import stock_api
from reports import api as reports_api
from core import push_api
from core.storage import serve as serve_file
from workforce import api as wf

from sales import invoice_settings as inv_settings  # noqa: E402
from people.referral import referral_settings  # noqa: E402
from core.pins import pin_rules  # noqa: E402
from workforce import clock_display  # noqa: E402
from sales.trial_credit import trial_credit_settings  # noqa: E402
from sales import payment_setup_api as pay_setup  # noqa: E402

r = DefaultRouter(trailing_slash=False)
r.register("einvoices", einv.EInvoiceViewSet, basename="einvoice")
r.register("outlets", core.OutletViewSet, basename="outlet")
r.register("users", core.UserViewSet, basename="user")
r.register("access/groups", access.GroupViewSet, basename="access-group")
r.register("pin-requests", core.PinRequestViewSet, basename="pinrequest")
r.register("notifications", core.NotificationViewSet, basename="notification")
r.register("audit", core.AuditViewSet, basename="audit")
r.register("categories", catalog.CategoryViewSet, basename="category")
r.register("services", catalog.ServiceViewSet, basename="service")
r.register("packages", catalog.PackageViewSet, basename="package")
r.register("products", catalog.ProductViewSet, basename="product")
r.register("product-combos", catalog.ProductComboViewSet, basename="product-combo")
r.register("product-sets", catalog.ProductSetViewSet, basename="product-set")
r.register("vouchers", catalog.DiscountVoucherViewSet, basename="voucher")
r.register("promos", catalog.PromoViewSet, basename="promo")
r.register("staff", people.StaffViewSet, basename="staff")
r.register("clients", people.ClientViewSet, basename="client")
r.register("shifts", people.ShiftViewSet, basename="shift")
r.register("assignments", people.AssignmentViewSet, basename="assignment")
r.register("commission-groups", people.CommissionGroupViewSet, basename="commissiongroup")
r.register("appointments", bookings.AppointmentViewSet, basename="appointment")
r.register("invoices", sales.InvoiceViewSet, basename="invoice")
r.register("payment-types", pay_setup.PaymentTypeViewSet, basename="payment-type")
r.register("banks", pay_setup.BankViewSet, basename="bank")
r.register("products-owed", sales.ProductOwedViewSet, basename="productowed")
r.register("price-overrides", sales.PriceOverrideViewSet, basename="priceoverride")
r.register("attendance", wf.AttendanceViewSet, basename="attendance")
r.register("attendance-corrections", wf.CorrectionViewSet, basename="correction")
r.register("devices", wf.DeviceViewSet, basename="device")
r.register("leave-types", wf.LeaveTypeViewSet, basename="leavetype")
r.register("leave", wf.LeaveViewSet, basename="leave")
r.register("extra-hours", wf.ExtraHoursViewSet, basename="extrahours")
r.register("time-off", wf.TimeOffViewSet, basename="timeoff")
r.register("hr/extra-hours-permissions", wf.ExtraHoursPermissionViewSet, basename="ehpermission")
r.register("commission/rules", comp.RuleViewSet, basename="commissionrule")
r.register("commission/targets", comp.TargetViewSet, basename="target")
r.register("commission/plans", comp.PlanViewSet, basename="commission-plan")
r.register("commission/managers", comp.ManagerCommissionViewSet, basename="commission-manager")
r.register("commission/manager-statements", comp.ManagerStatementViewSet, basename="commission-manager-statement")
r.register("commission/statements", comp.StatementViewSet, basename="statement")
r.register("payroll/salaries", comp.SalaryViewSet, basename="salary")
r.register("payroll/payslips", comp.PayslipViewSet, basename="payslip")
r.register("payroll/items", comp.PayItemViewSet, basename="payitem")

api = [
    path("auth/otp/request", core.otp_request),
    path("auth/otp/verify", core.otp_verify),
    path("auth/mfa/confirm", core.mfa_confirm),
    path("auth/staff/new-password", core.staff_new_password),
    path("auth/member/login", core.member_login),
    path("auth/member/register", core.member_register),
    path("auth/passkey/login/options", passkeys.login_options),
    path("auth/passkey/login/verify", passkeys.login_verify),
    path("auth/passkey/register/options", passkeys.register_options),
    path("auth/passkey/register/verify", passkeys.register_verify),
    path("files/<path:name>", serve_file),
    path("push/key", push_api.push_key),
    path("me/push/subscribe", push_api.subscribe),
    path("me/push/unsubscribe", push_api.unsubscribe),
    path("me/push/test", push_api.test_push),
    path("me/passkeys", passkeys.my_passkeys),
    path("me/passkeys/<int:pk>", passkeys.remove_passkey),
    path("auth/password", core.change_password),
    path("auth/refresh", Refresh.as_view()),
    path("me", core.me),
    path("me/language", core.my_language),
    path("me/client", people.my_profile),
    path("legacy-bookings", people.legacy_bookings),
    path("team-leave", wf.team_leave),
    path("hr/leave-reset", wf.leave_reset),
    path("hr/leave-template", wf.leave_template),
    path("hr/leave-import", wf.leave_import_view),
    path("shop/checkout", shop.shop_checkout),
    path("shop/sets", catalog.app_sets),
    path("payments/stripe/webhook", pay.stripe_webhook),
    path("payments/stripe/return", pay.stripe_return),
    path("einvoice/status", einv.einvoice_status),
    path("einvoice/test", einv.einvoice_test),
    path("einvoice/company", einv.einvoice_company),
    path("einvoice/consolidate", einv.einvoice_consolidate),
    path("payroll/run", comp.payroll_run),
    path("payroll/publish", comp.payroll_publish),
    path("payroll/mark-paid", comp.payroll_mark_paid),
    path("privacy", core.privacy),
    path("settings/sentry-test", core.sentry_test),
    path("payroll/summary", comp.payroll_summary),
    path("payroll/employer", comp.payroll_employer),
    path("payroll/files", comp.payroll_files),
    path("payroll/files/<str:kind>", comp.payroll_files),
    path("access/features", access.features),
    path("access/roles/<str:role>", access.set_role),
    path("access/users/<int:user_id>", access.check_user),
    path("access/who", access.who_has),
    path("access/client-visibility", access.client_visibility),
    path("pricing/discounts", catalog.discount_limits),
    path("stock", stock_api.balances),
    path("stock/record", stock_api.record),
    path("stock/movements", stock_api.movements),
    path("stock/<int:pk>", stock_api.reorder_level),
    path("me/transactions", tx.my_transactions),
    path("transactions", tx.transactions),
    path("dashboard", core.dashboard),
    path("reports/sales", core.sales_report),
    path("reports", reports_api.catalogue),
    path("reports/<slug:key>", reports_api.run_report),
    path("reports/<slug:key>/export", reports_api.export_report),
    path("health", core.health),
    path("config", core.config),
    path("settings/invoice", inv_settings.invoice_settings),
    path("settings/referral", referral_settings),
    path("settings/pin-rules", pin_rules),
    path("accounts/<int:user_id>/delete", core.account_delete),
    path("accounts/<int:user_id>/resign", core.account_resign),
    path("accounts/<int:user_id>/sign-out", core.account_sign_out),
    path("settings/trial-credit", trial_credit_settings),
    path("pins/today", core.pins_today),
    path("pins/<int:outlet_id>/reveal", core.pin_reveal),
    path("pins/<int:outlet_id>/regenerate", core.pin_regenerate),
    path("availability", bookings.availability),
    path("attendance/kiosk", wf.kiosk),
    path("clock-display/unlock", clock_display.unlock),
    path("clock-display/outlets", clock_display.outlets),
    path("clock-display/qr", clock_display.qr),
    path("settings/clock-display", clock_display.settings_view),
    path("attendance/clock", wf.clock),
    path("attendance/my-qr", wf.my_qr),
    path("attendance/scan", wf.scan),
    path("attendance/day", wf.attendance_day_view),
    path("attendance/mine", wf.my_attendance),
    path("attendance/whos-in", wf.whos_in),
    path("attendance/remark", wf.attendance_remark),
    path("hr/attendance-rules", wf.attendance_rules),
    path("commission/calculator", comp.calculator),
    path("commission/plan-calculator", comp.plan_calculator),
    path("commission/rates-template", comp.rates_template),
    path("commission/rates-upload", comp.rates_upload),
    path("imports", sales.data_import),
    path("imports/staff-template", sales.staff_template),
    path("imports/<int:job_id>", sales.import_job),
    path("", include(r.urls)),
]

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include(api)),
]
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
