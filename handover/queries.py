from contracts import Unknown
from handover.snapshots import get_packet_snapshot


def read_packet(db, packet_id):
    packet = get_packet_snapshot(db, packet_id)
    if packet is not None:
        return packet.result()
    from handover.joint import read_joint_packet

    joint_packet = read_joint_packet(db, packet_id)
    if joint_packet is None:
        raise Unknown('unknown_packet')
    return joint_packet
