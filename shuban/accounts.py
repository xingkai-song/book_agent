from hashlib import sha256

from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from .http import Problem, endpoint, payload, string
from .models import Invite, Limits


@endpoint("GET")
def me(request):
    if not request.user.is_authenticated:
        raise Problem("请登录。", 401)
    return {"username": request.user.username, "id": request.user.pk}


@endpoint("POST")
def sign_in(request, action):
    if action == "logout":
        logout(request)
        return {"ok": True}
    data = payload(request, "username", "password", "invite")
    username = User.normalize_username(string(data, "username", 150))
    string(data, "password", 512)
    password = data["password"]
    if action == "register":
        token = sha256(string(data, "invite").encode()).hexdigest()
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
    else:
        user = authenticate(request, username=username, password=password)
        if not user:
            raise Problem("用户名或密码错误。", 401)
    login(request, user)
    return {"username": user.get_username(), "id": user.pk}
