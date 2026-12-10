class UnknownSchemaVersionError(ValueError):
    def __init__(self, version: int) -> None:
        self.version = version
        super().__init__(f"unknown bar schema version: {version}")
