class DomainError(Exception):
    """Base error for business-rule violations; mapped to an HTTP response in main.py."""

    status_code = 400

    def __init__(self, message: str, **extra):
        super().__init__(message)
        self.message = message
        self.extra = extra


class NotFoundError(DomainError):
    status_code = 404


class ConflictError(DomainError):
    status_code = 409


class InsufficientStockError(ConflictError):
    pass


class InvalidOperationError(DomainError):
    status_code = 400
