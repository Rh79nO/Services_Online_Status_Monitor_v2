import os
import sys
import json
import logging
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urlparse

import requests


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


# ============================================================
# FILE HANDLING
# ============================================================

def load_json(path, default=None):

    if not path.exists():
        return {} if default is None else default

    with open(path, "r", encoding="utf-8") as file:
        return json.load(file)


def save_json(path, data):

    temp = path.with_suffix(path.suffix + ".tmp")

    with open(temp, "w", encoding="utf-8") as file:
        json.dump(
            data,
            file,
            indent=2,
            ensure_ascii=False
        )
        file.write("\n")

    os.replace(temp, path)


def utc_now():

    return datetime.now(timezone.utc).isoformat()


def result(status, reason, critical=False):

    return {
        "status": status,
        "reason": reason,
        "critical": critical
    }


# ============================================================
# HTTP
# ============================================================

def fetch_json(url, timeout):

    try:

        response = requests.get(
            url,
            timeout=timeout,
            headers={
                "User-Agent": "ServiceStatusMonitor/3.0",
                "Accept": "application/json"
            }
        )

        response.raise_for_status()

        data = response.json()

        if not isinstance(data, dict):
            raise ValueError("JSON root is not an object")

        return data

    except (requests.RequestException, ValueError) as error:

        logger.warning(
            "API unavailable: %s | %s",
            url,
            error
        )

        return None


# ============================================================
# STATUSPAGE COMPONENT MATCHING
# ============================================================

def important_component(component, config):

    if not isinstance(component, dict):
        return False

    ids = config.get("important_component_ids")

    if ids is not None:

        return str(component.get("id", "")) in {
            str(value) for value in ids
        }

    name = str(component.get("name", "")).casefold()

    for keyword in config.get("important_components", []):

        if not isinstance(keyword, str):
            continue

        keyword = keyword.strip().casefold()

        if keyword and keyword in name:
            return True

    return False


def get_components(data, config):

    return [
        component
        for component in data["components"]
        if important_component(component, config)
    ]


def incident_affects(incident, components):

    ids = {
        str(component.get("id"))
        for component in components
        if component.get("id") is not None
    }

    affected = incident.get("components", [])

    if not isinstance(affected, list):
        return False

    for component in affected:

        if isinstance(component, dict):
            component_id = component.get("id")
        else:
            component_id = component

        if str(component_id) in ids:
            return True

    return False


# ============================================================
# STATUSPAGE ANALYSIS
# ============================================================

def analyze_statuspage(data, config):

    if not isinstance(data.get("components"), list):
        return result("unknown", "Missing components")

    components = get_components(data, config)

    if not components:
        return result("unknown", "No matching components")

    configured_ids = config.get("important_component_ids")

    if configured_ids is not None:

        found = {
            str(component.get("id"))
            for component in components
        }

        if set(map(str, configured_ids)) - found:
            return result(
                "unknown",
                "Configured component IDs missing"
            )

    problems = []
    degraded = []
    critical = False

    for component in components:

        name = str(component.get("name", "Unknown"))
        status = component.get("status")

        if status not in KNOWN_COMPONENT_STATUSES:

            return result(
                "unknown",
                f"Unknown component status: {name}"
            )

        if status == "major_outage":

            problems.append(
                f"{name}: major outage"
            )

        elif status != "operational":

            degraded.append(
                f"{name}: {status}"
            )

    if config.get("source") == "statuspage":

        incidents = data.get("incidents")

        if not isinstance(incidents, list):

            if not problems:
                return result(
                    "unknown",
                    "Incident data unavailable"
                )

            incidents = []

        for incident in incidents:

            if not isinstance(incident, dict):
                continue

            if incident.get("status") not in ACTIVE_INCIDENT_STATUSES:
                continue

            impact = incident.get("impact")

            if impact not in SEVERE_IMPACTS:
                continue

            if not incident_affects(incident, components):
                continue

            problems.append(
                str(incident.get("name", "Service incident"))
            )

            if impact == "critical":
                critical = True

    if problems:

        return result(
            "outage",
            "; ".join(dict.fromkeys(problems)),
            critical
        )

    if degraded:

        return result(
            "degraded",
            "; ".join(degraded)
        )

    return result(
        "operational",
        "Important components operational"
    )


# ============================================================
# STEAMSTAT ANALYSIS
# ============================================================

def analyze_steam(data, config):

    notice = data.get("notice", "")

    if not isinstance(notice, str):

        return result(
            "unknown",
            "Invalid SteamStat notice"
        )

    if "not a public API" in notice.lower():

        logger.warning(
            "SteamStat.us is not a supported public API"
        )

    timestamp = data.get("time")

    if type(timestamp) is not int:

        return result(
            "unknown",
            "Missing SteamStat timestamp"
        )

    try:

        updated = datetime.fromtimestamp(
            timestamp,
            timezone.utc
        )

        age = (
            datetime.now(timezone.utc) - updated
        ).total_seconds()

    except (ValueError, OverflowError, OSError):

        return result(
            "unknown",
            "Invalid SteamStat timestamp"
        )

    max_age = int(
        config.get("max_data_age_seconds", 1800)
    )

    if age < -300 or age > max_age:

        return result(
            "unknown",
            f"SteamStat data is stale or invalid: {age:.0f}s"
        )

    services = data.get("services")

    if not isinstance(services, list):

        return result(
            "unknown",
            "Missing SteamStat services"
        )

    important = config.get("important_services", {})

    if not isinstance(important, dict) or not important:

        return result(
            "unknown",
            "No Steam services configured"
        )

    warning_codes = set(
        config.get("warning_codes", [1])
    )

    outage_codes = set(
        config.get("outage_codes", [2])
    )

    found = {}

    for item in services:

        if not isinstance(item, list) or len(item) < 3:
            continue

        service_id, code, description = item[:3]

        if not isinstance(service_id, str):
            continue

        if service_id not in important:
            continue

        if service_id in found:

            return result(
                "unknown",
                f"Duplicate Steam service: {service_id}"
            )

        if type(code) is not int:

            return result(
                "unknown",
                f"Invalid status code: {service_id}"
            )

        if code not in ({0} | warning_codes | outage_codes):

            return result(
                "unknown",
                f"Unknown status code: {service_id}={code}"
            )

        found[service_id] = {
            "code": code,
            "description": str(description)[:200]
        }

    missing = set(important) - set(found)

    if missing:

        return result(
            "unknown",
            "Missing Steam services: "
            + ", ".join(sorted(missing))
        )

    outages = []
    warnings = []

    for service_id, service in found.items():

        name = important[service_id]
        code = service["code"]
        description = service["description"]

        logger.info(
            "Steam component: %s | code=%s | %s",
            name,
            code,
            description
        )

        if code in outage_codes:

            outages.append(
                f"{name}: {description}"
            )

        elif code in warning_codes:

            warnings.append(
                f"{name}: {description}"
            )

    if outages:

        return result(
            "outage",
            "; ".join(outages)
        )

    if warnings:

        return result(
            "degraded",
            "; ".join(warnings)
        )

    return result(
        "operational",
        "Steam Community and Connection Managers operational"
    )


# ============================================================
# DISCORD
# ============================================================

def valid_webhook():

    if not DISCORD_WEBHOOK:
        return False

    parsed = urlparse(DISCORD_WEBHOOK)

    parts = parsed.path.strip("/").split("/")

    return (
        parsed.scheme == "https"
        and parsed.hostname in {
            "discord.com",
            "discordapp.com"
        }
        and len(parts) == 4
        and parts[0:2] == ["api", "webhooks"]
        and all(parts[2:])
    )


def create_embed(name, url, status, reason):

    outage = status == "outage"

    embed = {
        "title": (
            f"🔴 {name} | Szolgáltatási probléma"
            if outage
            else f"🟢 {name} | Helyreállt"
        ),
        "description": (
            "Jelentős probléma egy fontos szolgáltatásnál."
            if outage
            else "A korábban érintett szolgáltatás helyreállt."
        ),
        "color": 15158332 if outage else 3066993,
        "fields": [
            {
                "name": "Állapot",
                "value": (
                    "🔴 Szolgáltatási probléma"
                    if outage
                    else "🟢 Helyreállt"
                ),
                "inline": False
            },
            {
                "name": "Részletek",
                "value": str(reason)[:1000] or "Nincs részlet",
                "inline": False
            }
        ],
        "footer": {
            "text": "Service Status Monitor"
        },
        "timestamp": utc_now()
    }

    if url:
        embed["url"] = url

    return embed


def send_discord(embed, username, timeout):

    if not valid_webhook():

        logger.error("Invalid Discord webhook")
        return None

    try:

        response = requests.post(
            DISCORD_WEBHOOK,
            params={"wait": "true"},
            json={
                "username": username,
                "embeds": [embed]
            },
            timeout=timeout
        )

        response.raise_for_status()

        message_id = response.json().get("id")

        if not message_id:
            raise ValueError("Missing Discord message ID")

        logger.info(
            "Discord alert sent: %s",
            message_id
        )

        return str(message_id)

    except (requests.RequestException, ValueError) as error:

        logger.error(
            "Discord send failed: %s",
            error
        )

        return None


def edit_discord(message_id, embed, timeout):

    if not valid_webhook() or not message_id:
        return False

    base_url = DISCORD_WEBHOOK.split("?")[0].rstrip("/")

    try:

        response = requests.patch(
            f"{base_url}/messages/{message_id}",
            json={"embeds": [embed]},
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
# STATE
# ============================================================

def default_state():

    return {
        "status": "operational",
        "fail_count": 0,
        "success_count": 0,
        "alert_sent": False,
        "message_id": None,
        "last_reason": "",
        "last_checked": None
    }


def process_service(service_id, config, settings, previous):

    name = config.get("name", service_id)

    logger.info("Checking service: %s", name)

    state = default_state()
    state.update(previous)

    timeout = max(
        1,
        int(settings.get("request_timeout", 15))
    )

    confirmation = max(
        1,
        int(settings.get("confirmation_checks", 2))
    )

    recovery = max(
        1,
        int(settings.get("recovery_checks", 2))
    )

    username = settings.get(
        "discord_username",
        "Service Status Monitor"
    )

    source = config.get("source")
    url = config.get("url")

    if not url:

        logger.warning("%s: missing URL", name)
        return state

    data = fetch_json(url, timeout)

    state["last_checked"] = utc_now()

    if data is None:

        state["fail_count"] = 0
        state["success_count"] = 0

        logger.warning("%s: unknown", name)

        return state

    if source == "steamstat":

        current = analyze_steam(data, config)

    elif source in {"statuspage", "component_status"}:

        current = analyze_statuspage(data, config)

    else:

        current = result(
            "unknown",
            "Unsupported source"
        )

    status = current["status"]

    logger.info(
        "%s: %s | %s",
        name,
        status,
        current["reason"]
    )

    if status in {"unknown", "degraded"}:

        state["fail_count"] = 0
        state["success_count"] = 0

        return state

    if status == "outage":

        state["fail_count"] += 1
        state["success_count"] = 0

        should_alert = (
            state["fail_count"] >= confirmation
            or (
                current["critical"]
                and settings.get("critical_immediate", True)
            )
        )

        if should_alert and not state["alert_sent"]:

            embed = create_embed(
                name,
                config.get("status_url", ""),
                "outage",
                current["reason"]
            )

            message_id = send_discord(
                embed,
                username,
                timeout
            )

            if message_id:

                state["alert_sent"] = True
                state["message_id"] = message_id
                state["status"] = "outage"
                state["last_reason"] = current["reason"]

        elif state["alert_sent"]:

            state["status"] = "outage"

        return state

    if status == "operational":

        state["success_count"] += 1
        state["fail_count"] = 0

        if not state["alert_sent"]:

            state["status"] = "operational"
            return state

        if state["success_count"] < recovery:

            logger.info(
                "%s: recovery confirmation %s/%s",
                name,
                state["success_count"],
                recovery
            )

            return state

        embed = create_embed(
            name,
            config.get("status_url", ""),
            "operational",
            state.get("last_reason", "Service restored")
        )

        success = edit_discord(
            state.get("message_id"),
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
                name
            )

        return state

    return state


# ============================================================
# MAIN
# ============================================================

def main():

    logger.info("=" * 40)
    logger.info("Service Status Monitor started")
    logger.info("=" * 40)

    config = load_json(CONFIG_FILE)

    settings = config.get("settings", {})
    services = config.get("services", {})

    if not isinstance(services, dict):
        raise ValueError("Invalid services configuration")

    states = load_json(STATUS_FILE, {})

    if not isinstance(states, dict):
        raise ValueError("Invalid status.json")

    errors = 0

    for service_id, service_config in services.items():

        if not service_config.get("enabled", False):

            logger.info(
                "%s: monitoring disabled",
                service_id
            )

            continue

        try:

            previous = states.get(service_id, {})

            states[service_id] = process_service(
                service_id,
                service_config,
                settings,
                previous
            )

            save_json(STATUS_FILE, states)

        except Exception:

            errors += 1

            logger.exception(
                "Unexpected error checking %s",
                service_id
            )

    logger.info("=" * 40)
    logger.info("Service Status Monitor finished")
    logger.info("=" * 40)

    if errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
