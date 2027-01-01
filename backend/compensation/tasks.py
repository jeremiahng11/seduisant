from celery import shared_task


@shared_task
def compute_last_month():
    from compensation.services import compute_manager_statement, compute_statement, previous_month
    from people.models import StaffProfile
    y, m = previous_month()
    for sp in StaffProfile.objects.filter(user__is_active=True):
        compute_statement(sp, y, m)
        compute_manager_statement(sp, y, m)
