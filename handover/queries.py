from contracts import Unknown
from handover.snapshots import get_packet_snapshot


def read_packet(db, packet_id):
    packet = get_packet_snapshot(db, packet_id)
    if packet is None:
        raise Unknown('unknown_packet')
    return packet.result()
