class UnknownSchemaVersionError(ValueError):
    def __init__(self, version: int) -> None:
        self.version = version
        super().__init__(f"unknown bar schema version: {version}")


class InvalidBarError(ValueError):
    def __init__(self, detail: str) -> None:
        self.detail = detail
        super().__init__(f"invalid bar: {detail}")
