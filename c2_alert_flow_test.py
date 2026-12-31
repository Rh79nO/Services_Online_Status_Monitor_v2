import sys
import json
import time
import logging
import tempfile

from pathlib import Path
from unittest.mock import patch

import monitor


# ============================================================
# CONFIGURATION
# ============================================================

SERVICE_ID = "c2_test_service"

SERVICE_CONFIG = {
    "enabled": True,
    "name": "Service Status Monitor [C2 TESZT]",
    "source": "component_status",
    "url": "https://example.invalid/status",
    "status_url": "https://example.invalid/"
}

SETTINGS = {
    "confirmation_checks": 2,
    "recovery_checks": 2,
    "critical_immediate": True,
    "request_timeout": 15,
    "discord_username": "Service Status Monitor C2 TEST"
}

WAIT_SECONDS = 30


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

logger = logging.getLogger("C2AlertFlowTest")


# ============================================================
# SIMULATED STATUS
# ============================================================

def simulated_result(status):

    if status == "outage":

        return {
            "status": "outage",
            "reason": (
                "[C2 TESZT] Szimulált szolgáltatásleállás. "
                "Ez nem valódi incidens."
            ),
            "critical": False
        }

    return {
        "status": "operational",
        "reason": (
            "[C2 TESZT] Szimulált helyreállás."
        ),
        "critical": False
    }


# ============================================================
# RUN CHECK
# ============================================================

def run_check(state, simulated_status):

    logger.info(
        "Simulated check: %s",
        simulated_status
    )

    with patch.object(
        monitor,
        "fetch_json",
        return_value={}
    ), patch.object(
        monitor,
        "analyze_statuspage",
        return_value=simulated_result(simulated_status)
    ):

        new_state = monitor.process_service(
            SERVICE_ID,
            SERVICE_CONFIG,
            SETTINGS,
            state
        )

    return new_state


# ============================================================
# ASSERTIONS
# ============================================================

def assert_condition(condition, message):

    if not condition:

        raise AssertionError(message)

    logger.info(
        "PASS: %s",
        message
    )


# ============================================================
# MAIN
# ============================================================

def main():

    if not monitor.valid_webhook():

        logger.error(
            "DISCORD_WEBHOOK_URL is missing or invalid"
        )

        sys.exit(1)

    logger.info("=" * 60)
    logger.info("C2 full alert flow test started")
    logger.info("=" * 60)

    with tempfile.TemporaryDirectory() as directory:

        state_path = Path(directory) / "c2_test_status.json"

        state = monitor.default_state()

        # ----------------------------------------------------
        # 1. FIRST OUTAGE
        # ----------------------------------------------------

        state = run_check(state, "outage")

        assert_condition(
            state["fail_count"] == 1
            and state["alert_sent"] is False,
            "First outage does not send alert"
        )

        monitor.save_json(state_path, state)

        # ----------------------------------------------------
        # 2. SECOND OUTAGE
        # ----------------------------------------------------

        state = run_check(state, "outage")

        assert_condition(
            state["fail_count"] == 2
            and state["alert_sent"] is True
            and state["message_id"] is not None
            and state["channel_id"] is not None,
            "Second outage sends C2 Discord alert"
        )

        original_message_id = state["message_id"]

        original_link = monitor.discord_message_link(
            state
        )

        assert_condition(
            original_link is not None,
            "Original Discord message link generated"
        )

        logger.info(
            "Original message URL: %s",
            original_link
        )

        monitor.save_json(state_path, state)

        # ----------------------------------------------------
        # 3. CONTINUING OUTAGE
        # ----------------------------------------------------

        state = run_check(state, "outage")

        assert_condition(
            state["alert_sent"] is True
            and state["message_id"] == original_message_id,
            "Continuing outage does not create new alert"
        )

        # ----------------------------------------------------
        # WAIT
        # ----------------------------------------------------

        logger.info(
            "Waiting %s seconds before recovery...",
            WAIT_SECONDS
        )

        time.sleep(WAIT_SECONDS)

        # ----------------------------------------------------
        # 4. FIRST RECOVERY
        # ----------------------------------------------------

        state = run_check(state, "operational")

        assert_condition(
            state["success_count"] == 1
            and state["alert_sent"] is True,
            "First recovery does not edit alert"
        )

        # ----------------------------------------------------
        # 5. SECOND RECOVERY
        # ----------------------------------------------------

        state = run_check(state, "operational")

        assert_condition(
            state["success_count"] >= 2
            and state["alert_sent"] is False
            and state["message_id"] is None
            and state["recovery_message_sent"] is False,
            "Second recovery completes C2 flow"
        )

        monitor.save_json(state_path, state)

        logger.info(
            "Final isolated state:\n%s",
            json.dumps(
                state,
                indent=2,
                ensure_ascii=False
            )
        )

    logger.info("=" * 60)
    logger.info("C2 full alert flow test completed successfully")
    logger.info("=" * 60)


if __name__ == "__main__":
    main()
