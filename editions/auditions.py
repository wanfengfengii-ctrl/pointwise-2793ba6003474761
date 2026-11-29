from dataclasses import dataclass

from editions.freeze import get_frozen_edition
from editions.manifests import get_manifest_slot
from recordings.origins import SourceSpan


@dataclass(frozen=True)
class AuditionSegment:
    edition_id: str
    slot: int
    data: bytes
    origin: SourceSpan


def read_audition(db, edition_id, slot=None):
    manifest = get_frozen_edition(db, edition_id)
    segments = manifest.segments if slot is None else (get_manifest_slot(manifest, slot),)
    return tuple(
        AuditionSegment(edition_id, part.slot, part.data, part.origin)
        for part in segments
    )
