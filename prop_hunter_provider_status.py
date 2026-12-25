"""Sanitized source access failures; never include request URLs, keys or bodies."""


class ProviderAccessError(RuntimeError):
    REASONS = {401: "authentication", 402: "payment_or_quota",
               403: "forbidden", 429: "rate_limit"}

    def __init__(self, status_code):
        self.status_code = status_code
        self.reason = self.REASONS[status_code]
        super().__init__(f"HTTP {status_code}: {self.reason}")


def check_provider_access(response):
    if response.status_code in ProviderAccessError.REASONS:
        raise ProviderAccessError(response.status_code)
