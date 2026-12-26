import sys
import logging
import time

from monitor import (
    create_embed,
    send_discord,
    edit_discord,
    valid_webhook
)


# ============================================================
# CONFIGURATION
# ============================================================

SERVICE_NAME = "Xbox Network [TESZT]"

STATUS_URL = (
    "https://support.xbox.com/xbox-live-status"
)

DISCORD_USERNAME = "Service Status Monitor TEST"

TIMEOUT = 15


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

logger = logging.getLogger("XboxAlertTest")


# ============================================================
# TEST
# ============================================================

def main():

    logger.info("=" * 50)
    logger.info("Xbox isolated alert test started")
    logger.info("=" * 50)

    # --------------------------------------------------------
    # VALIDATE WEBHOOK
    # --------------------------------------------------------

    if not valid_webhook():

        logger.error(
            "DISCORD_WEBHOOK_URL is missing or invalid"
        )

        sys.exit(1)

    # --------------------------------------------------------
    # SIMULATED OUTAGE
    # --------------------------------------------------------

    logger.info(
        "Creating simulated Xbox outage alert"
    )

    outage_embed = create_embed(
        SERVICE_NAME,
        STATUS_URL,
        "outage",
        (
            "[TESZT] Szimulált Xbox Network-leállás. "
            "Ez nem valódi szolgáltatási probléma."
        )
    )

    message_id = send_discord(
        outage_embed,
        DISCORD_USERNAME,
        TIMEOUT
    )

    if not message_id:

        logger.error(
            "Failed to send simulated outage alert"
        )

        sys.exit(1)

    logger.info(
        "Outage alert sent successfully"
    )

    logger.info(
        "Discord message ID: %s",
        message_id
    )

    # --------------------------------------------------------
    # WAIT BEFORE RECOVERY
    # --------------------------------------------------------

    time.sleep(3)

    # --------------------------------------------------------
    # SIMULATED RECOVERY
    # --------------------------------------------------------

    logger.info(
        "Creating simulated Xbox recovery"
    )

    recovery_embed = create_embed(
        SERVICE_NAME,
        STATUS_URL,
        "operational",
        (
            "[TESZT] Szimulált helyreállás. "
            "Az Xbox Network tényleges állapota "
            "nem változott meg."
        )
    )

    success = edit_discord(
        message_id,
        recovery_embed,
        TIMEOUT
    )

    if not success:

        logger.error(
            "Failed to edit Discord recovery message"
        )

        sys.exit(1)

    logger.info(
        "Recovery message updated successfully"
    )

    logger.info("=" * 50)
    logger.info("Xbox isolated alert test completed")
    logger.info("=" * 50)


if __name__ == "__main__":
    main()
