"""The one error for everything that the rules in docs/api.md do not allow."""

from collections.abc import Iterable, Mapping


class Refused(Exception):
    """`code` is one of the codes in docs/api.md. The API adds the matching status."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        fields: Mapping[str, str] | None = None,
        retry_after: int | None = None,  # seconds
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.fields = fields
        self.retry_after = retry_after


def invalid_fields(message: str, names: Iterable[str]) -> Refused:
    return Refused("invalid", message, fields=dict.fromkeys(names, "invalid"))
