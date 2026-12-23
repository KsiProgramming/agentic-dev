"""Envelope encryption of workspace secrets (a master key wraps one data key per workspace) and
redaction of live secrets from logs and events."""

from agentic_secrets.envelope import decrypt, encrypt, hint, new_dek
from agentic_secrets.errors import SecretDecryptError, SecretsConfigError
from agentic_secrets.keys import (
    KEY_BYTES,
    KeyProvider,
    LocalKeyProvider,
    WrappedKey,
    generate_key_file,
)
from agentic_secrets.patterns import (
    SECRET_PATTERNS,
    redact_patterns,
    redact_patterns_counted,
    redact_patterns_json,
)
from agentic_secrets.redact import (
    REDACTED,
    RedactingFilter,
    install_redaction,
    live_secrets,
    redact,
    redact_json,
    registered,
)

__all__ = [
    "KEY_BYTES",
    "REDACTED",
    "SECRET_PATTERNS",
    "KeyProvider",
    "LocalKeyProvider",
    "RedactingFilter",
    "SecretDecryptError",
    "SecretsConfigError",
    "WrappedKey",
    "decrypt",
    "encrypt",
    "generate_key_file",
    "hint",
    "install_redaction",
    "live_secrets",
    "new_dek",
    "redact",
    "redact_json",
    "redact_patterns",
    "redact_patterns_counted",
    "redact_patterns_json",
    "registered",
]
