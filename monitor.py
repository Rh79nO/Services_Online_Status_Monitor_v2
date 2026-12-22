import os
import json
import sys
import logging
import requests

from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse


# ============================================================
# CONFIGURATION
# ============================================================

CONFIG_FILE = Path("config.json")
STATUS_FILE = Path("status.json")

DISCORD_WEBHOOK = os.getenv(
    "DISCORD_WEBHOOK_URL", ""
).strip()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

logger = logging.getLogger("ServiceStatusMonitor")


# ============================================================
# CONSTANTS
# ============================================================

ACTIVE_INCIDENT_STATUSES = {
    "investigating",
    "identified",
    "monitoring"
}

SEVERE_IMPACTS = {
    "major",
    "critical"
}

KNOWN_COMPONENT_STATUSES = {
    "operational",
    "degraded_performance",
    "partial_outage",
    "major_outage",
    "under_maintenance"
}

SEVERE_COMPONENT_STATUSES = {
    "major_outage"
}

HEALTHY_COMPONENT_STATUS = "operational"


# ============================================================
# FILE HANDLING
# ============================================================

def load_json(path, default=None):

    if default is None:
        default = {}

    if not path.exists():
        return default

    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


def save_json(path, data):

    temp_path = path.with_suffix(
        path.suffix + ".tmp"
    )

    with open(temp_path, "w", encoding="utf-8") as file:

        json.dump(
            data,
            file,
            indent=2,
            ensure_ascii=False
        )

        file.write("\n")

    os.replace(temp_path, path)


# ============================================================
# TIME
# ============================================================

def utc_now():

    return datetime.now(
        timezone.utc
    ).strftime("%Y-%m-%d %H:%M:%S UTC")


# ============================================================
# HTTP REQUESTS
# ============================================================

def fetch_status(url, timeout):

    try:

        response = requests.get(
            url,
            timeout=timeout,
            headers={
                "User-Agent": "ServiceStatusMonitor/2.0",
                "Accept": "application/json"
            }
        )

        response.raise_for_status()

        data = response.json()

        if not isinstance(data, dict):
            raise ValueError("Invalid API response")

        if not isinstance(data.get("components"), list):
            raise ValueError("Missing components list")

        # Some providers do not include incidents.
        # Missing incidents are handled by the analyzer.

        if (
            "incidents" in data
            and not isinstance(data["incidents"], list)
        ):
            raise ValueError("Invalid incidents list")

        return data

    except (
        requests.RequestException,
        ValueError
    ) as error:

        logger.warning(
            "Status API unavailable: %s | %s",
            url,
            error
        )

        return None


# ============================================================
# COMPONENT MATCHING
# ============================================================

def is_important_component(component, service_config):

    if not isinstance(component, dict):
        return False

    component_id = str(
        component.get("id", "")
    )

    component_name = str(
        component.get("name", "")
    ).casefold()

    # --------------------------------------------------------
    # MATCH BY EXACT COMPONENT ID
    # --------------------------------------------------------

    important_ids = service_config.get(
        "important_component_ids"
    )

    if important_ids is not None:

        return component_id in {
            str(item)
            for item in important_ids
        }

    # --------------------------------------------------------
    # MATCH BY COMPONENT NAME
    # --------------------------------------------------------

    keywords = service_config.get(
        "important_components",
        []
    )

    for keyword in keywords:

        if not isinstance(keyword, str):
            continue

        keyword = keyword.strip().casefold()

        if keyword and keyword in component_name:
            return True

    return False


def get_important_components(data, service_config):

    components = []

    for component in data.get("components", []):

        if is_important_component(
            component,
            service_config
        ):

            components.append(component)

    return components


# ============================================================
# INCIDENT MATCHING
# ============================================================

def incident_affects_components(
    incident,
    important_components
):

    important_ids = {
        str(component.get("id"))
        for component in important_components
        if component.get("id") is not None
    }

    incident_components = incident.get(
        "components",
        []
    )

    if not isinstance(incident_components, list):
        return False

    for component in incident_components:

        if isinstance(component, dict):

            component_id = component.get("id")

        else:

            component_id = component

        if (
            component_id is not None
            and str(component_id) in important_ids
        ):

            return True

    return False


# ============================================================
# STATUS ANALYSIS
# ============================================================

def analyze_status(data, service_config):

    service_name = service_config.get(
        "name",
        "Unknown"
    )

    source = service_config.get(
        "source",
        "statuspage"
    )

    important_components = get_important_components(
        data,
        service_config
    )

    # --------------------------------------------------------
    # NO MATCHING COMPONENTS
    # --------------------------------------------------------

    if not important_components:

        logger.warning(
            "%s: no matching important components found",
            service_name
        )

        return {
            "status": "unknown",
            "critical": False,
            "reason": "No matching important components"
        }

    # --------------------------------------------------------
    # VERIFY CONFIGURED COMPONENT IDS
    # --------------------------------------------------------

    configured_ids = service_config.get(
        "important_component_ids"
    )

    if configured_ids is not None:

        found_ids = {
            str(component.get("id"))
            for component in important_components
        }

        missing_ids = (
            set(map(str, configured_ids))
            - found_ids
        )

        if missing_ids:

            logger.warning(
                "%s: configured component IDs missing: %s",
                service_name,
                ", ".join(sorted(missing_ids))
            )

            return {
                "status": "unknown",
                "critical": False,
                "reason": "Configured components missing"
            }

    problems = []
    partial_problems = []
    critical = False

    # --------------------------------------------------------
    # CHECK COMPONENT STATUS
    # --------------------------------------------------------

    for component in important_components:

        component_name = component.get(
            "name",
            "Unknown component"
        )

        component_status = component.get(
            "status",
            "unknown"
        )

        if component_status not in KNOWN_COMPONENT_STATUSES:

            logger.warning(
                "%s: unknown component status: %s",
                service_name,
                component_status
            )

            return {
                "status": "unknown",
                "critical": False,
                "reason": "Unknown component status"
            }

        if component_status in SEVERE_COMPONENT_STATUSES:

            problems.append(
                f"{component_name}: {component_status}"
            )

        elif component_status != HEALTHY_COMPONENT_STATUS:

            partial_problems.append(
                f"{component_name}: {component_status}"
            )

    # --------------------------------------------------------
    # CHECK INCIDENTS
    # --------------------------------------------------------

    if source == "statuspage":

        incidents = data.get("incidents")

        if incidents is None:

            logger.warning(
                "%s: incidents list missing",
                service_name
            )

            # Component status can still prove a major outage,
            # but cannot prove complete recovery when incident
            # information is unexpectedly missing.

            if not problems:

                return {
                    "status": "unknown",
                    "critical": False,
                    "reason": "Incident data unavailable"
                }

            incidents = []

        for incident in incidents:

            if not isinstance(incident, dict):
                continue

            incident_status = incident.get(
                "status",
                ""
            )

            incident_impact = incident.get(
                "impact",
                ""
            )

            if incident_status not in ACTIVE_INCIDENT_STATUSES:
                continue

            if incident_impact not in SEVERE_IMPACTS:
                continue

            if not incident_affects_components(
                incident,
                important_components
            ):
                continue

            incident_name = incident.get(
                "name",
                "Service incident"
            )

            problems.append(incident_name)

            if incident_impact == "critical":
                critical = True

    # --------------------------------------------------------
    # FINAL RESULT
    # --------------------------------------------------------

    problems = list(dict.fromkeys(problems))

    if problems:

        return {
            "status": "outage",
            "critical": critical,
            "reason": "; ".join(problems)
        }

    # A degraded or partially unavailable component is not
    # a major outage, but it is also not fully operational.
    # Do not use it to confirm recovery.

    if partial_problems:

        return {
            "status": "degraded",
            "critical": False,
            "reason": "; ".join(partial_problems)
        }

    return {
        "status": "operational",
        "critical": False,
        "reason": "Important components operational"
    }


# ============================================================
# DISCORD EMBEDS
# ============================================================

def create_embed(
    service_name,
    service_url,
    status,
    reason
):

    if status == "outage":

        title = (
            f"🔴 {service_name} | "
            "Szolgáltatási probléma"
        )

        description = (
            "Jelentős probléma észlelhető "
            "egy fontos szolgáltatásnál."
        )

        color = 15158332

        status_text = (
            "🔴 Szolgáltatási probléma"
        )

    else:

        title = (
            f"🟢 {service_name} | "
            "Helyreállt"
        )

        description = (
            "A korábban érintett szolgáltatás "
            "ismét megfelelően működik."
        )

        color = 3066993

        status_text = "🟢 Helyreállt"

    embed = {
        "title": title,
        "description": description,
        "color": color,
        "fields": [
            {
                "name": "Állapot",
                "value": status_text,
                "inline": False
            },
            {
                "name": "Részletek",
                "value": str(reason)[:1000],
                "inline": False
            }
        ],
        "footer": {
            "text": "Service Status Monitor"
        },
        "timestamp": datetime.now(
            timezone.utc
        ).isoformat()
    }

    if service_url:
        embed["url"] = service_url

    return embed


# ============================================================
# DISCORD WEBHOOK
# ============================================================

def valid_webhook():

    if not DISCORD_WEBHOOK:
        return False

    parsed = urlparse(DISCORD_WEBHOOK)

    return (
        parsed.scheme == "https"
        and parsed.hostname in {
            "discord.com",
            "discordapp.com"
        }
        and parsed.path.startswith(
            "/api/webhooks/"
        )
    )


def send_discord_message(
    embed,
    username,
    timeout
):

    if not valid_webhook():

        logger.error(
            "Missing or invalid Discord webhook"
        )

        return None

    payload = {
        "username": username,
        "embeds": [embed]
    }

    try:

        response = requests.post(
            DISCORD_WEBHOOK,
            params={"wait": "true"},
            json=payload,
            timeout=timeout
        )

        response.raise_for_status()

        message = response.json()

        message_id = message.get("id")

        if not message_id:
            raise ValueError(
                "Discord did not return message ID"
            )

        logger.info(
            "Discord alert sent: %s",
            message_id
        )

        return str(message_id)

    except (
        requests.RequestException,
        ValueError
    ) as error:

        logger.error(
            "Discord send failed: %s",
            error
        )

        return None


def edit_discord_message(
    message_id,
    embed,
    timeout
):

    if not valid_webhook() or not message_id:
        return False

    webhook_url = DISCORD_WEBHOOK.split("?")[0].rstrip("/")

    edit_url = (
        webhook_url
        + "/messages/"
        + str(message_id)
    )

    try:

        response = requests.patch(
            edit_url,
            json={
                "embeds": [embed]
            },
            timeout=timeout
        )

        response.raise_for_status()

        logger.info(
            "Discord message updated: %s",
            message_id
        )

        return True

    except requests.RequestException as error:

        logger.error(
            "Discord edit failed: %s",
            error
        )

        return False


# ============================================================
# STATE MANAGEMENT
# ============================================================

def default_service_state():

    return {
        "status": "operational",
        "fail_count": 0,
        "success_count": 0,
        "alert_sent": False,
        "message_id": None,
        "last_reason": "",
        "last_checked": None
    }


# ============================================================
# PROCESS SERVICE
# ============================================================

def process_service(
    service_id,
    service_config,
    settings,
    previous_state
):

    service_name = service_config.get(
        "name",
        service_id
    )

    logger.info(
        "Checking service: %s",
        service_name
    )

    state = default_service_state()

    state.update(previous_state)

    timeout = max(
        1,
        int(settings.get(
            "request_timeout",
            15
        ))
    )

    confirmation_checks = max(
        1,
        int(settings.get(
            "confirmation_checks",
            2
        ))
    )

    recovery_checks = max(
        1,
        int(settings.get(
            "recovery_checks",
            2
        ))
    )

    critical_immediate = settings.get(
        "critical_immediate",
        True
    )

    username = settings.get(
        "discord_username",
        "Service Status Monitor"
    )

    url = service_config.get("url")

    if not url:

        logger.warning(
            "%s: no status API configured",
            service_name
        )

        return state

    data = fetch_status(
        url,
        timeout
    )

    state["last_checked"] = utc_now()

    if data is None:

        logger.warning(
            "%s: status UNKNOWN",
            service_name
        )

        state["fail_count"] = 0
        state["success_count"] = 0

        return state

    result = analyze_status(
        data,
        service_config
    )

    current_status = result["status"]

    logger.info(
        "%s: %s | %s",
        service_name,
        current_status,
        result["reason"]
    )

    # --------------------------------------------------------
    # UNKNOWN
    # --------------------------------------------------------

    if current_status == "unknown":

        state["fail_count"] = 0
        state["success_count"] = 0

        logger.warning(
            "%s: insufficient status information",
            service_name
        )

        return state

    # --------------------------------------------------------
    # DEGRADED
    # --------------------------------------------------------

    if current_status == "degraded":

        # Minor degradation does not trigger an alert.
        # It also cannot confirm complete recovery.

        state["fail_count"] = 0
        state["success_count"] = 0

        logger.info(
            "%s: minor degradation ignored",
            service_name
        )

        return state

    # --------------------------------------------------------
    # OUTAGE
    # --------------------------------------------------------

    if current_status == "outage":

        state["fail_count"] += 1

        state["success_count"] = 0

        should_alert = (
            state["fail_count"] >= confirmation_checks
            or (
                result["critical"]
                and critical_immediate
            )
        )

        if should_alert and not state["alert_sent"]:

            embed = create_embed(
                service_name,
                service_config.get(
                    "status_url",
                    ""
                ),
                "outage",
                result["reason"]
            )

            message_id = send_discord_message(
                embed,
                username,
                timeout
            )

            if message_id:

                state["alert_sent"] = True
                state["message_id"] = message_id
                state["status"] = "outage"
                state["last_reason"] = result["reason"]

                logger.info(
                    "%s: outage alert confirmed",
                    service_name
                )

        elif state["alert_sent"]:

            state["status"] = "outage"

        return state

    # --------------------------------------------------------
    # OPERATIONAL
    # --------------------------------------------------------

    if current_status == "operational":

        state["success_count"] += 1

        state["fail_count"] = 0

        if not state["alert_sent"]:

            state["status"] = "operational"

            return state

        if state["success_count"] < recovery_checks:

            logger.info(
                "%s: recovery confirmation %s/%s",
                service_name,
                state["success_count"],
                recovery_checks
            )

            return state

        # ----------------------------------------------------
        # RECOVERY CONFIRMED
        # ----------------------------------------------------

        embed = create_embed(
            service_name,
            service_config.get(
                "status_url",
                ""
            ),
            "operational",
            state.get(
                "last_reason",
                "Service restored"
            )
        )

        message_id = state.get(
            "message_id"
        )

        success = edit_discord_message(
            message_id,
            embed,
            timeout
        )

        if success:

            state["status"] = "operational"
            state["alert_sent"] = False
            state["message_id"] = None
            state["last_reason"] = ""

            logger.info(
                "%s: recovery confirmed",
                service_name
            )

        else:

            logger.warning(
                "%s: recovery message update failed",
                service_name
            )

        return state

    return state


# ============================================================
# MAIN
# ============================================================

def main():

    logger.info(
        "========================================"
    )

    logger.info(
        "Service Status Monitor started"
    )

    logger.info(
        "========================================"
    )

    if not CONFIG_FILE.exists():

        logger.error(
            "config.json not found"
        )

        sys.exit(1)

    config = load_json(
        CONFIG_FILE
    )

    if not isinstance(config, dict):

        logger.error(
            "Invalid configuration"
        )

        sys.exit(1)

    settings = config.get(
        "settings",
        {}
    )

    services = config.get(
        "services",
        {}
    )

    if not isinstance(services, dict):

        logger.error(
            "Invalid services configuration"
        )

        sys.exit(1)

    states = load_json(
        STATUS_FILE,
        {}
    )

    if not isinstance(states, dict):

        logger.error(
            "Invalid status.json"
        )

        sys.exit(1)

    errors = 0

    for service_id, service_config in services.items():

        if not service_config.get(
            "enabled",
            False
        ):

            logger.info(
                "%s: monitoring disabled",
                service_id
            )

            continue

        previous_state = states.get(
            service_id,
            {}
        )

        try:

            new_state = process_service(
                service_id,
                service_config,
                settings,
                previous_state
            )

            states[service_id] = new_state

            save_json(
                STATUS_FILE,
                states
            )

        except Exception:

            errors += 1

            logger.exception(
                "Unexpected error while checking %s",
                service_id
            )

    logger.info(
        "========================================"
    )

    logger.info(
        "Service Status Monitor finished"
    )

    logger.info(
        "========================================"
    )

    if errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
