from django.contrib import admin

from bookings import models as m

for model in (m.Appointment, m.AppointmentItem, m.TreatmentConfirmation,):
    admin.site.register(model)
