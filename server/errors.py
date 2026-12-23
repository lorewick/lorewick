"""Shared error types.

Lives in its own module so api.py and wizard.py can raise the same
client-error type without importing each other (api imports wizard).
Stdlib only — the core stays dependency-free.
"""


class ApiError(ValueError):
    """Client error: bad request, an HTTP status code and an optional i18n key.

    ``code`` is the HTTP status to answer with (400/404/…); ``key`` is a
    machine-readable identifier (e.g. ``"err.wizard_no_material"``) that the
    web UI maps to a localized toast through its i18n tables — the raw
    ``message`` stays English and serves as the fallback when no translation
    exists. Subclasses ``ValueError`` so existing ``except ValueError``
    handlers and tests keep working unchanged.
    """

    def __init__(self, message, code=400, key=None):
        super().__init__(message)
        self.code = code
        self.key = key
