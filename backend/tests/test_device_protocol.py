"""API 1, the serial protocol from a pump's microcontroller to the Arduino.
The examples here are the ones in devices/README.md and the spec."""
import pytest

from devices.protocol import FillEnd, ProtocolError, Reading, checksum, fill_end, frame, parse, reading


@pytest.mark.parametrize(
    ("body", "line"),
    [
        ("R,1,1,D,12.50,32.4", "R,1,1,D,12.50,32.4*09\n"),
        ("R,1,1,I,0.00,0.0", "R,1,1,I,0.00,0.0*07\n"),
        ("R,2,1,F,0.00,0.0", "R,2,1,F,0.00,0.0*0B\n"),
        ("E,1,1,25.40", "E,1,1,25.40*44\n"),
        ("R,1,2,D,3.75,30.0", "R,1,2,D,3.75,30.0*3B\n"),
    ],
)
def test_documented_examples(body, line):
    assert frame(body) == line


def test_checksum_is_the_xor_of_every_character():
    # E,1,1,25.40 worked by hand: 0x45 ^ 0x2C ^ 0x31 ^ ... ^ 0x30 = 0x44
    assert checksum("E,1,1,25.40") == "44"
    assert checksum("") == "00"


def test_parse_messages():
    assert parse("R,1,1,D,12.50,32.4*09\n") == Reading(1, 1, "dispensing", 12.5, 32.4)
    assert parse("R,2,1,F,0.00,0.0*0B") == Reading(2, 1, "fault", 0.0, 0.0)
    assert parse("E,1,1,25.40*44\r\n") == FillEnd(1, 1, 25.4)
    assert parse("R,1,1,D,12.50,32.4*09".lower().upper()) == Reading(1, 1, "dispensing", 12.5, 32.4)


def test_builders_round_trip():
    assert parse(reading(3, 2, "idle", 0, 0)) == Reading(3, 2, "idle", 0.0, 0.0)
    assert parse(fill_end(1, 1, 25.4)) == FillEnd(1, 1, 25.4)


@pytest.mark.parametrize(
    ("line", "reason"),
    [
        ("R,1,1,D,12.50,32.4*0A", "CHECKSUM"),  # one bit flipped on the wire
        ("R,1,1,D,12.60,32.4*09", "CHECKSUM"),  # a digit garbled
        ("R,1,1,D,12.50,32.4", "FORMAT"),       # no checksum
        (frame("X,1,1"), "FORMAT"),              # unknown message
        (frame("R,1,1,Z,1.00,1.0"), "FORMAT"),   # unknown status
        (frame("R,0,1,D,1.00,1.0"), "FORMAT"),   # pumps start at 1
        (frame("R,1,1,D"), "FORMAT"),            # fields missing
        (frame("R,1,1,D,-1.00,1.0"), "RANGE"),   # negative litres
        (frame("R,1,1,D,123456.00,1.0"), "RANGE"),
        (frame("R,1,1,D,1.00,1000.0"), "RANGE"),
        (frame("R,1,1,D,1.005,1.0"), "RANGE"),   # more than 2 decimals
        (frame("E,1,1,abc"), "RANGE"),
    ],
)
def test_bad_lines_are_refused_with_a_reason(line, reason):
    with pytest.raises(ProtocolError) as caught:
        parse(line)
    assert caught.value.reason == reason
