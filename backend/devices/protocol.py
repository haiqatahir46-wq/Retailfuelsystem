"""API 1: the serial messages from a pump's microcontroller to the station's Arduino.

This is the reference implementation. The Arduino sketches in this folder
follow it, tests/test_device_protocol.py checks it, and gateway_sim.py uses
it to play both sides without hardware.

Wire: UART, 9600 baud, 8 data bits, no parity, 1 stop bit. One message per
line of plain ASCII, ending in a newline:

    <type>,<field>,<field>,...*<checksum>\\n

<checksum> is two uppercase hex digits: the XOR of every character before
the '*'. A line with a wrong checksum was garbled on the wire and is
refused, so noise never becomes a reading.

Messages from the microcontroller:

    R,<pump>,<nozzle>,<status>,<litres>,<flow>   a reading
    E,<pump>,<nozzle>,<litres>                   a fill has ended

    <status>  D dispensing, I idle, F fault
    <litres>  litres in the current fill, 2 decimals (0.00 to 99999.99)
    <flow>    litres per minute, 1 decimal (0.0 to 999.9)

The Arduino answers every line with ACK, or NAK,<reason>:
    CHECKSUM  the line was garbled          FORMAT   not a valid message
    RANGE     a number is out of range      DOWN     litres went down mid-fill
    UNKNOWN   the station has no such nozzle
"""
from __future__ import annotations

import re
from dataclasses import dataclass

BAUD = 9600
STATUS = {"D": "dispensing", "I": "idle", "F": "fault"}
MAX_LITRES = 99999.99
MAX_FLOW = 999.9

_NUMBER_2 = re.compile(r"^\d{1,5}(\.\d{1,2})?$")
_NUMBER_1 = re.compile(r"^\d{1,3}(\.\d)?$")
_SMALL_INT = re.compile(r"^[1-9]\d?$")  # 1..99


class ProtocolError(ValueError):
    """A line to refuse; reason is what goes after NAK,"""

    def __init__(self, reason: str, detail: str):
        super().__init__(f"{reason}: {detail}")
        self.reason = reason


@dataclass(frozen=True)
class Reading:
    pump: int
    nozzle: int
    status: str  # dispensing, idle or fault
    litres: float
    flow: float


@dataclass(frozen=True)
class FillEnd:
    pump: int
    nozzle: int
    litres: float


def checksum(body: str) -> str:
    """XOR of every character, as two uppercase hex digits."""
    value = 0
    for char in body:
        value ^= ord(char)
    return f"{value:02X}"


def frame(body: str) -> str:
    """The full line to send for a message body, e.g. 'R,1,1,D,12.50,32.4'."""
    return f"{body}*{checksum(body)}\n"


def reading(pump: int, nozzle: int, status: str, litres: float, flow: float) -> str:
    code = {v: k for k, v in STATUS.items()}[status]
    return frame(f"R,{pump},{nozzle},{code},{litres:.2f},{flow:.1f}")


def fill_end(pump: int, nozzle: int, litres: float) -> str:
    return frame(f"E,{pump},{nozzle},{litres:.2f}")


def parse(line: str) -> Reading | FillEnd:
    """One received line (with or without its newline) as a message, or a
    ProtocolError naming the NAK reason."""
    line = line.strip()
    body, star, given = line.rpartition("*")
    if not star or len(given) != 2:
        raise ProtocolError("FORMAT", "no *checksum at the end")
    if checksum(body) != given.upper():
        raise ProtocolError("CHECKSUM", f"expected {checksum(body)}, got {given}")
    fields = body.split(",")
    kind = fields[0]
    if kind == "R" and len(fields) == 6:
        _, pump, nozzle, status, litres, flow = fields
        if not (_SMALL_INT.match(pump) and _SMALL_INT.match(nozzle) and status in STATUS):
            raise ProtocolError("FORMAT", "pump, nozzle or status")
        if not (_NUMBER_2.match(litres) and _NUMBER_1.match(flow)):
            raise ProtocolError("RANGE", "litres or flow")
        return Reading(int(pump), int(nozzle), STATUS[status], float(litres), float(flow))
    if kind == "E" and len(fields) == 4:
        _, pump, nozzle, litres = fields
        if not (_SMALL_INT.match(pump) and _SMALL_INT.match(nozzle)):
            raise ProtocolError("FORMAT", "pump or nozzle")
        if not _NUMBER_2.match(litres):
            raise ProtocolError("RANGE", "litres")
        return FillEnd(int(pump), int(nozzle), float(litres))
    raise ProtocolError("FORMAT", f"unknown message {body!r}")
