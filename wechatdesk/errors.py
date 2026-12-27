"""Stable machine-readable failures shared by CLI and MCP."""


class DeskError(Exception):
    def __init__(self, code: str, message: str, **info):
        super().__init__(message)
        self.code, self.info = code, info

    def result(self):
        return {"ok": False, "status": self.code, "message": str(self), **self.info}


def require(ok, code: str, message: str, **details):
    if not ok:
        raise DeskError(code, message, **details)
