
from mcp.server.fastmcp import FastMCP
import requests
import json
import uvicorn
import argparse


mcp = FastMCP("geocoding-server")


HOST = "127.0.0.1"
PORT = 8001


GEOCODING_BASE_URL = "https://geocoding-api.open-meteo.com/v1/search"
REVERSE_GEOCODING_BASE_URL = "https://geocoding-api.open-meteo.com/v1/reverse"


def log_tool(name: str, payload: dict) -> None:
    print(f"[tool] {name}: {json.dumps(payload, ensure_ascii=False)}")


def normalize_whitespace(text: str) -> str:
    return " ".join(text.split()).strip()


def fetch_geocode(name: str, count: int = 5, language: str = "en", country_code: str | None = None) -> dict:
    params = {
        "name": name,
        "count": count,
        "language": language,
        "format": "json",
    }
    if country_code:
        params["countryCode"] = country_code

    response = requests.get(GEOCODING_BASE_URL, params=params, timeout=15)
    response.raise_for_status()
    return response.json()


def fetch_reverse_geocode(latitude: float, longitude: float, language: str = "en") -> dict:
    params = {
        "latitude": latitude,
        "longitude": longitude,
        "language": language,
        "format": "json",
    }
    response = requests.get(REVERSE_GEOCODING_BASE_URL, params=params, timeout=15)
    response.raise_for_status()
    return response.json()


@mcp.tool()
def geocode_city(city: str, country_code: str = "", limit: int = 5, language: str = "en") -> dict:
    """
    Resolves a city name into coordinates and place metadata.
    country_code is optional, e.g. JP, DE, US.
    """
    log_tool("geocode_city", {
        "city": city,
        "country_code": country_code,
        "limit": limit,
        "language": language,
    })

    city = normalize_whitespace(city)
    if not city:
        raise ValueError("city must not be empty")
    if limit <= 0:
        raise ValueError("limit must be > 0")

    data = fetch_geocode(
        name=city,
        count=limit,
        language=language,
        country_code=country_code.strip().upper() or None,
    )

    results = data.get("results", []) or []
    items = []

    for item in results:
        items.append({
            "name": item.get("name"),
            "country": item.get("country"),
            "countryCode": item.get("country_code"),
            "admin1": item.get("admin1"),
            "admin2": item.get("admin2"),
            "admin3": item.get("admin3"),
            "admin4": item.get("admin4"),
            "latitude": item.get("latitude"),
            "longitude": item.get("longitude"),
            "timezone": item.get("timezone"),
            "population": item.get("population"),
        })

    return {
        "query": city,
        "count": len(items),
        "items": items,
    }


@mcp.tool()
def geocode_best_match(city: str, country_code: str = "", language: str = "en") -> dict:
    """
    Returns the single best geocoding match for downstream tool chaining.
    """
    log_tool("geocode_best_match", {
        "city": city,
        "country_code": country_code,
        "language": language,
    })

    result = geocode_city(city=city, country_code=country_code, limit=1, language=language)
    items = result["items"]

    if not items:
        return {
            "query": city,
            "found": False,
            "item": None,
        }

    return {
        "query": city,
        "found": True,
        "item": items[0],
    }


@mcp.tool()
def reverse_geocode(latitude: float, longitude: float, language: str = "en") -> dict:
    """
    Resolves coordinates into a place name.
    """
    log_tool("reverse_geocode", {
        "latitude": latitude,
        "longitude": longitude,
        "language": language,
    })

    data = fetch_reverse_geocode(latitude=latitude, longitude=longitude, language=language)
    results = data.get("results", []) or []

    items = []
    for item in results:
        items.append({
            "name": item.get("name"),
            "country": item.get("country"),
            "countryCode": item.get("country_code"),
            "admin1": item.get("admin1"),
            "admin2": item.get("admin2"),
            "latitude": item.get("latitude"),
            "longitude": item.get("longitude"),
            "timezone": item.get("timezone"),
        })

    return {
        "count": len(items),
        "items": items,
    }


@mcp.tool()
def get_timezone_for_location(latitude: float, longitude: float, language: str = "en") -> dict:
    """
    Returns timezone information for coordinates.
    """
    log_tool("get_timezone_for_location", {
        "latitude": latitude,
        "longitude": longitude,
        "language": language,
    })

    data = fetch_reverse_geocode(latitude=latitude, longitude=longitude, language=language)
    results = data.get("results", []) or []

    if not results:
        return {
            "found": False,
            "timezone": None,
            "location": None,
        }

    item = results[0]
    return {
        "found": True,
        "timezone": item.get("timezone"),
        "location": {
            "name": item.get("name"),
            "country": item.get("country"),
            "countryCode": item.get("country_code"),
            "latitude": item.get("latitude"),
            "longitude": item.get("longitude"),
        },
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
