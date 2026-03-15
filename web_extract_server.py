from mcp.server.fastmcp import FastMCP
import requests
import json
import re
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse
import uvicorn
import argparse

mcp = FastMCP("web-extract-server")


DEFAULT_HEADERS = {
    "User-Agent": "MCPWebExtract/1.0 (+https://example.com)",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}


def log_tool(name: str, payload: dict) -> None:
    print(f"[tool] {name}: {json.dumps(payload, ensure_ascii=False)}")


def normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def split_sentences(text: str) -> list[str]:
    text = normalize_whitespace(text)
    if not text:
        return []
    parts = re.split(r"(?<=[.!?])\s+", text)
    return [p.strip() for p in parts if p.strip()]


def fetch_html(url: str, timeout_seconds: int = 15) -> dict:
    response = requests.get(url, headers=DEFAULT_HEADERS, timeout=timeout_seconds)
    response.raise_for_status()

    content_type = response.headers.get("Content-Type", "")
    return {
        "url": response.url,
        "statusCode": response.status_code,
        "contentType": content_type,
        "html": response.text,
    }


def html_to_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")

    for tag in soup(["script", "style", "noscript", "svg", "img"]):
        tag.decompose()

    text = soup.get_text(separator=" ")
    return normalize_whitespace(text)


def extract_title_from_html(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.string if soup.title and soup.title.string else ""
    return normalize_whitespace(title)


def extract_meta_description_from_html(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    tag = soup.find("meta", attrs={"name": "description"})
    if tag and tag.get("content"):
        return normalize_whitespace(tag["content"])

    # fallback for og:description
    og = soup.find("meta", attrs={"property": "og:description"})
    if og and og.get("content"):
        return normalize_whitespace(og["content"])

    return ""


def extract_links_from_html(base_url: str, html: str, limit: int = 20) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    seen = set()
    items = []

    for tag in soup.find_all("a", href=True):
        href = tag.get("href", "").strip()
        text = normalize_whitespace(tag.get_text(" ", strip=True))
        if not href:
            continue

        absolute = urljoin(base_url, href)
        if absolute in seen:
            continue
        seen.add(absolute)

        items.append({
            "text": text,
            "url": absolute,
        })

        if len(items) >= limit:
            break

    return items


@mcp.tool()
def fetch_url(url: str, timeout_seconds: int = 15) -> dict:
    """
    Downloads a web page and returns raw HTML plus response metadata.
    """
    log_tool("fetch_url", {"url": url, "timeout_seconds": timeout_seconds})

    if not url.strip():
        raise ValueError("url must not be empty")
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be > 0")

    return fetch_html(url=url, timeout_seconds=timeout_seconds)


@mcp.tool()
def extract_title(url: str) -> dict:
    """
    Fetches a page and extracts the HTML title.
    """
    log_tool("extract_title", {"url": url})

    fetched = fetch_html(url)
    title = extract_title_from_html(fetched["html"])

    return {
        "url": fetched["url"],
        "title": title,
    }


@mcp.tool()
def extract_meta_description(url: str) -> dict:
    """
    Fetches a page and extracts meta description.
    """
    log_tool("extract_meta_description", {"url": url})

    fetched = fetch_html(url)
    description = extract_meta_description_from_html(fetched["html"])

    return {
        "url": fetched["url"],
        "description": description,
    }


@mcp.tool()
def extract_text(url: str, max_characters: int = 5000) -> dict:
    """
    Fetches a page and extracts visible plain text.
    """
    log_tool("extract_text", {"url": url, "max_characters": max_characters})

    if max_characters <= 0:
        raise ValueError("max_characters must be > 0")

    fetched = fetch_html(url)
    text = html_to_text(fetched["html"])
    shortened = text[:max_characters]

    return {
        "url": fetched["url"],
        "text": shortened,
        "originalLength": len(text),
        "returnedLength": len(shortened),
    }


@mcp.tool()
def extract_links(url: str, limit: int = 20) -> dict:
    """
    Fetches a page and extracts links.
    """
    log_tool("extract_links", {"url": url, "limit": limit})

    if limit <= 0:
        raise ValueError("limit must be > 0")

    fetched = fetch_html(url)
    links = extract_links_from_html(base_url=fetched["url"], html=fetched["html"], limit=limit)

    return {
        "url": fetched["url"],
        "count": len(links),
        "items": links,
    }


@mcp.tool()
def summarize_web_page(url: str, max_sentences: int = 3, max_characters: int = 8000) -> dict:
    """
    Fetches a page, extracts text, and returns a simple first-sentences summary.
    """
    log_tool("summarize_web_page", {
        "url": url,
        "max_sentences": max_sentences,
        "max_characters": max_characters,
    })

    if max_sentences <= 0:
        raise ValueError("max_sentences must be > 0")
    if max_characters <= 0:
        raise ValueError("max_characters must be > 0")

    fetched = fetch_html(url)
    title = extract_title_from_html(fetched["html"])
    description = extract_meta_description_from_html(fetched["html"])
    text = html_to_text(fetched["html"])[:max_characters]

    sentences = split_sentences(text)
    summary = " ".join(sentences[:max_sentences]).strip()
    if not summary:
        summary = description or text[:300]

    return {
        "url": fetched["url"],
        "title": title,
        "metaDescription": description,
        "summary": summary,
        "textLength": len(text),
        "usedSentences": min(len(sentences), max_sentences),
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
