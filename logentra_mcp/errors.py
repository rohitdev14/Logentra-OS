"""Errors safe to show to an MCP caller."""


class LogentraError(Exception):
    def __init__(self, message: str, *, status: int | None = None):
        super().__init__(message)
        self.status = status
