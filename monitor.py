import os
import sys
import json
import logging

from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urlparse

import requests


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
                "User-Agent": "ServiceStatusMonitor/4.0",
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
# XBOX STATUS ANALYSIS
# ============================================================

def xbox_status_key(status):

    if not isinstance(status, dict):
        return None

    # Accept both API and configuration field names.
    name = status.get(
        "Name",
        status.get("name")
    )

    status_id = status.get(
        "Id",
        status.get("id")
    )

    if not isinstance(name, str):
        return None

    if type(status_id) is not int:
        return None

    return (name, status_id)


def xbox_configured_statuses(config, field):

    values = config.get(field, [])

    if not isinstance(values, list):
        raise ValueError(
            f"Xbox configuration invalid: {field}"
        )

    statuses = set()

    for item in values:

        key = xbox_status_key(item)

        if key is None:
            raise ValueError(
                f"Invalid Xbox status mapping: {field}"
            )

        statuses.add(key)

    return statuses

# ============================================================
# XBOX DIAGNOSTIC ANALYSIS
# ============================================================

def analyze_xbox_diagnostics(data):

    core_services = data.get("CoreServices")

    if not isinstance(core_services, list):
        return None

    observed = {}

    for service in core_services:

        if not isinstance(service, dict):
            continue

        service_name = service.get(
            "Name",
            "Unknown service"
        )

        scenarios = service.get(
            "Scenarios",
            []
        )

        if not isinstance(scenarios, list):
            continue

        for scenario in scenarios:

            if not isinstance(scenario, dict):
                continue

            scenario_id = scenario.get("Id")

            if type(scenario_id) is not int:
                continue

            scenario_name = scenario.get(
                "Name",
                "Unknown scenario"
            )

            status = scenario.get("Status")

            status_key = xbox_status_key(status)

            if status_key is None:
                continue

            status_name, status_id = status_key

            observed[str(scenario_id)] = {
                "service": service_name,
                "scenario": scenario_name,
                "name": status_name,
                "id": status_id
            }

    return observed

# ============================================================
# XBOX DIAGNOSTIC NOTIFICATIONS
# ============================================================

def process_xbox_diagnostics(
    data,
    state,
    config,
    settings
):

    diagnostic_config = config.get(
        "xbox_diagnostics",
        {}
    )

    if not diagnostic_config.get(
        "enabled",
        False
    ):
        return state

    observed = analyze_xbox_diagnostics(data)

    if observed is None:

        logger.warning(
            "Xbox diagnostics: invalid API structure"
        )

        return state

    previous = state.get(
        "observed_statuses",
        {}
    )

    if not isinstance(previous, dict):
        previous = {}

    healthy = ("None", 1)

    changes = []

    for scenario_id, current in observed.items():

        current_key = (
            current["name"],
            current["id"]
        )

        old = previous.get(
            scenario_id
        )

        old_key = None

        if isinstance(old, dict):

            old_key = (
                old.get("name"),
                old.get("id")
            )

        # First observation: establish baseline.
        if old_key is None:

            if current_key != healthy:

                changes.append({
                    "scenario": current["scenario"],
                    "service": current["service"],
                    "old": "Not previously observed",
                    "new": f"{current_key[0]} / {current_key[1]}"
                })

        elif old_key != current_key:

            changes.append({
                "scenario": current["scenario"],
                "service": current["service"],
                "old": f"{old_key[0]} / {old_key[1]}",
                "new": f"{current_key[0]} / {current_key[1]}"
            })

    state["observed_statuses"] = observed

    if not changes:
        return state

    logger.info(
        "Xbox diagnostics: %s status changes detected",
        len(changes)
    )

    for change in changes:

        logger.info(
            "Xbox change: %s / %s | %s -> %s",
            change["service"],
            change["scenario"],
            change["old"],
            change["new"]
        )

    # One aggregated Discord message per run.

    max_changes = 10

    lines = []

    for change in changes[:max_changes]:

        lines.append(
            f"**{change['scenario']}**\n"
            f"{change['old']} → {change['new']}"
        )

    if len(changes) > max_changes:

        lines.append(
            f"... és további {len(changes) - max_changes} változás."
        )

    details = "\n\n".join(lines)

    all_recovered = all(
        change["new"] == "None / 1"
        for change in changes
    )

    if all_recovered:

        title = (
            "🟢 Xbox Network | "
            "Diagnosztikai helyreállás"
        )

        color = 3066993

    else:

        title = (
            "🟡 Xbox Network | "
            "Új státusz észlelve"
        )

        color = 16776960

    embed = {
        "title": title,
        "description": (
            "Az Xbox hivatalos státuszadataiban "
            "változást észleltünk.\n\n"
            "Ez diagnosztikai értesítés, "
            "nem megerősített szolgáltatásleállás."
        ),
        "color": color,
        "fields": [
            {
                "name": "Állapotváltozások",
                "value": details[:1000],
                "inline": False
            }
        ],
        "footer": {
            "text": "Xbox Status Diagnostic"
        },
        "timestamp": utc_now(),
        "url": config.get(
            "status_url",
            "https://support.xbox.com/xbox-live-status"
        )
    }

    timeout = max(
        1,
        int(settings.get(
            "request_timeout",
            15
        ))
    )

    username = settings.get(
        "discord_username",
        "Service Status Monitor"
    )

    message_id = send_discord(
        embed,
        username,
        timeout
    )

    if message_id:

        logger.info(
            "Xbox diagnostic notification sent: %s",
            message_id
        )

    return state


# ============================================================
# XBOX STATUS ANALYSIS
# ============================================================

def analyze_xbox(data, config):

    # --------------------------------------------------------
    # VALIDATE ROOT STRUCTURE
    # --------------------------------------------------------

    status_root = data.get("Status")

    if not isinstance(status_root, dict):

        return result(
            "unknown",
            "Xbox Status section missing"
        )

    overall = status_root.get("Overall")

    if not isinstance(overall, dict):

        return result(
            "unknown",
            "Xbox Overall status missing"
        )

    core_services = data.get("CoreServices")

    if not isinstance(core_services, list):

        return result(
            "unknown",
            "Xbox CoreServices missing"
        )

    important = config.get(
        "important_scenarios",
        {}
    )

    if not isinstance(important, dict) or not important:

        return result(
            "unknown",
            "No Xbox scenarios configured"
        )

    # --------------------------------------------------------
    # VALIDATE DATA FRESHNESS
    # --------------------------------------------------------

    updated_text = overall.get("LastUpdated")

    if not isinstance(updated_text, str):

        return result(
            "unknown",
            "Xbox update timestamp missing"
        )

    try:

        updated = datetime.fromisoformat(
            updated_text.replace("Z", "+00:00")
        )

        if updated.tzinfo is None:
            raise ValueError("Timezone missing")

        age = (
            datetime.now(timezone.utc)
            - updated.astimezone(timezone.utc)
        ).total_seconds()

    except (ValueError, OverflowError):

        return result(
            "unknown",
            "Invalid Xbox update timestamp"
        )

    max_age = max(
        60,
        int(config.get(
            "max_data_age_seconds",
            1800
        ))
    )

    if age < -300 or age > max_age:

        return result(
            "unknown",
            f"Xbox data stale or invalid: {age:.0f}s"
        )

    # --------------------------------------------------------
    # CONFIGURED STATUS MAPPINGS
    # --------------------------------------------------------

    healthy = xbox_configured_statuses(
        config,
        "healthy_statuses"
    )

    warnings = xbox_configured_statuses(
        config,
        "warning_statuses"
    )

    outages = xbox_configured_statuses(
        config,
        "outage_statuses"
    )

    if not healthy:

        return result(
            "unknown",
            "No healthy Xbox status configured"
        )

    if (
        healthy & warnings
        or healthy & outages
        or warnings & outages
    ):

        return result(
            "unknown",
            "Overlapping Xbox status mappings"
        )

    # --------------------------------------------------------
    # FIND IMPORTANT SCENARIOS
    # --------------------------------------------------------

    found = {}

    for service in core_services:

        if not isinstance(service, dict):
            continue

        scenarios = service.get("Scenarios")

        if not isinstance(scenarios, list):
            continue

        for scenario in scenarios:

            if not isinstance(scenario, dict):
                continue

            scenario_id = scenario.get("Id")

            if type(scenario_id) is not int:
                continue

            scenario_id = str(scenario_id)

            if scenario_id not in important:
                continue

            if scenario_id in found:

                return result(
                    "unknown",
                    f"Duplicate Xbox scenario: {scenario_id}"
                )

            found[scenario_id] = scenario

    missing = set(important) - set(found)

    if missing:

        return result(
            "unknown",
            "Missing Xbox scenarios: "
            + ", ".join(sorted(missing))
        )

    # --------------------------------------------------------
    # ANALYZE SCENARIOS
    # --------------------------------------------------------

    problems = []
    degraded = []
    unknown = []

    for scenario_id, scenario in found.items():

        name = important[scenario_id]

        status_key = xbox_status_key(
            scenario.get("Status")
        )

        if status_key is None:

            unknown.append(
                f"{name}: invalid status"
            )

            continue

        status_name, status_id = status_key

        incidents = scenario.get("Incidents")

        if not isinstance(incidents, list):

            unknown.append(
                f"{name}: invalid incidents"
            )

            continue

        logger.info(
            "Xbox scenario: %s | status=%s | id=%s | incidents=%s",
            name,
            status_name,
            status_id,
            len(incidents)
        )

        if status_key in outages:

            problems.append(
                f"{name}: {status_name}"
            )

        elif status_key in warnings:

            degraded.append(
                f"{name}: {status_name}"
            )

        elif status_key in healthy:

            if incidents:

                # An incident is present, but its severity
                # is not established by the supplied sample.
                unknown.append(
                    f"{name}: incident data requires review"
                )

        else:

            unknown.append(
                f"{name}: unknown status {status_name}/{status_id}"
            )

    # --------------------------------------------------------
    # FINAL RESULT
    # --------------------------------------------------------

    if unknown:

        logger.warning(
            "Xbox unknown conditions: %s",
            "; ".join(unknown)
        )

        return result(
            "unknown",
            "; ".join(unknown)
        )

    if problems:

        return result(
            "outage",
            "; ".join(problems)
        )

    if degraded:

        return result(
            "degraded",
            "; ".join(degraded)
        )

    return result(
        "operational",
        "All monitored Xbox Network scenarios operational"
    )

# ============================================================
# PLAYSTATION STATUS ANALYSIS
# ============================================================

def analyze_playstation(data, config):
    """
    Analyze PlayStation Network service status.

    Monitors selected services for the configured country.
    Returns operational, degraded, outage or unknown.
    """

    # --------------------------------------------------------
    # CONFIGURATION
    # --------------------------------------------------------

    country_code = config.get(
        "country_code",
        "HU"
    )

    important_services = set(
        config.get(
            "important_services",
            []
        )
    )

    outage_types = set(
        config.get(
            "outage_types",
            ["Outage"]
        )
    )

    warning_types = set(
        config.get(
            "warning_types",
            ["Degraded", "Maintenance", "Planned"]
        )
    )

    # --------------------------------------------------------
    # VALIDATE ROOT STRUCTURE
    # --------------------------------------------------------

    countries = data.get("countries")

    if not isinstance(countries, list):
        return result(
            "unknown",
            "PlayStation countries list missing"
        )

    # --------------------------------------------------------
    # FIND COUNTRY
    # --------------------------------------------------------

    country = None

    for item in countries:

        if not isinstance(item, dict):
            continue

        if item.get("countryCode") == country_code:
            country = item
            break

    if country is None:
        return result(
            "unknown",
            f"PlayStation country not found: {country_code}"
        )

    # --------------------------------------------------------
    # VALIDATE SERVICES
    # --------------------------------------------------------

    services = country.get("services")

    if not isinstance(services, list):
        return result(
            "unknown",
            "PlayStation services list missing"
        )

    if not important_services:
        return result(
            "unknown",
            "No PlayStation services configured"
        )

    found_services = set()

    outages = []
    warnings = []
    unknown = []

    # --------------------------------------------------------
    # ANALYZE IMPORTANT SERVICES
    # --------------------------------------------------------

    for service in services:

        if not isinstance(service, dict):
            continue

        service_id = service.get("serviceId")

        service_name = service.get(
            "serviceName",
            service_id
        )

        if service_id not in important_services:
            continue

        if service_id in found_services:
            return result(
                "unknown",
                f"Duplicate PlayStation service: {service_name}"
            )

        found_services.add(service_id)

        statuses = service.get("status")

        if not isinstance(statuses, list):
            unknown.append(
                f"{service_name}: invalid status list"
            )
            continue

        # No active incidents.
        if not statuses:

            logger.info(
                "PlayStation service: %s | operational",
                service_name
            )

            continue

        # Analyze active status entries.
        for status_item in statuses:

            if not isinstance(status_item, dict):
                unknown.append(
                    f"{service_name}: invalid status entry"
                )
                continue

            status_type = status_item.get(
                "statusType"
            )

            status_id = status_item.get(
                "statusId",
                "unknown"
            )

            logger.info(
                "PlayStation service: %s | type=%s | id=%s",
                service_name,
                status_type,
                status_id
            )

            description = (
                f"{service_name}: {status_type}"
            )

            if status_type in outage_types:
                outages.append(description)

            elif status_type in warning_types:
                warnings.append(description)

            else:
                unknown.append(description)

    # --------------------------------------------------------
    # CHECK MISSING SERVICES
    # --------------------------------------------------------

    missing = important_services - found_services

    if missing:
        return result(
            "unknown",
            "Missing PlayStation services: "
            + ", ".join(sorted(missing))
        )

    # --------------------------------------------------------
    # FINAL RESULT
    # --------------------------------------------------------

    if unknown:

        logger.warning(
            "PlayStation unknown conditions: %s",
            "; ".join(unknown)
        )

        return result(
            "unknown",
            "; ".join(unknown)
        )

    if outages:
        return result(
            "outage",
            "; ".join(dict.fromkeys(outages))
        )

    if warnings:
        return result(
            "degraded",
            "; ".join(dict.fromkeys(warnings))
        )

    return result(
        "operational",
        "Important PlayStation Network services operational"
    )

# ============================================================
# C2 TIME AND MESSAGE HELPERS
# ============================================================

def parse_utc(value):
    if not value:
        return None

    try:
        parsed = datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )

        if parsed.tzinfo is None:
            return None

        return parsed.astimezone(timezone.utc)

    except (ValueError, TypeError, AttributeError):
        return None


def format_time(value):
    parsed = parse_utc(value)

    if parsed is None:
        return "Nem ismert"

    return parsed.strftime("%Y.%m.%d. %H:%M UTC")


def format_duration(start, end):
    start_dt = parse_utc(start)
    end_dt = parse_utc(end)

    if start_dt is None or end_dt is None:
        return "Nem ismert"

    seconds = max(
        0,
        int((end_dt - start_dt).total_seconds())
    )

    hours, remainder = divmod(seconds, 3600)
    minutes, _ = divmod(remainder, 60)

    if hours:
        return f"{hours} óra {minutes} perc"

    return f"{minutes} perc"


def discord_message_link(state):

    message_id = state.get("message_id")
    channel_id = state.get("channel_id")

    guild_id = os.getenv(
        "DISCORD_GUILD_ID",
        ""
    ).strip()

    if not message_id or not channel_id or not guild_id:
        return None

    if not all(
        str(value).isdigit()
        for value in [
            message_id,
            channel_id,
            guild_id
        ]
    ):
        return None

    return (
        "https://discord.com/channels/"
        f"{guild_id}/{channel_id}/{message_id}"
    )


# ============================================================
# C2 DISCORD EMBEDS
# ============================================================

def create_c2_outage_embed(name, url, state):

    embed = {
        "title": f"🔴 {name} | Szolgáltatási probléma",
        "description": "Jelentős szolgáltatási probléma észlelve.",
        "color": 15158332,
        "fields": [
            {
                "name": "Állapot",
                "value": "🔴 Fennálló probléma",
                "inline": False
            },
            {
                "name": "Hiba első észlelése",
                "value": format_time(
                    state.get("outage_detected_at")
                ),
                "inline": True
            },
            {
                "name": "Riasztás elküldve",
                "value": format_time(
                    state.get("alert_sent_at")
                ),
                "inline": True
            },
            {
                "name": "Eredeti hibaleírás",
                "value": (
                    state.get("last_reason")
                    or "Nincs részlet"
                )[:1000],
                "inline": False
            }
        ],
        "footer": {
            "text": "Service Status Monitor | C2"
        },
        "timestamp": utc_now()
    }

    if url:
        embed["url"] = url

    return embed


def create_c2_recovered_embed(name, url, state):

    embed = create_c2_outage_embed(
        name,
        url,
        state
    )

    embed["title"] = f"🟢 {name} | Helyreállt"
    embed["description"] = (
        "A korábban észlelt szolgáltatási probléma "
        "helyreállása megerősítve."
    )
    embed["color"] = 3066993

    embed["fields"][0]["value"] = "🟢 Helyreállt"

    embed["fields"].extend([
        {
            "name": "Helyreállás első észlelése",
            "value": format_time(
                state.get("recovery_detected_at")
            ),
            "inline": True
        },
        {
            "name": "Helyreállás megerősítve",
            "value": format_time(
                state.get("recovery_confirmed_at")
            ),
            "inline": True
        },
        {
            "name": "Megfigyelt fennakadás",
            "value": format_duration(
                state.get("outage_detected_at"),
                state.get("recovery_detected_at")
            ),
            "inline": False
        }
    ])

    return embed


def create_c2_recovery_notice(name, state):

    link = discord_message_link(state)

    details = (
        f"**Hiba észlelve:** "
        f"{format_time(state.get('outage_detected_at'))}\n"
        f"**Helyreállás megerősítve:** "
        f"{format_time(state.get('recovery_confirmed_at'))}\n"
        f"**Megfigyelt időtartam:** "
        f"{format_duration(state.get('outage_detected_at'), state.get('recovery_detected_at'))}"
    )

    if link:
        details += f"\n\n{link}"

    return {
        "title": f"🟢 {name} | Helyreállt",
        "description": details,
        "color": 3066993,
        "footer": {
            "text": "Service Status Monitor | C2"
        },
        "timestamp": utc_now()
    }

# ============================================================
# C2 DISCORD SEND
# ============================================================

def send_discord_c2(embed, username, timeout):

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

        message = response.json()

        message_id = message.get("id")
        channel_id = message.get("channel_id")
        guild_id = message.get("guild_id")

        if not message_id or not channel_id:
            raise ValueError(
                "Discord response missing message/channel ID"
            )

        logger.info(
            "C2 Discord message sent: %s",
            message_id
        )

        return {
            "message_id": str(message_id),
            "channel_id": str(channel_id),
            "guild_id": (
                str(guild_id)
                if guild_id is not None
                else None
            )
        }

    except (requests.RequestException, ValueError) as error:
        logger.error(
            "C2 Discord send failed: %s",
            error
        )
        return None

# ============================================================
# DISCORD WEBHOOK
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
# STATE MANAGEMENT
# ============================================================

def default_state():

    return {
        "status": "operational",
        "fail_count": 0,
        "success_count": 0,
        "alert_sent": False,
        "message_id": None,
        "channel_id": None,
        "guild_id": None,
        "last_reason": "",
        "last_checked": None,
        "outage_detected_at": None,
        "alert_sent_at": None,
        "recovery_detected_at": None,
        "recovery_confirmed_at": None,
        "original_message_updated": False,
        "recovery_message_sent": False
    }


# ============================================================
# PROCESS SERVICE
# ============================================================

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

    # --------------------------------------------------------
    # SELECT ANALYZER
    # --------------------------------------------------------

    if source == "steamstat":

        current = analyze_steam(
            data,
            config
        )

    elif source == "xbox_status":

        state = process_xbox_diagnostics(
            data,
            state,
            config,
            settings
        )

        current = analyze_xbox(
            data,
            config
        )

    elif source == "playstation_status":

        current = analyze_playstation(
            data,
            config
        )

    elif source in {"statuspage", "component_status"}:

        current = analyze_statuspage(
            data,
            config
        )

    else:

        current = result(
            "unknown",
            "Unsupported source"
        )

    status = current["status"]

    # --------------------------------------------------------
    # LOG SERVICE STATUS
    # --------------------------------------------------------

    logger.info(
        "%s: %s | %s",
        name,
        status,
        current["reason"]
    )

    # --------------------------------------------------------
    # UNKNOWN / DEGRADED
    # --------------------------------------------------------

    if status in {"unknown", "degraded"}:

        state["fail_count"] = 0
        state["success_count"] = 0
        state["recovery_detected_at"] = None

        return state

    # --------------------------------------------------------
    # OUTAGE
    # --------------------------------------------------------

    # --------------------------------------------------------
    # OUTAGE
    # --------------------------------------------------------

    if status == "outage":

        state["success_count"] = 0
        state["recovery_detected_at"] = None

        if not state["alert_sent"]:

            if state["fail_count"] == 0:
                state["outage_detected_at"] = utc_now()

            state["fail_count"] += 1

            should_alert = (
                state["fail_count"] >= confirmation
                or (
                    current["critical"]
                    and settings.get("critical_immediate", True)
                )
            )

            if should_alert:

                state["last_reason"] = current["reason"]
                state["alert_sent_at"] = utc_now()

                embed = create_c2_outage_embed(
                    name,
                    config.get("status_url", ""),
                    state
                )

                sent = send_discord_c2(
                    embed,
                    username,
                    timeout
                )

                if sent:

                    state.update(sent)
                    state["alert_sent"] = True
                    state["status"] = "outage"
                    state["original_message_updated"] = False
                    state["recovery_message_sent"] = False

        else:

            state["status"] = "outage"
            state["fail_count"] += 1

        return state


    # --------------------------------------------------------
    # OPERATIONAL
    # --------------------------------------------------------

    if status == "operational":

        state["fail_count"] = 0
        state["success_count"] += 1

        if not state["alert_sent"]:
            state["status"] = "operational"
            state["outage_detected_at"] = None
            state["recovery_detected_at"] = None
            return state

        if state["success_count"] == 1:
            state["recovery_detected_at"] = utc_now()

        if state["success_count"] < recovery:
            logger.info(
                "%s: recovery confirmation %s/%s",
                name,
                state["success_count"],
                recovery
            )
            return state

        if not state["recovery_confirmed_at"]:
            state["recovery_confirmed_at"] = utc_now()

        # ----------------------------------------------------
        # STEP 1: UPDATE ORIGINAL MESSAGE
        # ----------------------------------------------------

        if not state["original_message_updated"]:

            embed = create_c2_recovered_embed(
                name,
                config.get("status_url", ""),
                state
            )

            success = edit_discord(
                state.get("message_id"),
                embed,
                timeout
            )

            if not success:
                return state

            state["original_message_updated"] = True

        # ----------------------------------------------------
        # STEP 2: SEND SHORT RECOVERY NOTICE
        # ----------------------------------------------------

        if not state["recovery_message_sent"]:

            notice = create_c2_recovery_notice(
                name,
                state
            )

            sent = send_discord_c2(
                notice,
                username,
                timeout
            )

            if not sent:
                return state

            state["recovery_message_sent"] = True

        # ----------------------------------------------------
        # STEP 3: CLEAR ACTIVE INCIDENT
        # ----------------------------------------------------

        state["status"] = "operational"
        state["alert_sent"] = False
        state["message_id"] = None
        state["channel_id"] = None
        state["guild_id"] = None
        state["last_reason"] = ""
        state["outage_detected_at"] = None
        state["alert_sent_at"] = None
        state["recovery_detected_at"] = None
        state["recovery_confirmed_at"] = None
        state["original_message_updated"] = False
        state["recovery_message_sent"] = False

        logger.info(
            "%s: C2 recovery completed",
            name
        )

        return state


# ============================================================
# MAIN
# ============================================================

def main():

    logger.info("=" * 40)
    logger.info("Service Status Monitor started")
    logger.info("=" * 40)

    config = load_json(CONFIG_FILE)

    if not isinstance(config, dict):
        raise ValueError("Invalid config.json")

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
