#!/usr/bin/env python3

import argparse
import asyncio
import contextlib
import signal
import socket
import sys
from typing import Iterable


def parse_upstream(value: str) -> tuple[str, int]:
    host, sep, port = value.rpartition(":")
    if not sep:
        raise argparse.ArgumentTypeError(f"invalid upstream address: {value}")
    try:
        return host, int(port)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid upstream port in: {value}") from exc


class UdpProxyProtocol(asyncio.DatagramProtocol):
    def __init__(
        self,
        source_ip: str,
        upstreams: Iterable[tuple[str, int]],
        timeout_seconds: float,
    ) -> None:
        self.source_ip = source_ip
        self.upstreams = list(upstreams)
        self.timeout_seconds = timeout_seconds
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr) -> None:
        asyncio.create_task(self._handle_query(data, addr))

    async def _handle_query(self, data: bytes, addr) -> None:
        try:
            response = await self._query_udp_upstream(data)
        except Exception as exc:  # pragma: no cover - best effort logging
            print(f"dns proxy udp query failed for {addr}: {exc}", file=sys.stderr)
            return
        if self.transport is not None:
            self.transport.sendto(response, addr)

    async def _query_udp_upstream(self, data: bytes) -> bytes:
        loop = asyncio.get_running_loop()
        last_error: Exception | None = None

        for host, port in self.upstreams:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.bind((self.source_ip, 0))
            sock.setblocking(False)
            try:
                await loop.sock_sendto(sock, data, (host, port))
                response, _ = await asyncio.wait_for(
                    loop.sock_recvfrom(sock, 65535),
                    timeout=self.timeout_seconds,
                )
                return response
            except Exception as exc:
                last_error = exc
            finally:
                sock.close()

        raise RuntimeError(f"all UDP DNS upstreams failed: {last_error}")


async def proxy_tcp_query(
    payload: bytes,
    source_ip: str,
    upstreams: list[tuple[str, int]],
    timeout_seconds: float,
) -> bytes:
    last_error: Exception | None = None

    for host, port in upstreams:
        reader = None
        writer = None
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port, local_addr=(source_ip, 0)),
                timeout=timeout_seconds,
            )
            writer.write(len(payload).to_bytes(2, "big") + payload)
            await asyncio.wait_for(writer.drain(), timeout=timeout_seconds)
            length_prefix = await asyncio.wait_for(reader.readexactly(2), timeout=timeout_seconds)
            response_length = int.from_bytes(length_prefix, "big")
            return await asyncio.wait_for(reader.readexactly(response_length), timeout=timeout_seconds)
        except Exception as exc:
            last_error = exc
        finally:
            if writer is not None:
                writer.close()
                with contextlib.suppress(Exception):
                    await writer.wait_closed()

    raise RuntimeError(f"all TCP DNS upstreams failed: {last_error}")


async def handle_tcp_client(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    source_ip: str,
    upstreams: list[tuple[str, int]],
    timeout_seconds: float,
) -> None:
    try:
        while True:
            length_prefix = await reader.readexactly(2)
            payload_length = int.from_bytes(length_prefix, "big")
            payload = await reader.readexactly(payload_length)
            response = await proxy_tcp_query(payload, source_ip, upstreams, timeout_seconds)
            writer.write(len(response).to_bytes(2, "big") + response)
            await writer.drain()
    except asyncio.IncompleteReadError:
        pass
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()


async def main() -> int:
    parser = argparse.ArgumentParser(description="Forward DNS queries using a bound source IPv4.")
    parser.add_argument("--listen-host", default="127.0.0.1")
    parser.add_argument("--listen-port", type=int, default=15353)
    parser.add_argument("--source-ip", required=True)
    parser.add_argument("--upstream", action="append", required=True, type=parse_upstream)
    parser.add_argument("--timeout-seconds", type=float, default=5.0)
    args = parser.parse_args()

    loop = asyncio.get_running_loop()
    udp_transport, _ = await loop.create_datagram_endpoint(
        lambda: UdpProxyProtocol(
            source_ip=args.source_ip,
            upstreams=args.upstream,
            timeout_seconds=args.timeout_seconds,
        ),
        local_addr=(args.listen_host, args.listen_port),
    )
    tcp_server = await asyncio.start_server(
        lambda r, w: handle_tcp_client(
            r,
            w,
            source_ip=args.source_ip,
            upstreams=list(args.upstream),
            timeout_seconds=args.timeout_seconds,
        ),
        host=args.listen_host,
        port=args.listen_port,
    )

    sockets = ", ".join(str(sock.getsockname()) for sock in tcp_server.sockets or [])
    print(
        f"dns proxy listening on udp/tcp {args.listen_host}:{args.listen_port} via {args.source_ip} -> {args.upstream}",
        file=sys.stderr,
    )
    if sockets:
        print(f"dns proxy tcp sockets: {sockets}", file=sys.stderr)

    stop_event = asyncio.Event()
    for signame in ("SIGINT", "SIGTERM"):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(getattr(signal, signame), stop_event.set)

    try:
        await stop_event.wait()
    finally:
        udp_transport.close()
        tcp_server.close()
        await tcp_server.wait_closed()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
