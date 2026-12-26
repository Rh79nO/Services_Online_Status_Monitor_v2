import re
import sys
import json
import logging
import requests

from bs4 import BeautifulSoup
from datetime import datetime, timezone


# ============================================================
# CONFIGURATION
# ============================================================

URL = "https://support.xbox.com/xbox-live-status"

TIMEOUT = 20

KEYWORDS = [
    "account",
    "profile",
    "multiplayer",
    "friends",
    "social",
    "outage",
    "operational",
    "limited",
    "status",
    "service"
]


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

logger = logging.getLogger("XboxDiagnostic")


# ============================================================
# HTTP REQUEST
# ============================================================

def fetch_page():

    try:

        response = requests.get(
            URL,
            timeout=TIMEOUT,
            headers={
                "User-Agent": "ServiceStatusMonitor-Diagnostic/1.0",
                "Accept": "text/html"
            }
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

        response.raise_for_status()

        return response.text

    except requests.RequestException as error:

        logger.error(
            "HTTP request failed: %s",
            error
        )

        return None


# ============================================================
# HTML TEXT ANALYSIS
# ============================================================

def analyze_text(html):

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
        "Extracted visible text length: %s",
        len(text)
    )

    logger.info(
        "========================================"
    )

    logger.info(
        "RELEVANT TEXT FRAGMENTS"
    )

    logger.info(
        "========================================"
    )

    matches = 0

    for keyword in KEYWORDS:

        pattern = re.compile(
            rf".{{0,100}}\b{re.escape(keyword)}\b.{{0,100}}",
            re.IGNORECASE
        )

        fragments = pattern.findall(text)

        if fragments:

            logger.info(
                "Keyword: %s | matches: %s",
                keyword,
                len(fragments)
            )

            for fragment in fragments[:5]:

                logger.info(
                    "  %s",
                    fragment
                )

                matches += 1

    if matches == 0:

        logger.warning(
            "No relevant status text found"
        )

    return soup


# ============================================================
# EMBEDDED JSON ANALYSIS
# ============================================================

def analyze_embedded_json(html):

    soup = BeautifulSoup(
        html,
        "html.parser"
    )

    scripts = soup.find_all("script")

    logger.info(
        "========================================"
    )

    logger.info(
        "SCRIPT ELEMENTS"
    )

    logger.info(
        "========================================"
    )

    logger.info(
        "Script count: %s",
        len(scripts)
    )

    for index, script in enumerate(scripts):

        script_type = script.get(
            "type",
            ""
        )

        script_id = script.get(
            "id",
            ""
        )

        content = script.string

        if not content:
            continue

        content = content.strip()

        if (
            script_type == "application/json"
            or script_id == "__NEXT_DATA__"
        ):

            logger.info(
                "Potential JSON script #%s | id=%s | length=%s",
                index,
                script_id,
                len(content)
            )

            try:

                data = json.loads(content)

                if isinstance(data, dict):

                    logger.info(
                        "JSON root keys: %s",
                        list(data.keys())[:20]
                    )

            except json.JSONDecodeError:

                logger.warning(
                    "Script #%s is not valid JSON",
                    index
                )


# ============================================================
# MAIN
# ============================================================

def main():

    logger.info(
        "========================================"
    )

    logger.info(
        "Xbox HTML diagnostic started"
    )

    logger.info(
        "Timestamp: %s",
        datetime.now(
            timezone.utc
        ).isoformat()
    )

    logger.info(
        "========================================"
    )

    html = fetch_page()

    if html is None:
        sys.exit(1)

    # --------------------------------------------------------
    # PRINT HTML SOURCE
    # --------------------------------------------------------

    logger.info(
        "========================================"
    )

    logger.info(
        "HTML SOURCE"
    )

    logger.info(
        "========================================"
    )

    logger.info("%s", html[:10000])

    logger.info(
        "========================================"
    )

    # --------------------------------------------------------
    # ANALYZE HTML
    # --------------------------------------------------------

    analyze_text(html)

    analyze_embedded_json(html)

    # --------------------------------------------------------
    # JAVASCRIPT SOURCE ANALYSIS
    # --------------------------------------------------------

    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")

    logger.info("========================================")
    logger.info("JAVASCRIPT SOURCES")
    logger.info("========================================")

    scripts = soup.find_all("script", src=True)

    if not scripts:
        logger.warning("No external JavaScript files found")

    for script in scripts:
        logger.info(
            "Script URL: %s",
            script.get("src")
        )

    logger.info("========================================")

    logger.info(
        "========================================"
    )

    logger.info(
        "Xbox HTML diagnostic finished"
    )

    logger.info(
        "========================================"
    )

if __name__ == "__main__":
    main()
