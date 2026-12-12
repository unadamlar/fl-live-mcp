"""Use the same stdio MCP interface as an agent, including validation and locking."""

import asyncio
import base64
import json
import os
import sys
from pathlib import Path

from fastmcp import Client
from fastmcp.client.transports import StdioTransport


def write_playlist_png(block, path):
    if block.type != "image" or block.mime_type != "image/png":
        raise RuntimeError("FL did not return a Playlist PNG")
    data = base64.b64decode(block.data, validate=True)
    with path.open("xb") as output:
        output.write(data)


async def main():
    transport = StdioTransport(
        command=str(Path(__file__).resolve().with_name("run")),
        args=[],
        env=dict(os.environ),
    )
    async with Client(transport) as c:
        if len(sys.argv) == 1 or sys.argv[1] == "list":
            for tool in await c.list_tools():
                print(tool.name, "—", tool.description)
            return
        if sys.argv[1] == "playlist-view" and len(sys.argv) == 3:
            result = await c.call_tool("fl_playlist_view", {})
            (block,) = result.content
            await asyncio.to_thread(write_playlist_png, block, Path(sys.argv[2]))
            print(sys.argv[2])
            return
        if sys.argv[1] == "schema":
            print(
                json.dumps(
                    next(
                        t.input_schema
                        for t in await c.list_tools()
                        if t.name == sys.argv[2]
                    ),
                    indent=2,
                )
            )
            return
        if len(sys.argv[1:]) % 2:
            raise SystemExit(
                "Supply pairs of TOOL and JSON arguments, or use list or schema TOOL"
            )
        for name, args in zip(sys.argv[1::2], sys.argv[2::2]):
            result = await c.call_tool(name, json.loads(args), raise_on_error=False)
            print(
                json.dumps(result.structured_content, ensure_ascii=False, indent=2)
                if result.structured_content is not None
                else " ".join(
                    x.text
                    if x.type == "text"
                    else "Playlist image. Use client.py playlist-view OUTPUT.png to keep it."
                    for x in result.content
                )
            )
            if result.is_error:
                raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
