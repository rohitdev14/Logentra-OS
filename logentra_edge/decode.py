"""Decode data returned by Modbus functions 1 through 4."""
import math

from pymodbus.client import ModbusTcpClient

from .errors import EdgeError


def decode(point, registers):
    try:
        if point.type == "bool":
            raw = float(registers[0])
        else:
            kind = ModbusTcpClient.DATATYPE[point.type.upper()]
            raw = ModbusTcpClient.convert_from_registers(registers, kind, word_order=point.word_order)
        value = float(raw * point.scale + point.offset)
    except (ValueError, TypeError, OverflowError, IndexError):
        raise EdgeError("could not decode the Modbus reply") from None
    if not math.isfinite(raw) or not math.isfinite(value):
        raise EdgeError("decoded value is not finite")
    return raw, value
