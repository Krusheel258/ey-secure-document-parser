"""Domain-level exceptions mapped to HTTP status codes by the API layer."""


class DomainError(Exception):
    """Base exception for business-rule and invariant violations."""


class UnsupportedFileType(DomainError):
    """Raised when an upload extension or content signature is not permitted."""


class FileTooLarge(DomainError):
    """Raised when an uploaded payload exceeds the configured byte limit."""


class EmptyFile(DomainError):
    """Raised when an uploaded payload contains zero bytes."""


class DocumentNotFound(DomainError):
    """Raised when a document or derived artifact cannot be located."""


class VaultEntryGone(DomainError):
    """Raised when vault keys have expired or been explicitly shredded."""


class InvalidStateError(DomainError):
    """Raised when an operation is disallowed in the document's current state."""
