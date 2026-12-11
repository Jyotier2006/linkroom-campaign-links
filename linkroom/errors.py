"""Application errors. HTTP status codes are mapped at the API boundary."""


class LinkMissing(Exception):
    pass


class CodeTaken(Exception):
    pass


class CodeGenerationBusy(Exception):
    pass


class CreationLimited(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after
        super().__init__(f"Try again in {retry_after} seconds.")
