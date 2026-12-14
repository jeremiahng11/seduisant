from django.contrib import admin

from workforce import models as m

for model in (m.Device, m.ClockEvent, m.AttendanceCorrection, m.LeaveType, m.LeaveEntitlement, m.LeaveRequest, m.ExtraHoursClaim, m.TimeOffUse, m.TimeCreditEntry, m.ExtraHoursPermission,):
    admin.site.register(model)
