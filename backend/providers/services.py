from dataclasses import dataclass, field
import uuid

from cryptography.fernet import Fernet, MultiFernet
from django.conf import settings
from django.db import connection, transaction

from backend.engine.ports import ModelRequestError
from backend.infrastructure.llm import Settings, public_base_url, request_model
from backend.errors import Problem

from backend.providers.models import Model, PersonalKey, Provider
from backend.billing.services import begin_test, settle
from backend.accounts.quotas import limits


def cipher():
    if not settings.KEYRING:
        raise Problem("尚未配置密钥保护服务。", 503)
    return MultiFernet([Fernet(k) for k in settings.KEYRING.split(",")])


def seal(value):
    if not 8 <= len(value) <= 2000 or not value.isascii() or any(not 33 <= ord(c) < 127 for c in value):
        raise Problem("API Key 格式错误。")
    return cipher().encrypt(value.encode()).decode()


@dataclass(frozen=True)
class Target:
    base_url: str
    model_name: str
    ciphertext: str = field(repr=False)
    version: uuid.UUID
    platform_model: Model | None = None
    provider: Provider | None = None

    def credentials(self):
        secret = cipher().decrypt(self.ciphertext.encode()).decode()
        return Settings(self.base_url, secret, self.model_name, public_only=self.provider is None)

    def receipt(self):
        # 个人地址、模型名和密钥均不展示在管理站的用量记录里。
        return dict(key_version=self.version, provider=self.provider.name if self.provider else "BYOK",
                    model=self.model_name if self.provider else "自定义")


def personal_target(key):
    if not key.model:
        raise Problem("请先为个人配置填写模型 ID。", 409)
    return Target(key.base_url, key.model, key.ciphertext, key.version)


def resolve(user, source, *, model_id=None, profile_version=None, turn=None):
    if source == "personal" and model_id is None and profile_version:
        key = PersonalKey.objects.select_for_update().filter(user=user, version=profile_version).first()
        if not key:
            raise Problem("个人配置已变更或不可用，请在设置中重新选择。", 409)
        return personal_target(key)
    if source != "platform" or model_id is None or profile_version is not None:
        raise Problem("请重新选择平台模型或个人配置。")
    # 入队只记录同一查询快照。发送前共享锁允许并行读取，并与管理员的修改互斥。
    if turn:
        with connection.cursor() as cursor:
            models = connection.ops.quote_name(Model._meta.db_table)
            providers = connection.ops.quote_name(Provider._meta.db_table)
            cursor.execute(f"SELECT provider_id FROM {models} WHERE id = %s FOR SHARE", [model_id])
            row = cursor.fetchone()
            if row is None:
                raise Problem("平台模型不可用。", 409)
            cursor.execute(f"SELECT id FROM {providers} WHERE id = %s FOR SHARE", [row[0]])
    model = Model.objects.select_related("provider").get(enabled=True, pk=model_id, provider__enabled=True)
    provider = model.provider
    if not provider.platform:
        raise Problem("平台模型不可用。", 409)
    if turn and (turn.key_version, turn.provider_version, turn.model_version) != (
        provider.platform_version, provider.revision, model.revision
    ):
        raise Problem("平台模型或密钥已变更，请重新选择。", 409)
    return Target(provider.base_url, model.name, provider.platform, provider.platform_version, model, provider)


def catalog():
    return [dict(id=m.pk, name=m.name, provider_name=m.provider.name)
            for m in Model.objects.filter(enabled=True, provider__enabled=True).exclude(provider__platform="")
            .select_related("provider").order_by("provider__name", "name")]


def public_profile(key):
    return dict(id=key.pk, version=key.version, base_url=key.base_url, model=key.model, suffix=key.suffix)


def save_profile(key, base_url, model, api_key):
    if not base_url or not model:
        raise Problem("请填写服务地址与模型 ID。")
    try:
        base = public_base_url(base_url)
    except ValueError:
        raise Problem("请填写公网 HTTPS Base URL，不含凭据、查询参数或 /chat/completions。")
    if not model.isprintable():
        raise Problem("请检查模型 ID。")
    if api_key is not None:
        value = api_key
        key.ciphertext, key.suffix = seal(value), value[-4:]
    elif not key.pk or base != key.base_url:
        raise Problem("新增配置或更换 Base URL 时请重新填写 API Key。")
    key.base_url, key.model, key.version = base, model, uuid.uuid4()
    key.save()
    return public_profile(key)


def profiles(user):
    return [public_profile(key) for key in PersonalKey.objects.filter(
        user=user).defer("ciphertext").order_by("pk")]


def locked_profile(user, pk, version):
    key = PersonalKey.objects.select_for_update().get(user=user, pk=pk)
    if key.version != version:
        raise Problem("个人配置已变更，请重新打开设置。", 409)
    return key


@transaction.atomic
def update_profile(user, pk, version, fields):
    key = locked_profile(user, pk, version) if pk else PersonalKey(user=user)
    if fields is None:
        key.delete()
        return {"ok": True}
    return save_profile(key, **fields)


def test_key(user, pk, version):
    with transaction.atomic():
        limits(user)  # 同一账号的不同配置共用每日测试次数。
        target = personal_target(locked_profile(user, pk, version))
        config = target.credentials()
        call = begin_test(user, target.receipt())
    usage = {}
    try:
        request_model(config, {"messages": [{"role": "user", "content": "Reply OK."}], "max_tokens": 8},
                      usage=usage)
    except (ModelRequestError, OSError, ValueError):
        settle(call, usage, failed=True)
        raise Problem("测试失败，请检查公网 HTTPS 地址、模型 ID、API Key 和余额。", 502)
    settle(call, usage)
    return {"ok": True}
