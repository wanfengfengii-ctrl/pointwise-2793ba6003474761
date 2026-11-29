from dataclasses import asdict, dataclass

from recordings.origins import SourceSpan


@dataclass(frozen=True)
class PacketLine:
    slot: int
    data: bytes
    edition_id: str
    origin: SourceSpan
    receipt: str

    def to_record(self):
        record = asdict(self)
        record['data'] = self.data.hex()
        return record

    @classmethod
    def from_record(cls, record):
        return cls(
            record['slot'], bytes.fromhex(record['data']), record['edition_id'],
            SourceSpan.from_record(record['origin']), record['receipt'],
        )


def build_packet_lines(deliveries):
    return tuple(
        PacketLine(part.slot, part.data, part.edition_id, part.origin, part.receipt)
        for part in sorted(deliveries, key=lambda part: part.slot)
    )
