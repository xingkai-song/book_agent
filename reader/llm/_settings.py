# [Layer 1 · LLM 模块 · 内部实现] 模型服务设置持久化。普通配置原子写入 settings.json，API Key 单独保存于 .env。
from collections.abc import Mapping
import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from typing import Any, cast
from urllib.parse import SplitResult, urlsplit

from dotenv import dotenv_values, set_key

from ._types import Provider, Settings


API_KEY_ENV: str = "BOOK_AGENT_API_KEY"


def _provider(value: object) -> Provider:
    if value in ("openai", "codex", "antigravity"):
        return cast(Provider, value)
    raise ValueError("请选择支持的 AI 服务。")


def _text(values: Mapping[str, object], name: str, maximum: int) -> str:
    value: object = values.get(name, "")
    if not isinstance(value, str) or len(value) > maximum:
        raise ValueError("设置字段格式不正确。")
    return value.strip()


def _validate_base_url(value: str) -> str:
    # 远程模型必须使用 HTTPS。本机回环地址允许 HTTP，供本地模型和测试替身使用。
    url: SplitResult = urlsplit(value)
    if (
        not url.hostname or url.username or url.password or url.query or url.fragment
        or url.scheme not in {"http", "https"}
        or (url.scheme == "http" and url.hostname not in {"localhost", "127.0.0.1", "::1"})
    ):
        raise ValueError("请输入 HTTPS 的模型 Base URL。本机模型服务可使用 HTTP。")
    return value.rstrip("/")


class SettingsFile:
    """模型配置持久化管理器（Layer 1）。

    普通偏好原子写入 data/settings.json，API Key 单独写入项目 .env，
    并负责旧版 settings.json 内 Key 的自动迁移及切换 Base URL 时的凭据清理。
    """

    def __init__(self, root: Path, env_path: Path) -> None:
        self.path: Path = root / "settings.json"  # 存放普通偏好设置的 JSON 文件路径
        self.env_path: Path = env_path  # 单独存储 API Key 的 .env 文件路径
        self._lock: Lock = Lock()  # 串行化读写与迁移，防止并发覆盖
        self._migrate_legacy_key()

    def load(self, provider: Provider | None = None) -> Settings:
        with self._lock:
            active, profiles = self._profiles()
            return profiles[provider or active]

    def public(self) -> dict[str, object]:
        with self._lock:
            return self._public(*self._profiles())

    @staticmethod
    def _public(active: Provider, profiles: dict[Provider, Settings]) -> dict[str, object]:
        return {**profiles[active].public(), "profiles": {k: v.public() for k, v in profiles.items()}}

    @staticmethod
    def _candidate(values: Mapping[str, object], profiles: dict[Provider, Settings]) -> Settings:
        provider = _provider(values.get("provider", "openai"))
        old = profiles[provider]
        url = _validate_base_url(_text(values, "base_url", 1000)) if provider == "openai" else ""
        model = _text(values, "model", 200)
        if provider != "openai" and model and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", model):
            raise ValueError("请填写有效的模型 ID，或留空使用默认模型。")
        key = _text(values, "api_key", 2000)
        if "\r" in key or "\n" in key or (provider != "openai" and key):
            raise ValueError("API Key 格式不正确。")
        if not key and not values.get("clear_key") and url == old.base_url:
            key = old.api_key
        return Settings(url, key, model, provider)

    def preview(self, values: Mapping[str, object]) -> Settings:
        with self._lock:
            return self._candidate(values, self._profiles()[1])

    def save(self, values: Mapping[str, object]) -> dict[str, object]:
        with self._lock:
            _, profiles = self._profiles()
            updated = self._candidate(values, profiles)
            provider = updated.provider
            old = profiles[provider]
            profiles[provider] = updated
            # 只写当前服务的密钥。切换兼容接口地址时先清旧密钥，防止中断后串用。
            previous_key = old.api_key
            if updated.base_url != old.base_url and previous_key:
                self._write_key("")
                previous_key = ""
            self._write_preferences({
                "provider": provider, "base_url": profiles["openai"].base_url,
                "model": profiles["openai"].model, "codex_model": profiles["codex"].model,
                "antigravity_model": profiles["antigravity"].model,
            })
            if updated.api_key != previous_key:
                self._write_key(updated.api_key)
            return self._public(provider, profiles)

    def _preferences(self) -> dict[str, Any]:
        return json.loads(self.path.read_text()) if self.path.is_file() else {}

    def _env_values(self) -> dict[str, str | None]:
        if self.env_path.is_symlink() or (self.env_path.exists() and not self.env_path.is_file()):
            raise ValueError("项目根目录的 .env 必须是普通文件。")
        return dotenv_values(self.env_path, interpolate=False)

    def _profiles(self) -> tuple[Provider, dict[Provider, Settings]]:
        env = self._env_values()
        prefs = self._preferences()
        return _provider(prefs.get("provider", "openai")), {
            "openai": Settings(prefs.get("base_url", Settings.base_url), env.get(API_KEY_ENV) or "", prefs.get("model", "")),
            "codex": Settings("", "", prefs.get("codex_model", ""), "codex"),
            "antigravity": Settings("", "", prefs.get("antigravity_model", ""), "antigravity"),
        }

    def _migrate_legacy_key(self) -> None:
        # 兼容旧版把 Key 存在 settings.json 的情况。已经配置的 .env 优先。
        preferences: dict[str, Any] = self._preferences()
        if "api_key" not in preferences:
            return
        legacy: str | None = preferences.pop("api_key")
        if legacy and API_KEY_ENV not in self._env_values():
            self._write_key(legacy)
        self._write_preferences(preferences)

    def _write_key(self, key: str) -> None:
        if self.env_path.exists():
            self.env_path.chmod(0o600, follow_symlinks=False)
        set_key(self.env_path, API_KEY_ENV, key)

    def _write_preferences(self, values: dict[str, Any]) -> None:
        # 在同一目录写完整临时文件，再原子替换正式文件，避免读到只写了一半的 JSON。
        with NamedTemporaryFile(mode="w", dir=self.path.parent, delete=False) as temporary:
            try:
                json.dump(values, temporary, ensure_ascii=False)
                temporary.flush()
                os.fsync(temporary.fileno())
                os.replace(temporary.name, self.path)
            finally:
                Path(temporary.name).unlink(missing_ok=True)
