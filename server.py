from mcp.server.fastmcp import FastMCP
import requests

mcp = FastMCP("demo-server")

@mcp.tool()
def echo(text: str) -> str:
    """Returns the same text back."""
    return text

@mcp.tool()
def add(a: int, b: int) -> int:
    """Adds two numbers."""
    return a + b
    
@mcp.tool()
def get_weather(latitude: float, longitude: float) -> dict:
    """
    Returns current weather for given coordinates.
    """
    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude": latitude,
        "longitude": longitude,
        "current_weather": "true"
    }

    response = requests.get(url, params=params, timeout=10)
    response.raise_for_status()
    data = response.json()

    current = data.get("current_weather", {})
    return {
        "latitude": latitude,
        "longitude": longitude,
        "temperature": current.get("temperature"),
        "windspeed": current.get("windspeed"),
        "winddirection": current.get("winddirection"),
        "weathercode": current.get("weathercode"),
        "time": current.get("time")
    }

if __name__ == "__main__":
    mcp.run(transport="streamable-http")
