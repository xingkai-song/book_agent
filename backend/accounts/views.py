from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import User

from backend.accounts.services import register
from backend.config.http import endpoint, payload, string
from backend.errors import Problem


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
        user = register(username, password, string(data, "invite"))
    else:
        user = authenticate(request, username=username, password=password)
        if not user:
            raise Problem("用户名或密码错误。", 401)
    login(request, user)
    return {"username": user.get_username(), "id": user.pk}
