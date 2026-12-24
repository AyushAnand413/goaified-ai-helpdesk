from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from app.contracts import LeaveSnapshot
from app.database import connect


class LeaveServer(FastMCP):
    async def call_tool(self, name, arguments):
        # FastMCP versions may silently discard extra fields on empty schemas.
        if arguments:
            raise ToolError("No arguments accepted")
        return await super().call_tool(name, arguments)


server = LeaveServer("Leave", log_level="ERROR")


@server.tool()
def get_my_leave() -> LeaveSnapshot:
    """Read the current demo user's leave totals."""
    try:
        with connect("leave") as conn:
            (row,) = conn.execute(
                "SELECT granted, used, remaining, updated_at, monthly_usage FROM hr.my_leave"
            ).fetchall()
        return LeaveSnapshot(
            granted=row[0],
            used=row[1],
            remaining=row[2],
            updated_at=row[3],
            monthly_usage=row[4],
        )
    except Exception:
        raise ToolError("Leave unavailable") from None


if __name__ == "__main__":
    server.run(transport="stdio")
