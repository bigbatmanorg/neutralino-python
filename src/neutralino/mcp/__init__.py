"""``neutralino mcp``: a local STDIO MCP server for coding agents (spec 09, F08).

The tools (``_service``) are plain Python over the SDK's own operations: the
knowledge index, the generation planner, design transactions, discovery and
the owned job manager. ``server`` adapts them to the official MCP SDK, which
is the optional extra ``neutralino-python[mcp]`` and imported only there.
"""
