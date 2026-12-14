class DomainError(Exception):
    """A rule of our service was broken. The API layer decides which HTTP status each one becomes."""


class UnsupportedFileType(DomainError):
    pass


class FileTooLarge(DomainError):
    pass


class EmptyFile(DomainError):
    pass


class DocumentNotFound(DomainError):
    pass


class VaultEntryGone(DomainError):
    """Retention ran out or the document was deleted: the originals are shredded."""


class InvalidStateError(DomainError):
    """Operation not allowed in the document's current lifecycle state."""
