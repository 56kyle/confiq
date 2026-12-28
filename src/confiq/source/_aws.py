"""AWS Secrets Manager configuration source (ADR 0006, 0053)."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any

from confiq._imports import import_optional
from confiq._paths import is_object_mapping
from confiq._paths import validate_str_keyed_mapping
from confiq.exceptions import SourceError
from confiq.exceptions import SourceNotFoundError
from confiq.loader._json import JsonLoader


if TYPE_CHECKING:
    from collections.abc import Mapping
    from types import ModuleType

    from typing_extensions import Protocol

    from confiq.loader._loader import Loader

    class _SecretsClientExceptions(Protocol):
        ResourceNotFoundException: type[Exception]

    class _SecretsClient(Protocol):
        exceptions: _SecretsClientExceptions

        def get_secret_value(self, *, SecretId: str) -> Mapping[str, Any]: ...  # noqa: N803  # matches boto3 keyword argument

    class _BotoSession(Protocol):
        def client(self, service_name: str) -> _SecretsClient: ...


class AwsSecretsManagerSource:
    """Synchronous source reading an AWS Secrets Manager ``SecretString`` (``confiq[aws]``)."""

    def __init__(
        self,
        secret_id: str,
        *,
        region_name: str | None = None,
        profile_name: str | None = None,
        loader: Loader | None = None,
        required: bool = True,
        profile: str | None = None,
    ) -> None:
        """Create an AWS Secrets Manager configuration source.

        Args:
            secret_id: Secret name or ARN in AWS Secrets Manager. Raises ValueError if
                empty.
            region_name: Optional AWS region passed to ``boto3.session.Session``.
            profile_name: Optional AWS credentials profile name passed to ``boto3``.
            loader: Optional Loader used to decode ``SecretString`` (defaults to
                ``JsonLoader()``).
            required: If True (default), raise SourceNotFoundError when the secret does
                not exist; pass ``required=False`` to contribute ``{}``.
            profile: Optional confiq profile tag restricting participation to that
                profile.

        Raises:
            ValueError: If *secret_id* is empty or whitespace-only.
            ImportError: If the ``confiq[aws]`` extra (``boto3``) is not installed.
        """
        if not secret_id.strip():
            raise ValueError("AwsSecretsManagerSource secret_id must not be empty")
        self._secret_id: str = secret_id
        self._region_name: str | None = region_name
        self._profile_name: str | None = profile_name
        self._loader: Loader = loader if loader is not None else JsonLoader()
        self._required: bool = required
        self.profile: str | None = profile
        self._boto3: ModuleType = import_optional("boto3", extra="aws")

    @property
    def name(self) -> str:
        """Return the source identifier."""
        return f"aws-secrets:{self._secret_id}"

    def fetch(self) -> Mapping[str, Any]:
        """Fetch and decode the secret, raising SourceNotFoundError if required and absent (ADR 0040, 0053)."""
        client: _SecretsClient = self._create_secrets_client()
        response: Mapping[object, object] | None = self._fetch_secret_response(client)
        if response is None:
            return {}
        return self._decode(response)

    def _create_secrets_client(self) -> _SecretsClient:
        """Build a boto3 Secrets Manager client, wrapping construction errors in SourceError."""
        try:
            session: _BotoSession = self._boto3.session.Session(  # pyright: ignore[reportAny]  # optional-dep boto3 attr is Any
                profile_name=self._profile_name,
                region_name=self._region_name,
            )
            return session.client("secretsmanager")
        except Exception as error:
            raise SourceError(self.name, str(error)) from error

    def _fetch_secret_response(self, client: _SecretsClient) -> Mapping[object, object] | None:
        """Call get_secret_value, returning None for an absent optional secret."""
        try:
            response: object = client.get_secret_value(SecretId=self._secret_id)
        except client.exceptions.ResourceNotFoundException as error:
            if self._required:
                raise SourceNotFoundError(self.name, f"secret not found: {self._secret_id}") from error
            return None
        except Exception as error:
            raise SourceError(self.name, str(error)) from error
        if not is_object_mapping(response):
            raise SourceError(
                self.name,
                f"get_secret_value() returned unexpected type {type(response).__name__}",
            )
        return response

    def _decode(self, response: Mapping[object, object]) -> Mapping[str, Any]:
        """Extract SecretString from *response* and decode it through the configured Loader."""
        secret_string: object = response.get("SecretString")
        if not isinstance(secret_string, str):
            raise SourceError(
                self.name,
                "secret has no SecretString (binary-only secrets are unsupported)",
            )
        try:
            parsed: object = self._loader.parse(secret_string.encode())
            return validate_str_keyed_mapping(parsed)
        except ImportError:
            raise
        except Exception as error:
            raise SourceError(self.name, str(error)) from error
