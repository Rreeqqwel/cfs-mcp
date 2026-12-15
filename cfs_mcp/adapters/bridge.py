"""One local MCP stdio request, no credentials forwarded."""

import asyncio
import json
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def run():
    args = ["-I", "-m", "cfs_mcp.vfs", sys.argv[1]]
    if sys.argv[2] != "D":
        args.append("--retain")
    async with (
        stdio_client(
            StdioServerParameters(
                command=sys.executable,
                args=args,
            )
        ) as (r, w),
        ClientSession(r, w) as c,
    ):
        await c.initialize()
        data = sys.stdin.buffer.read(1024**2 + 1)
        if len(data) > 1024**2:
            raise ValueError("Bridge input exceeds 1 MiB")
        result = await c.call_tool("cfs_view", json.loads(data))
        print(result.content[0].text)


if __name__ == "__main__":
    asyncio.run(run())
