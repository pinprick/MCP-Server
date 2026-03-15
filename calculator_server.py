from mcp.server.fastmcp import FastMCP
from datetime import datetime, timezone
import json
import math
import uvicorn
import argparse

mcp = FastMCP("calculator-server")


def log_tool(name: str, payload: dict) -> None:
    print(f"[tool] {name}: {json.dumps(payload, ensure_ascii=False)}")


def require_non_zero(value: float, field_name: str = "value") -> None:
    if value == 0:
        raise ValueError(f"{field_name} must not be 0")


@mcp.tool()
def add(a: float, b: float) -> dict:
    """Adds two numbers."""
    log_tool("add", {"a": a, "b": b})
    return {
        "operation": "add",
        "a": a,
        "b": b,
        "result": a + b,
    }


@mcp.tool()
def subtract(a: float, b: float) -> dict:
    """Subtracts b from a."""
    log_tool("subtract", {"a": a, "b": b})
    return {
        "operation": "subtract",
        "a": a,
        "b": b,
        "result": a - b,
    }


@mcp.tool()
def multiply(a: float, b: float) -> dict:
    """Multiplies two numbers."""
    log_tool("multiply", {"a": a, "b": b})
    return {
        "operation": "multiply",
        "a": a,
        "b": b,
        "result": a * b,
    }


@mcp.tool()
def divide(a: float, b: float) -> dict:
    """Divides a by b."""
    log_tool("divide", {"a": a, "b": b})
    require_non_zero(b, "b")
    return {
        "operation": "divide",
        "a": a,
        "b": b,
        "result": a / b,
    }


@mcp.tool()
def percent(value: float, percent_value: float) -> dict:
    """Returns X percent of a value."""
    log_tool("percent", {"value": value, "percent_value": percent_value})
    result = value * percent_value / 100.0
    return {
        "operation": "percent",
        "value": value,
        "percent": percent_value,
        "result": result,
    }


@mcp.tool()
def convert_temperature(value: float, from_unit: str, to_unit: str) -> dict:
    """
    Converts temperature between C, F, K.
    Supported units: C, F, K
    """
    log_tool("convert_temperature", {
        "value": value,
        "from_unit": from_unit,
        "to_unit": to_unit,
    })

    from_unit = from_unit.strip().upper()
    to_unit = to_unit.strip().upper()

    allowed = {"C", "F", "K"}
    if from_unit not in allowed:
        raise ValueError("from_unit must be one of: C, F, K")
    if to_unit not in allowed:
        raise ValueError("to_unit must be one of: C, F, K")

    if from_unit == to_unit:
        result = value
    else:
        # convert to Celsius first
        if from_unit == "C":
            celsius = value
        elif from_unit == "F":
            celsius = (value - 32.0) * 5.0 / 9.0
        else:  # K
            celsius = value - 273.15

        # then Celsius to target
        if to_unit == "C":
            result = celsius
        elif to_unit == "F":
            result = celsius * 9.0 / 5.0 + 32.0
        else:  # K
            result = celsius + 273.15

    return {
        "operation": "convert_temperature",
        "input": {
            "value": value,
            "unit": from_unit,
        },
        "output": {
            "value": result,
            "unit": to_unit,
        },
    }


@mcp.tool()
def round_number(value: float, digits: int = 2) -> dict:
    """Rounds a number to N digits."""
    log_tool("round_number", {"value": value, "digits": digits})
    if digits < 0:
        raise ValueError("digits must be >= 0")

    return {
        "operation": "round_number",
        "input": value,
        "digits": digits,
        "result": round(value, digits),
    }


@mcp.tool()
def format_currency(value: float, currency: str = "USD", decimals: int = 2) -> dict:
    """
    Formats a number as currency text.
    This is formatting only, not live FX conversion.
    """
    log_tool("format_currency", {
        "value": value,
        "currency": currency,
        "decimals": decimals,
    })

    if decimals < 0:
        raise ValueError("decimals must be >= 0")

    currency = currency.strip().upper()
    formatted = f"{value:,.{decimals}f} {currency}"

    return {
        "operation": "format_currency",
        "value": value,
        "currency": currency,
        "decimals": decimals,
        "formatted": formatted,
    }


@mcp.tool()
def days_between(from_iso: str, to_iso: str) -> dict:
    """
    Returns absolute difference in days between two ISO datetimes.
    """
    log_tool("days_between", {"from_iso": from_iso, "to_iso": to_iso})
    from_dt = datetime.fromisoformat(from_iso.replace("Z", "+00:00"))
    to_dt = datetime.fromisoformat(to_iso.replace("Z", "+00:00"))
    delta = to_dt - from_dt

    return {
        "operation": "days_between",
        "from": from_dt.isoformat(),
        "to": to_dt.isoformat(),
        "days": abs(delta.total_seconds()) / 86400.0,
        "seconds": abs(delta.total_seconds()),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run MCP server")
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Host to bind the server to"
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Port to bind the server to"
    )
    
    parser.add_argument(
        "--name",
        default="mcp-server",
    )

    args = parser.parse_args()

    print(f"[{args.name}] starting on {args.host}:{args.port}")

    uvicorn.run(
        mcp.streamable_http_app(),
        host=args.host,
        port=args.port,
    )
