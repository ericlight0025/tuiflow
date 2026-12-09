class TuiflowError(Exception):
    """框架所有錯誤的基底。"""


class ConfigError(TuiflowError):
    """YAML 設定錯誤；path 指出錯在哪，例如 items[0].items[1].service。"""

    def __init__(self, message: str, path: str | None = None, file: str | None = None):
        self.path = path
        self.file = file
        where = " / ".join(x for x in (file, path) if x)
        super().__init__(f"{where}: {message}" if where else message)


class AuthExpired(TuiflowError):
    """登入失效（401、被導到 SSO 頁）。"""


class BatchAlreadyRunning(TuiflowError):
    """同一個批次（menu_key）已經在執行。"""
