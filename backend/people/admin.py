from django.contrib import admin

from people import models as m

for model in (m.CommissionGroup, m.StaffProfile, m.Assignment, m.Shift, m.Client, m.PackageBalance, m.SessionLedger,):
    admin.site.register(model)
