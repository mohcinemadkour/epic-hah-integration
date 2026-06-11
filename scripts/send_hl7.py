#!/usr/bin/env python3
"""Send an HL7 file to an MLLP listener and print the ACK.

MLLP framing: <VT> message <FS><CR>.  (VT=0x0B, FS=0x1C, CR=0x0D)

Usage:
  python3 scripts/send_hl7.py --host localhost --port 6661 --file samples/adt_a01_admit.hl7
"""
import argparse
import socket

VT, FS, CR = b"\x0b", b"\x1c", b"\x0d"


def send(host: str, port: int, path: str) -> str:
    with open(path) as fh:
        msg = fh.read().replace("\n", "\r").encode()
    frame = VT + msg + FS + CR
    with socket.create_connection((host, port), timeout=10) as sock:
        sock.sendall(frame)
        ack = sock.recv(65535)
    return ack.strip(VT + FS + CR).decode(errors="replace")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", type=int, default=6661)
    ap.add_argument("--file", required=True)
    args = ap.parse_args()
    print(send(args.host, args.port, args.file))
