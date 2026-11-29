import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest
from pymodbus.datastore import ModbusDeviceContext, ModbusSequentialDataBlock, ModbusServerContext
from pymodbus.server import ModbusTcpServer

from logentra_edge.__main__ import check
from logentra_edge.modbus import ReadFailed, ReadOnlyModbus
from logentra_edge.outbox import Outbox
from logentra_edge.poller import check_device, next_due, poll_device
from test_edge_config import config, point_map  # noqa: F401


@asynccontextmanager
async def simulator(codes, port=0):
    def trace(sending, pdu):
        if not sending:
            codes.append(pdu.function_code)
        return pdu

    blocks = {key: ModbusSequentialDataBlock(1, values) for key, values in {
        "hr": [0] * 100 + [0x4120, 0], "ir": [20, 21],
        "co": [True] * 8, "di": [False] * 8,
    }.items()}
    context = ModbusServerContext(devices={1: ModbusDeviceContext(**blocks)}, single=False)
    server = ModbusTcpServer(context=context, address=("127.0.0.1", port), trace_pdu=trace)
    await server.serve_forever(background=True)
    try:
        yield server.transport.sockets[0].getsockname()[1]
    finally:
        await server.shutdown()


async def until(test, timeout=3):
    async with asyncio.timeout(timeout):
        while not test():
            await asyncio.sleep(0.01)


def configured_device(config, port):
    return replace(config.devices[0], host="127.0.0.1", port=port, request_gap_ms=0, timeout_s=0.5)


@pytest.mark.asyncio
async def test_parallel_polling_failures_and_reconnect(config, caplog):
    codes = []
    stop = asyncio.Event()
    store = Outbox(config)
    sender = SimpleNamespace(suspended=lambda _: False)
    tasks = []
    try:
        async with simulator(codes) as second_port:
            async with simulator(codes) as first_port:
                first = configured_device(config, first_port)
                flow = replace(first.points[0], interval_s=0.07)
                bad = replace(flow, id="bad", address=200, parameter="bad")
                first = replace(first, points=(flow, bad))
                second = replace(configured_device(config, second_port), id="second", points=tuple(
                    replace(flow, id=function, parameter=function, function=function, address=0,
                            type="uint16" if function == "input" else "bool")
                    for function in ("input", "coil", "discrete")
                ))
                tasks = [asyncio.create_task(poll_device(config, device, store, sender, stop))
                         for device in (first, second)]
                await until(lambda: store.status()["depth"] >= 4)
            await until(lambda: "unavailable" in caplog.text)
            before = store.status()["depth"]
            await until(lambda: store.status()["depth"] > before)
            count = lambda: sum(row.point_id == flow.id for row in store.due(500))
            prior = count()
            async with simulator(codes, first_port):
                await until(lambda: count() > prior)
            assert "point bad failed" in caplog.text
            assert {row.point_id for row in store.due(500)} == {"p101-flow", "input", "coil", "discrete"}
            assert set(codes) == {1, 2, 3, 4}
    finally:
        stop.set()
        await asyncio.gather(*tasks)
        store.close()


@pytest.mark.asyncio
async def test_timeout_and_no_catchup(config):
    handlers = set()
    writers = set()

    async def hanging(reader, writer):
        task = asyncio.current_task()
        handlers.add(task)
        writers.add(writer)
        try:
            while await reader.read(1024):
                pass
        finally:
            writers.discard(writer)
            writer.close()
            await writer.wait_closed()

    socket = await asyncio.start_server(hanging, "127.0.0.1", 0)
    device = configured_device(config, socket.sockets[0].getsockname()[1])
    conn = ReadOnlyModbus(device)
    try:
        async with asyncio.timeout(2):
            await conn.connect()
            with pytest.raises(ReadFailed, match="timed out"):
                await conn.read("holding", 100, 2)
    finally:
        conn.close()
        socket.close()
        await socket.wait_closed()
        for writer in writers.copy():
            writer.close()
        await asyncio.gather(*handlers)
    assert next_due(10, 5, 27) == 30
    assert next_due(10, 5, 25) == 30


@pytest.mark.asyncio
async def test_commissioning_does_not_create_buffer(config, capsys):
    async with simulator([]) as port:
        device = configured_device(config, port)
        result = await check(replace(config, devices=(device,)), "fixture")
        assert result == 0
        assert "| 10.0 | 1.0 | ok" in capsys.readouterr().out
    assert not config.buffer_path.exists()
    assert (await check_device(device))[0][-1] == "could not connect to device"
