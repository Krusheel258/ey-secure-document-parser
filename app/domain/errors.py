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
