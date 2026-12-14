from django.contrib import admin

from sales import models as m

for model in (m.Invoice, m.InvoiceLine, m.LineCredit, m.PriceOverrideRequest, m.Payment, m.Refund, m.RefundLine,):
    admin.site.register(model)
