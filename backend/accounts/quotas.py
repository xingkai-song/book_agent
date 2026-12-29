from .models import Limits


def limits(user):
    """在调用方事务内锁定当前用户的配额。"""
    return Limits.objects.select_for_update().get_or_create(user=user)[0]
