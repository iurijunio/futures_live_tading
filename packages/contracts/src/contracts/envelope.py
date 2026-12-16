import msgspec


class MessageHeader(msgspec.Struct, frozen=True):
    type: str
    schema_version: int
