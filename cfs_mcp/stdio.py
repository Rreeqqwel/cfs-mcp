"""Limit lines before SDK parsing. STDIO is for a trusted local client."""

import logging
import sys

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.server.stdio import stdio_server

MAX_MESSAGE = 8 * 1024**2


class Lines:
    def __init__(self, stream):
        self.stream = stream

    def __aiter__(self):
        return self

    async def __anext__(self):
        data = await anyio.to_thread.run_sync(self.stream.readline, MAX_MESSAGE + 1)
        if len(data) > MAX_MESSAGE:
            print(
                "CFS request exceeds 8 MiB. Reduce the plan or split the source.",
                file=sys.stderr,
            )
            raise StopAsyncIteration
        if not data:
            raise StopAsyncIteration
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            print("CFS expects UTF-8 JSON-RPC.", file=sys.stderr)
            raise StopAsyncIteration from None


class LocalMCP(FastMCP):
    async def run_stdio_async(self):
        # SDK validation logs can contain excerpts of rejected RPC payloads.
        # Keep tool errors on the requesting channel only.
        logging.getLogger("mcp").setLevel(logging.CRITICAL)
        async with stdio_server(stdin=Lines(sys.stdin.buffer)) as streams:
            server = self._mcp_server
            await server.run(*streams, server.create_initialization_options())
