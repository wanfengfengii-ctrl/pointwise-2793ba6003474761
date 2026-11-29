from dataclasses import dataclass

from recordings.origins import SourceSpan, make_source_span
from recordings.queries import get_source
from recordings.samples import frame_byte_range


@dataclass(frozen=True)
class SlicedSegment:
    data: bytes
    origin: SourceSpan


def slice_source(db, source_id, start, end) -> SlicedSegment:
    source = get_source(db, source_id)
    _, total = source.sample_range
    first, stop = frame_byte_range(start, end, total, source.format)
    origin = make_source_span(source_id, start, end, source.format)
    return SlicedSegment(source.data[first:stop], origin)
