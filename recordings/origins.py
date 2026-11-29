from dataclasses import dataclass

from recordings.samples import SampleFormat


@dataclass(frozen=True)
class SourceSpan:
    source_id: str
    start: int
    end: int
    format: SampleFormat
    unit: str = 'frame'

    @classmethod
    def from_record(cls, record):
        return cls(
            source_id=record['source_id'],
            start=record['start'],
            end=record['end'],
            format=SampleFormat(**record['format']),
            unit=record['unit'],
        )


def make_source_span(source_id, start, end, sample_format):
    return SourceSpan(source_id, start, end, sample_format)
