"""The Temporal connection offers post-quantum key exchange.

On 2026-12-30 NIST deprecated elliptic curves smaller than 384 bits, disallowed
after 2027, and NSA, CISA and NIST asked everyone to move off them. The shared
Temporal already accepts the hybrid X25519MLKEM768, but temporalio 1.33.0 never
offered it, so every worker connection fell back to plain X25519. TLS picks from
what the client offers, so this reads the ClientHello the SDK really sends.
"""

import asyncio
import struct

import pytest
from temporalio.client import Client, TLSConfig

from fishsense_services_contracts.temporal import TemporalConnection, connect_options

SUPPORTED_GROUPS = 10
X25519MLKEM768 = 0x11EC


def _offered_groups(hello: bytes) -> list[int]:
    """The named groups in a ClientHello (RFC 8446, section 4.1.2)."""
    at = 4 + 2 + 32  # handshake header, legacy version, random
    at += 1 + hello[at]  # session id
    at += 2 + struct.unpack_from("!H", hello, at)[0]  # cipher suites
    at += 1 + hello[at]  # compression methods
    end = at + 2 + struct.unpack_from("!H", hello, at)[0]
    at += 2
    while at < end:
        kind, size = struct.unpack_from("!HH", hello, at)
        at += 4
        if kind == SUPPORTED_GROUPS:
            count = struct.unpack_from("!H", hello, at)[0] // 2
            return list(struct.unpack_from(f"!{count}H", hello, at + 2))
        at += size
    return []


async def _client_hello() -> bytes:
    """What the SDK sends first, to a server that then hangs up."""
    received: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()

    async def accept(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            hello = b""
            # A handshake message may span several TLS records.
            while len(hello) < 4 or len(hello) < 4 + int.from_bytes(hello[1:4]):
                header = await reader.readexactly(5)
                hello += await reader.readexactly(int.from_bytes(header[3:5]))
            if not received.done():
                received.set_result(hello)
        finally:
            writer.close()

    server = await asyncio.start_server(accept, "127.0.0.1", 0)
    async with server:
        port = server.sockets[0].getsockname()[1]
        options = connect_options(
            TemporalConnection(namespace="fishsense", address=f"127.0.0.1:{port}")
        )
        options["tls"] = TLSConfig(domain="temporal.example")
        with pytest.raises(RuntimeError):  # the server hung up
            await asyncio.wait_for(Client.connect(**options), 20)
        return await asyncio.wait_for(received, 1)


def test_the_client_offers_hybrid_post_quantum_key_exchange():
    offered = _offered_groups(asyncio.run(_client_hello()))

    assert X25519MLKEM768 in offered, [hex(group) for group in offered]
