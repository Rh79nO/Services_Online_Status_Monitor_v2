import sys
import json
import re
import logging
import requests

from bs4 import BeautifulSoup
from datetime import datetime, timezone
from urllib.parse import urljoin


# ============================================================
# CONFIGURATION
# ============================================================

URL = "https://steamstat.us/"

TIMEOUT = 20

MAX_RESPONSE_SIZE = 2_000_000

MAX_TEXT_PREVIEW = 300

MAX_MATCHES_PER_KEYWORD = 5

MAX_SCRIPT_RESULTS = 30

KEYWORDS = [
    "Steam Services",
    "Steam Community",
    "Connection Managers",
    "Steam Store",
    "Steam Web API",
    "Friends",
    "Community",
    "cms",
    "Normal",
    "Offline",
    "Online",
    "Degraded",
    "Down"
]


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

logger = logging.getLogger("SteamHTMLDiagnostic")


# ============================================================
# HTTP REQUEST
# ============================================================

def fetch_page():

    logger.info("=" * 60)
    logger.info("HTTP REQUEST")
    logger.info("=" * 60)

    try:

        response = requests.get(
            URL,
            timeout=TIMEOUT,
            headers={
                "User-Agent": "ServiceStatusMonitor-Diagnostic/1.0",
                "Accept": "text/html"
            },
            allow_redirects=True
        )

        logger.info(
            "HTTP status: %s",
            response.status_code
        )

        logger.info(
            "Final URL: %s",
            response.url
        )

        logger.info(
            "Content-Type: %s",
            response.headers.get(
                "Content-Type",
                "unknown"
            )
        )

        logger.info(
            "Response size: %s bytes",
            len(response.content)
        )

        logger.info(
            "Redirect count: %s",
            len(response.history)
        )

        if response.status_code in (401, 403):

            logger.warning(
                "Access denied by SteamStat.us"
            )

            return None

        response.raise_for_status()

        if len(response.content) > MAX_RESPONSE_SIZE:

            logger.error(
                "HTML response exceeds maximum size"
            )

            return None

        content_type = response.headers.get(
            "Content-Type",
            ""
        ).lower()

        if "text/html" not in content_type:

            logger.warning(
                "Response is not HTML"
            )

            return None

        return response.text

    except requests.RequestException as error:

        logger.error(
            "HTTP request failed: %s",
            error
        )

        return None


# ============================================================
# HTML STRUCTURE
# ============================================================

def analyze_structure(soup):

    logger.info("=" * 60)
    logger.info("HTML STRUCTURE")
    logger.info("=" * 60)

    logger.info(
        "Page title: %s",
        soup.title.get_text(strip=True)
        if soup.title else "Not found"
    )

    logger.info(
        "Tables: %s",
        len(soup.find_all("table"))
    )

    logger.info(
        "Table rows: %s",
        len(soup.find_all("tr"))
    )

    logger.info(
        "Script elements: %s",
        len(soup.find_all("script"))
    )

    logger.info(
        "Elements with ID: %s",
        len(soup.find_all(id=True))
    )

    logger.info(
        "Elements with class: %s",
        len(soup.find_all(class_=True))
    )


# ============================================================
# VISIBLE TEXT ANALYSIS
# ============================================================

def analyze_text(html):

    logger.info("=" * 60)
    logger.info("VISIBLE TEXT ANALYSIS")
    logger.info("=" * 60)

    soup = BeautifulSoup(
        html,
        "html.parser"
    )

    for element in soup(
        ["script", "style", "noscript"]
    ):
        element.decompose()

    text = soup.get_text(
        separator=" ",
        strip=True
    )

    logger.info(
        "Visible text length: %s",
        len(text)
    )

    logger.info(
        "Text preview: %s",
        text[:MAX_TEXT_PREVIEW]
    )

    total_matches = 0

    for keyword in KEYWORDS:

        pattern = re.compile(
            rf".{{0,100}}{re.escape(keyword)}.{{0,100}}",
            re.IGNORECASE
        )

        matches = pattern.findall(text)

        if not matches:
            continue

        logger.info(
            "Keyword: %s | matches: %s",
            keyword,
            len(matches)
        )

        for match in matches[:MAX_MATCHES_PER_KEYWORD]:

            logger.info(
                "  %s",
                match.strip()
            )

            total_matches += 1

    if total_matches == 0:

        logger.warning(
            "No relevant Steam status text found"
        )

    return text


# ============================================================
# HTML TABLE ANALYSIS
# ============================================================

def analyze_tables(soup):

    logger.info("=" * 60)
    logger.info("HTML TABLE ANALYSIS")
    logger.info("=" * 60)

    tables = soup.find_all("table")

    if not tables:

        logger.warning(
            "No HTML tables found"
        )

        return

    for table_index, table in enumerate(tables[:10]):

        logger.info(
            "Table #%s",
            table_index + 1
        )

        rows = table.find_all("tr")

        for row in rows[:20]:

            cells = row.find_all(
                ["th", "td"]
            )

            values = [
                cell.get_text(
                    separator=" ",
                    strip=True
                )
                for cell in cells
            ]

            if values:

                logger.info(
                    "  %s",
                    " | ".join(values)[:300]
                )


# ============================================================
# STATUS ELEMENT ANALYSIS
# ============================================================

def analyze_status_elements(soup):

    logger.info("=" * 60)
    logger.info("POTENTIAL STATUS ELEMENTS")
    logger.info("=" * 60)

    patterns = [
        "community",
        "connection",
        "status",
        "service",
        "offline",
        "degraded",
        "normal"
    ]

    found = 0

    for element in soup.find_all(True):

        element_id = element.get(
            "id",
            ""
        )

        element_classes = " ".join(
            element.get("class", [])
        )

        attributes = (
            str(element_id)
            + " "
            + str(element_classes)
        ).lower()

        if not any(
            pattern in attributes
            for pattern in patterns
        ):
            continue

        text = element.get_text(
            separator=" ",
            strip=True
        )

        if not text:
            continue

        logger.info(
            "Element: %s | id=%s | class=%s | text=%s",
            element.name,
            element_id,
            element_classes[:100],
            text[:200]
        )

        found += 1

        if found >= 30:
            break

    if found == 0:

        logger.warning(
            "No potential status elements found"
        )


# ============================================================
# JAVASCRIPT SOURCES
# ============================================================

def analyze_scripts(soup):

    logger.info("=" * 60)
    logger.info("JAVASCRIPT SOURCES")
    logger.info("=" * 60)

    scripts = soup.find_all(
        "script",
        src=True
    )

    logger.info(
        "External JavaScript files: %s",
        len(scripts)
    )

    for script in scripts[:MAX_SCRIPT_RESULTS]:

        source = script.get("src")

        if not source:
            continue

        full_url = urljoin(
            URL,
            source
        )

        logger.info(
            "Script URL: %s",
            full_url
        )


# ============================================================
# EMBEDDED JSON
# ============================================================

def analyze_embedded_json(soup):

    logger.info("=" * 60)
    logger.info("EMBEDDED JSON ANALYSIS")
    logger.info("=" * 60)

    scripts = soup.find_all("script")

    found = 0

    for index, script in enumerate(scripts):

        script_type = script.get(
            "type",
            ""
        ).lower()

        script_id = script.get(
            "id",
            ""
        )

        content = script.string

        if not content:
            continue

        content = content.strip()

        if not (
            script_type == "application/json"
            or script_id == "__NEXT_DATA__"
        ):
            continue

        logger.info(
            "Potential JSON script #%s",
            index
        )

        logger.info(
            "Script ID: %s",
            script_id
        )

        logger.info(
            "Content length: %s",
            len(content)
        )

        try:

            data = json.loads(content)

            logger.info(
                "JSON root type: %s",
                type(data).__name__
            )

            if isinstance(data, dict):

                logger.info(
                    "JSON root keys: %s",
                    list(data.keys())[:30]
                )

            found += 1

        except json.JSONDecodeError:

            logger.warning(
                "Script is not valid JSON"
            )

    if found == 0:

        logger.warning(
            "No embedded JSON objects found"
        )


# ============================================================
# MAIN
# ============================================================

def main():

    logger.info("=" * 60)
    logger.info("Steam HTML diagnostic started")

    logger.info(
        "Timestamp: %s",
        datetime.now(
            timezone.utc
        ).isoformat()
    )

    logger.info("=" * 60)

    html = fetch_page()

    if html is None:

        logger.error(
            "Steam HTML diagnostic could not continue"
        )

        sys.exit(1)

    soup = BeautifulSoup(
        html,
        "html.parser"
    )

    analyze_structure(soup)

    analyze_text(html)

    analyze_tables(soup)

    analyze_status_elements(soup)

    analyze_scripts(soup)

    analyze_embedded_json(soup)

    logger.info("=" * 60)
    logger.info("Steam HTML diagnostic finished")
    logger.info("=" * 60)


if __name__ == "__main__":
    main()
