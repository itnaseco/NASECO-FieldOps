"""Optional, cached plot forecast from MET Norway Locationforecast.

An administrator must review the provider terms and configure
fieldops_weather_terms_accepted and fieldops_weather_user_agent in site_config.
"""

from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

import frappe
import requests
from frappe import _


@frappe.whitelist()
def get_plot_forecast(plot):
    plot_doc = frappe.get_doc("Farm Plot", plot)
    farmer = frappe.db.get_value("Outgrower", plot_doc.outgrower, "farmer_user")
    if not (frappe.has_permission("Farm Plot", "read", plot) or farmer == frappe.session.user):
        frappe.throw(_("You cannot view this plot's forecast."), frappe.PermissionError)

    if not frappe.conf.get("fieldops_weather_terms_accepted") or not frappe.conf.get("fieldops_weather_user_agent"):
        return {"days": [], "unavailable_reason": "Weather service is not configured."}

    vertices = list(plot_doc.polygon or [])
    if len(vertices) < 3:
        return {"days": [], "unavailable_reason": "Plot boundary is unavailable."}
    lat = round(sum(float(p.latitude) for p in vertices) / len(vertices), 4)
    lon = round(sum(float(p.longitude) for p in vertices) / len(vertices), 4)
    key = f"fieldops:weather:v1:{lat}:{lon}"
    cached = frappe.cache().get_value(key)
    if cached:
        return cached

    response = requests.get(
        "https://api.met.no/weatherapi/locationforecast/2.0/compact",
        params={"lat": lat, "lon": lon},
        headers={"User-Agent": frappe.conf.fieldops_weather_user_agent, "Accept": "application/json"},
        timeout=12,
    )
    response.raise_for_status()
    forecast = defaultdict(lambda: {"temperatures": [], "precipitation_mm": 0.0})
    for interval in response.json().get("properties", {}).get("timeseries", []):
        date = datetime.fromisoformat(interval["time"].replace("Z", "+00:00")).astimezone(ZoneInfo("Africa/Kampala")).date().isoformat()
        instant = interval.get("data", {}).get("instant", {}).get("details", {})
        if instant.get("air_temperature") is not None:
            forecast[date]["temperatures"].append(float(instant["air_temperature"]))
        data = interval.get("data", {})
        for period in ("next_1_hours", "next_6_hours", "next_12_hours"):
            details = data.get(period, {}).get("details", {})
            if details.get("precipitation_amount") is not None:
                forecast[date]["precipitation_mm"] += float(details["precipitation_amount"])
                break
    days = []
    for date, values in sorted(forecast.items())[:7]:
        temperatures = values["temperatures"]
        days.append({
            "date": date,
            "temperature_c": round(sum(temperatures) / len(temperatures), 1) if temperatures else None,
            "precipitation_mm": round(values["precipitation_mm"], 1),
        })
    result = {
        "days": days, "updated_at": datetime.now().isoformat(timespec="minutes"),
        "source": "MET Norway Locationforecast; CC BY 4.0",
        "license_url": "https://creativecommons.org/licenses/by/4.0/",
    }
    frappe.cache().set_value(key, result, expires_in_sec=10800)
    return result
