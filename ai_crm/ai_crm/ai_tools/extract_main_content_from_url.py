# Auto-generated LangChain tool for: extract_main_content_from_url
# Module: Ai CRM

from typing import Any
from langchain.tools import tool
import requests
from bs4 import BeautifulSoup

@tool("extract_main_content_from_url", return_direct=False)
def extract_main_content_from_url_tool(url: str) -> str:
    """
    Extracts all text inside the <main> tag from the given website URL.

    Args:
        url (str): The URL of the website.

    Returns:
        str: Text content inside the <main> tag, or an error message if not found.
    """
    try:
        response = requests.get(url, timeout=10)
        response.raise_for_status()
    except requests.RequestException as e:
        return f"Error fetching URL: {e}"

    soup = BeautifulSoup(response.text, "html.parser")
    # <main> first, then <body>; pages with neither (plain text, JSON, fragments) use the whole document
    root = soup.find("main") or soup.find("body") or soup
    text = root.get_text(separator="\n", strip=True)
    return text or "No readable text found at this URL."
