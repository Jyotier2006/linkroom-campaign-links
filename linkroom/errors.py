"""Application errors. HTTP status codes are mapped at the API boundary."""


class LinkMissing(Exception):
    pass


class CodeTaken(Exception):
    pass


class CodeGenerationBusy(Exception):
    pass


class CreationLimited(Exception):
    def __init__(self, retry_after: int, limit: str, reason: str):
        self.retry_after = retry_after
        self.limit = limit
        self.reason = reason
        super().__init__(f"{reason} Try again in {retry_after} seconds.")
