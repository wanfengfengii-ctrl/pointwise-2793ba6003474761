from dataclasses import dataclass

from contracts import Invalid, identifier, slot_number
from recordings.origins import SourceSpan


@dataclass(frozen=True)
class ManifestSegment:
    slot: int
    data: bytes
    origin: SourceSpan


@dataclass(frozen=True)
class EditionManifest:
    edition_id: str
    segments: tuple[ManifestSegment, ...]


def build_manifest(edition_id, segments) -> EditionManifest:
    identifier(edition_id)
    by_slot = {}
    for segment in segments:
        position = slot_number(segment.slot)
        if position in by_slot:
            raise Invalid('duplicate_slot')
        by_slot[position] = segment
    if not by_slot:
        raise Invalid('empty_edition')
    return EditionManifest(edition_id, tuple(by_slot[pos] for pos in sorted(by_slot)))


def get_manifest_slot(manifest: EditionManifest, slot) -> ManifestSegment:
    slot_number(slot)
    for segment in manifest.segments:
        if segment.slot == slot:
            return segment
    raise Invalid('slot_not_in_edition')


def manifest_slots(manifest: EditionManifest):
    return tuple(segment.slot for segment in manifest.segments)
