from dataclasses import dataclass

from editions.manifests import ManifestSegment, build_manifest
from recordings.slicing import slice_source


@dataclass(frozen=True)
class SlotSelection:
    slot: int
    source_id: str
    start: int
    end: int


def compose_slots(db, edition_id, selections):
    segments = []
    for selection in selections:
        segment = slice_source(db, selection.source_id, selection.start, selection.end)
        segments.append(ManifestSegment(selection.slot, segment.data, segment.origin))
    return build_manifest(edition_id, segments)
