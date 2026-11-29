from dataclasses import dataclass

from contracts import Invalid, MAX_SQL_INTEGER


@dataclass(frozen=True)
class SampleFormat:
    rate: int
    channels: int
    sample_width: int

    def __post_init__(self):
        for value in (self.rate, self.channels, self.sample_width):
            if type(value) is not int or not 0 < value <= MAX_SQL_INTEGER:
                raise Invalid('invalid_sample_format')

    @property
    def frame_width(self):
        return self.channels * self.sample_width


def count_sample_frames(data: bytes, sample_format: SampleFormat) -> int:
    if not isinstance(data, bytes) or not data:
        raise Invalid('empty_recording')
    frames, remainder = divmod(len(data), sample_format.frame_width)
    if remainder:
        raise Invalid('incomplete_frame')
    return frames


def frame_byte_range(start, end, total_frames: int, sample_format: SampleFormat):
    if type(start) is not int or type(end) is not int:
        raise Invalid('invalid_frame_range')
    if not 0 <= start < end <= total_frames:
        raise Invalid('invalid_frame_range')
    width = sample_format.frame_width
    return start * width, end * width
