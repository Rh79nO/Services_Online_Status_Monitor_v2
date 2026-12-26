import requests
from collections import defaultdict

URL = "https://xnotify.xboxlive.com/servicestatusv6/HU/hu-HU"

TIMEOUT = 15


def main():

    response = requests.get(
        URL,
        timeout=TIMEOUT,
        headers={
            "Accept": "application/json",
            "User-Agent": "ServiceStatusMonitor/1.0"
        }
    )

    response.raise_for_status()

    data = response.json()

    if not isinstance(data, dict):
        raise ValueError("Invalid Xbox API response")

    statuses = defaultdict(list)

    def collect_status(name, status):

        if not isinstance(status, dict):
            return

        status_name = status.get("Name")
        status_id = status.get("Id")

        if (
            not isinstance(status_name, str)
            or type(status_id) is not int
        ):
            return

        key = (status_name, status_id)

        statuses[key].append(name)

    # Overall status

    overall = data.get("Status", {}).get("Overall", {})

    collect_status(
        "Xbox Overall",
        overall
    )

    # Core services

    for service in data.get("CoreServices", []):

        service_name = service.get("Name", "Unknown")

        collect_status(
            service_name,
            service.get("Status")
        )

        for scenario in service.get("Scenarios", []):

            scenario_name = scenario.get(
                "Name",
                "Unknown"
            )

            scenario_id = scenario.get("Id")

            collect_status(
                f"{service_name} / {scenario_name} ({scenario_id})",
                scenario.get("Status")
            )

            incidents = scenario.get("Incidents", [])

            if isinstance(incidents, list) and incidents:

                print(
                    f"\nACTIVE INCIDENT: {scenario_name}"
                )

                print(
                    f"Scenario ID: {scenario_id}"
                )

                print(
                    f"Scenario status: {scenario.get('Status')}"
                )

                print(
                    f"Incident count: {len(incidents)}"
                )

    # Results

    print("\n" + "=" * 60)
    print("XBOX STATUS CODES")
    print("=" * 60)

    for (name, status_id), services in sorted(
        statuses.items(),
        key=lambda item: item[0][1]
    ):

        print(
            f"\nStatus: {name} | ID: {status_id}"
        )

        print(
            f"Occurrences: {len(services)}"
        )

        for service in services[:10]:
            print(f"  - {service}")

    print("\nDiagnostic completed.")


if __name__ == "__main__":
    main()
