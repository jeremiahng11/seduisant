from django.contrib import admin

from catalog import models as m

for model in (m.Category, m.Service, m.Package, m.Product, m.Stock, m.PromoCampaign, m.PromoItem,):
    admin.site.register(model)
