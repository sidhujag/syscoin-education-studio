"""One read-only MCP tool with an optional MCP Apps view. Run over stdio."""
from pathlib import Path
from typing import Annotated

from mcp import types
from mcp.server import MCPServer
from pydantic import BaseModel, Field


Side = Annotated[int, Field(strict=True, ge=1, le=200)]
Weight = Annotated[int, Field(strict=True, ge=1, le=100_000)]


class Rule(BaseModel):
    divisor: int
    billed_g: int
    trim_cm3: int | None


class Comparison(BaseModel):
    rules: list[Rule]


server = MCPServer("Parcel planner")
VIEW = "ui://parcel-planner/compare"


@server.resource(VIEW, title="Parcel planner", mime_type="text/html;profile=mcp-app")
def planner() -> str:
    return Path(__file__).with_name("view.html").read_bytes().decode("utf-8")


@server.tool(title="Compare parcel weights", meta={"ui": {"resourceUri": VIEW}},
             annotations=types.ToolAnnotations(read_only_hint=True, destructive_hint=False,
                                               idempotent_hint=True, open_world_hint=False))
def compare_parcels(
    length_cm: Annotated[Side, Field(title="Length (cm)")],
    width_cm: Annotated[Side, Field(title="Width (cm)")],
    height_cm: Annotated[Side, Field(title="Height (cm)")],
    weight_g: Annotated[Weight, Field(title="Packed weight (g)")],
) -> Annotated[types.CallToolResult, Comparison]:
    """Compare billable weights for three dimensional divisors. Use whole outer dimensions
    (1–200 cm each) and packed weight (1–100,000 g). Illustrative only. No carrier prices.
    """
    volume = length_cm * width_cm * height_cm
    rules = []
    lines = ["Billable weight by divisor (cm³/kg), rounded up in 0.5 kg steps. Illustrative only."]
    for divisor in (4000, 5000, 6000):
        # Each half-kilo step allows half a divisor of volume in cm³.
        step = divisor // 2
        billed = max((volume + step - 1) // step, (weight_g + 499) // 500) * 500
        trim = volume - (billed // 500 - 1) * step if weight_g <= billed - 500 else None
        rules.append(Rule(divisor=divisor, billed_g=billed, trim_cm3=trim))
        hint = (f"Trim {trim:,} cm³ to reach {(billed - 500) / 1000:g} kg."
                if trim else "Packed weight sets the floor.")
        lines.append(f"{divisor:,} → {billed / 1000:g} kg. {hint}")
    return types.CallToolResult(content=[types.TextContent(text="\n".join(lines))],
                                structured_content=Comparison(rules=rules).model_dump())


if __name__ == "__main__":
    server.run()
