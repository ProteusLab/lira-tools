from __future__ import annotations


class AslError(Exception):
    """Base class for asl2lira errors."""


class AslParseError(AslError):
    def __init__(self, message: str, pos: tuple[int, int] | None = None):
        self.message = message
        self.pos = pos
        super().__init__(self._format())

    def _format(self) -> str:
        if self.pos is None:
            return self.message
        line, col = self.pos
        return f"line {line}, col {col}: {self.message}"


class AslUnsupportedError(AslParseError):
    """Raised when a construct is outside the supported ASL subset."""
