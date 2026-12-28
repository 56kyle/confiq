"""Per-field configuration metadata attached via typing.Annotated."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from collections.abc import Callable


@dataclass(frozen=True)
class ConfigField:
    """Attach a pre-validation string parser to a schema field via ``typing.Annotated``.

    Usage::

        allowed_hosts: Annotated[list[str], ConfigField(parser=parse_csv)] = []

    ``ConfigField`` is not a replacement for ``pydantic.Field``: declare field defaults
    and constraints on the schema normally, mark secrets with Pydantic ``SecretStr`` /
    ``SecretBytes`` / ``Secret[T]``, and declare environment-variable aliases on
    ``EnvSource`` / ``DotenvSource``.

    Attributes:
        parser: Callable transforming a raw ``str`` value before Pydantic validation
            (for example, splitting a comma-separated string into a list).
    """

    parser: Callable[[str], object] | None = None
