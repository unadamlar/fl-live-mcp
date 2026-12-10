import pytest
from fl_live.curves import _decode, _encode
from fl_live.files_spec import AutomationPoint


def points(*pairs):
    return [AutomationPoint(position_beats=x, value=y, tension=t) for x, y, t in pairs]


# FL 25.2.5 export of a two-point automation envelope, including its non-point metadata.
ORIGINAL = bytes.fromhex(
    "04000000030000000200000000000000"
    "00000000000000a09999e93f00000000"
    "000000000000000000001040000000a0"
    "9999e93f000000000000000201000000"
    "ffffffffffffffffffffffffffffffff"
    "80000000800000000000000080000000"
)


def test_native_envelope():
    original = _decode(ORIGINAL)
    assert [p["position_beats"] for p in original] == [0, 4]
    data = _encode(
        ORIGINAL, points((0, 0.1, 0), (1, 0.8, 0.4), (1, 0.2, 0), (4, 0.9, 0))
    )
    assert data[:8] == ORIGINAL[:8] and data[-36:] == ORIGINAL[-36:]
    result = _decode(data)
    assert [p["position_beats"] for p in result] == [0, 1, 1, 4]
    assert result[1]["tension"] == pytest.approx(0.4)
    assert result[2]["value"] == 0.2


def test_bad_envelope():
    for data in (b"", ORIGINAL[1:], ORIGINAL + b"x", b"bad!" + ORIGINAL[4:]):
        with pytest.raises(ValueError):
            _decode(data)
    for curve in (
        points((1, 0.1, 0), (2, 0.3, 0)),
        points((0, 0.1, 0), (2, 0.5, 0), (1, 0.3, 0)),
    ):
        with pytest.raises(ValueError):
            _encode(ORIGINAL, curve)
