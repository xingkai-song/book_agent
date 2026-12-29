from hashlib import sha256

from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from backend.accounts.models import Invite, Limits
from backend.errors import Problem


def register(username, password, invite_code):
    token = sha256(invite_code.encode()).hexdigest()
    try:
        with transaction.atomic():
            invite = Invite.objects.select_for_update().filter(
                digest=token, used_at=None, expires__gt=timezone.now()).first()
            if not invite:
                raise Problem("邀请码无效、已使用或已过期。")
            user = User(username=username)
            user.full_clean(exclude=["password"], validate_unique=False)
            validate_password(password, user)
            user.set_password(password)
            user.save()
            Limits.objects.create(user=user)
            invite.used_by, invite.used_at = user, timezone.now()
            invite.save()
    except IntegrityError:
        raise Problem("用户名已被使用。")
    except ValidationError as exc:
        raise Problem(" ".join(exc.messages))
    return user
