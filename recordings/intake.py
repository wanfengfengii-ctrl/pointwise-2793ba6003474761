from contracts import Conflict, Invalid, identifier, transaction
from recordings.queries import RecordedSource, find_source, get_sample_range
from recordings.samples import SampleFormat, count_sample_frames


def initialize_sources(db):
    db.execute('''CREATE TABLE IF NOT EXISTS sources (
        source_id TEXT PRIMARY KEY,
        data BLOB NOT NULL,
        rate INTEGER NOT NULL CHECK (rate > 0),
        channels INTEGER NOT NULL CHECK (channels > 0),
        sample_width INTEGER NOT NULL CHECK (sample_width > 0)
    )''')


def register_source(db, source_id, data, sample_format, *, preserve_existing=False):
    identifier(source_id)
    if not isinstance(sample_format, SampleFormat):
        raise Invalid('invalid_sample_format')
    count_sample_frames(data, sample_format)
    proposed = RecordedSource(source_id, data, sample_format)
    with transaction(db, write=True):
        existing = find_source(db, source_id)
        if existing is None:
            db.execute(
                '''INSERT INTO sources (source_id, data, rate, channels, sample_width)
                   VALUES (?, ?, ?, ?, ?)''',
                (source_id, data, sample_format.rate,
                 sample_format.channels, sample_format.sample_width),
            )
        elif existing != proposed and not preserve_existing:
            raise Conflict('source_id_conflict')
        return {
            'source_id': source_id,
            'receipt': f'source:{source_id}',
            'sample_range': get_sample_range(db, source_id),
        }
