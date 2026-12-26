import json
import logging
import requests


ENDPOINTS = {
    "Xbox Service Status V5":
        "https://xnotify.xboxlive.com/servicestatusv5",

    "Xbox Service Status V6":
        "https://xnotify.xboxlive.com/servicestatusv6"
}

TIMEOUT = 15

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

logger = logging.getLogger("XboxAPITest")


def test_endpoint(name, url):

    logger.info("=" * 50)
    logger.info("Testing: %s", name)
    logger.info("URL: %s", url)

    try:

        response = requests.get(
            url,
            timeout=TIMEOUT,
            headers={
                "Accept": "application/json",
                "User-Agent": "ServiceStatusMonitor/1.0"
            }
        )

        logger.info(
            "HTTP status: %s",
            response.status_code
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

        if response.status_code != 200:

            logger.warning(
                "Endpoint returned HTTP %s",
                response.status_code
            )

            return

        try:

            data = response.json()

        except ValueError:

            logger.warning(
                "Response is not valid JSON"
            )

            logger.info(
                "Response preview: %s",
                response.text[:500]
            )

            return

        logger.info(
            "JSON root type: %s",
            type(data).__name__
        )

        if isinstance(data, dict):

            logger.info(
                "JSON root keys: %s",
                list(data.keys())
            )

        logger.info(
            "JSON preview:\n%s",
            json.dumps(
                data,
                indent=2,
                ensure_ascii=False
            )[:5000]
        )

    except requests.RequestException as error:

        logger.error(
            "Request failed: %s",
            error
        )


def main():

    logger.info("Xbox API diagnostic started")

    for name, url in ENDPOINTS.items():

        test_endpoint(name, url)

    logger.info("Xbox API diagnostic finished")


if __name__ == "__main__":
    main()
