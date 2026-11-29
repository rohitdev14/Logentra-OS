"""The connector's only Modbus request boundary."""
import asyncio

from pymodbus.client import AsyncModbusTcpClient
from pymodbus.exceptions import ModbusException

from .errors import EdgeError


class DeviceUnavailable(EdgeError):
    pass


class ReadFailed(EdgeError):
    pass


class ReadOnlyModbus:
    def __init__(self, device):
        self._device = device
        self._client = AsyncModbusTcpClient(
            device.host, port=device.port, timeout=device.timeout_s, retries=0, reconnect_delay=0,
        )
        self._reads = {
            "coil": self._client.read_coils,
            "discrete": self._client.read_discrete_inputs,
            "holding": self._client.read_holding_registers,
            "input": self._client.read_input_registers,
        }

    async def connect(self):
        try:
            async with asyncio.timeout(self._device.timeout_s):
                if self._client.connected or await self._client.connect():
                    return
        except (OSError, TimeoutError, ModbusException):
            pass
        raise DeviceUnavailable("could not connect to device")

    def close(self):
        self._client.close()

    async def read(self, function, address, count):
        operation = self._reads.get(function)
        if operation is None:
            raise ReadFailed("unsupported Modbus read function")
        if not self._client.connected:
            raise DeviceUnavailable("device connection lost")
        try:
            async with asyncio.timeout(self._device.timeout_s):
                response = await operation(address, count=count, device_id=self._device.unit_id)
        except (OSError, TimeoutError, ModbusException):
            if not self._client.connected:
                raise DeviceUnavailable("device connection lost") from None
            raise ReadFailed("device read failed or timed out") from None
        if response.isError():
            raise ReadFailed("device returned a Modbus exception")
        bits = function in {"coil", "discrete"}
        values = response.bits if bits else response.registers
        expected = (count + 7) // 8 * 8 if bits else count
        if len(values) != expected:
            raise ReadFailed("device reply has an unexpected length")
        return values[:count]
