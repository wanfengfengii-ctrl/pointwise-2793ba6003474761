from dataclasses import dataclass

from contracts import Unknown, identifier
from recordings.samples import SampleFormat, count_sample_frames


@dataclass(frozen=True)
class RecordedSource:
    source_id: str
    data: bytes
    format: SampleFormat

    @property
    def sample_range(self):
        return 0, count_sample_frames(self.data, self.format)


def find_source(db, source_id):
    identifier(source_id)
    row = db.execute(
        '''SELECT data, rate, channels, sample_width
           FROM sources WHERE source_id = ?''',
        (source_id,),
    ).fetchone()
    if row is None:
        return None
    data, rate, channels, sample_width = row
    return RecordedSource(source_id, data, SampleFormat(rate, channels, sample_width))


def get_source(db, source_id) -> RecordedSource:
    source = find_source(db, source_id)
    if source is None:
        raise Unknown('unknown_source')
    return source


def get_sample_range(db, source_id):
    return get_source(db, source_id).sample_range
