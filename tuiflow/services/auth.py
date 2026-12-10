"""可插拔認證。密碼類秘密只從環境變數或 keyring 讀，YAML 只寫名稱。"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Protocol

from tuiflow.errors import ConfigError


class AuthProvider(Protocol):
    name: str

    def apply_http(self, client_kwargs: dict) -> dict: ...  # 加 auth/headers/cookies

    def browser_profile(self) -> Path | None: ...  # Selenium 的 user-data-dir


class NoAuth:
    def __init__(self, name: str = "none", conf: dict | None = None) -> None:
        self.name = name
        self.conf = conf or {}

    def apply_http(self, client_kwargs: dict) -> dict:
        return client_kwargs

    def browser_profile(self) -> Path | None:
        return None

    @property
    def browser(self) -> str:
        return self.conf.get("browser", "edge")


class WindowsSSO(NoAuth):
    """Windows 整合認證。實際用哪個套件待公司確認（Negotiate 或 NTLM）。"""

    def apply_http(self, client_kwargs: dict) -> dict:
        method = self.conf.get("method", "negotiate")
        if method == "negotiate":
            try:
                from httpx_negotiate_sspi import HttpSspiAuth  # type: ignore
            except ImportError as e:
                raise ConfigError("需要 pip install httpx-negotiate-sspi", file=f"auth.{self.name}") from e
            return {**client_kwargs, "auth": HttpSspiAuth()}
        if method == "ntlm":
            try:
                from httpx_ntlm import HttpNtlmAuth  # type: ignore
            except ImportError as e:
                raise ConfigError("需要 pip install httpx-ntlm", file=f"auth.{self.name}") from e
            user = self.conf.get("username") or os.environ.get("USERNAME", "")
            return {**client_kwargs, "auth": HttpNtlmAuth(user, secret(self.conf.get("password_secret", "")))}
        raise ConfigError(f"未知的 method: {method}", file=f"auth.{self.name}")


class BrowserProfile(NoAuth):
    """Selenium 沿用已登入的瀏覽器 profile。"""

    def browser_profile(self) -> Path | None:
        raw = self.conf.get("profile_dir")
        if not raw:
            raise ConfigError("browser_profile 需要 profile_dir", file=f"auth.{self.name}")
        return Path(os.path.expandvars(os.path.expanduser(raw)))


class TokenEnv(NoAuth):
    """API token 從環境變數或 keyring 讀，放進 header。"""

    def apply_http(self, client_kwargs: dict) -> dict:
        token = secret(self.conf.get("token_secret", ""))
        header = self.conf.get("header", "Authorization")
        prefix = self.conf.get("prefix", "Bearer ")
        headers = {**client_kwargs.get("headers", {}), header: prefix + token}
        return {**client_kwargs, "headers": headers}


def secret(name: str) -> str:
    """依名稱讀秘密：先找環境變數，再找 keyring（服務名 tuiflow）。讀到的值登記為不可寫進 log。"""
    from tuiflow.logging_setup import register_secret

    if not name:
        return ""
    if name in os.environ:
        value = os.environ[name]
    else:
        try:
            import keyring  # type: ignore
        except ImportError:
            return ""
        value = keyring.get_password("tuiflow", name) or ""
    register_secret(value)
    return value


AUTH_TYPES: dict[str, type[NoAuth]] = {
    "none": NoAuth,
    "windows_sso": WindowsSSO,
    "browser_profile": BrowserProfile,
    "token_env": TokenEnv,
}


def build_auth(name: str, conf: dict) -> NoAuth:
    t = conf.get("type", "none")
    if t not in AUTH_TYPES:
        raise ConfigError(f"未知的 auth type: {t}（可用：{', '.join(AUTH_TYPES)}）", path=f"auth.{name}.type")
    return AUTH_TYPES[t](name, conf)
