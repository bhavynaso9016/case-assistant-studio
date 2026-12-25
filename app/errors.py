"""Error type for problems with the broker data (guidelines, claims, contracts, follow-ups)."""


class DataError(Exception):
    """The request cannot be done with the data at hand. `not_found` separates 404 from 409."""

    def __init__(self, message: str, not_found: bool = False):
        super().__init__(message)
        self.not_found = not_found
