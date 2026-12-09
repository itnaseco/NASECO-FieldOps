"""Render private Reported Work satellite maps after save.

An imagery outage must not interrupt farmer reporting or mobile sync.
"""

import io
import json
import math

import frappe
import requests
from PIL import Image, ImageDraw
from frappe.utils.file_manager import save_file


TILE_URL = (
    "https://server.arcgisonline.com/ArcGIS/rest/services/"
    "World_Imagery/MapServer/tile/{z}/{y}/{x}"
)
WIDTH, HEIGHT = 960, 640
TILE_SIZE = 256


def _world_pixel(latitude, longitude, zoom):
    latitude = max(-85.05112878, min(85.05112878, float(latitude)))
    scale = TILE_SIZE * 2**zoom
    x = (float(longitude) + 180) / 360 * scale
    sin_lat = math.sin(math.radians(latitude))
    y = (0.5 - math.log((1 + sin_lat) / (1 - sin_lat)) / (4 * math.pi)) * scale
    return x, y


def _coordinates(raw):
    value = json.loads(raw or "[]") if isinstance(raw, str) else raw
    coordinates = []
    for point in value or []:
        if isinstance(point, dict):
            latitude = point.get("latitude", point.get("lat"))
            longitude = point.get("longitude", point.get("lng"))
        else:
            latitude, longitude = point[0], point[1]
        coordinates.append((float(latitude), float(longitude)))
    return coordinates


def _render(plot_points, worked_points):
    # Fit the entire farm boundary, including a small margin around it.
    all_points = plot_points + worked_points
    zoom = 2
    for candidate in range(19, 1, -1):
        pixels = [_world_pixel(lat, lon, candidate) for lat, lon in all_points]
        if (max(p[0] for p in pixels) - min(p[0] for p in pixels) < WIDTH - 120
                and max(p[1] for p in pixels) - min(p[1] for p in pixels) < HEIGHT - 120):
            zoom = candidate
            break
    pixels = [_world_pixel(lat, lon, zoom) for lat, lon in all_points]
    center_x = (min(p[0] for p in pixels) + max(p[0] for p in pixels)) / 2
    center_y = (min(p[1] for p in pixels) + max(p[1] for p in pixels)) / 2
    left, top = center_x - WIDTH / 2, center_y - HEIGHT / 2

    image = Image.new("RGB", (WIDTH, HEIGHT), "#e6ece9")
    tile_min_x, tile_max_x = math.floor(left / TILE_SIZE), math.floor((left + WIDTH) / TILE_SIZE)
    tile_min_y, tile_max_y = math.floor(top / TILE_SIZE), math.floor((top + HEIGHT) / TILE_SIZE)
    loaded = 0
    with requests.Session() as session:
        for tile_y in range(tile_min_y, tile_max_y + 1):
            for tile_x in range(tile_min_x, tile_max_x + 1):
                if not (0 <= tile_x < 2**zoom and 0 <= tile_y < 2**zoom):
                    continue
                response = session.get(
                    TILE_URL.format(z=zoom, y=tile_y, x=tile_x), timeout=5
                )
                response.raise_for_status()
                with Image.open(io.BytesIO(response.content)) as tile:
                    image.paste(
                        tile.convert("RGB"),
                        (round(tile_x * TILE_SIZE - left), round(tile_y * TILE_SIZE - top)),
                    )
                loaded += 1
    if not loaded:
        raise ValueError("No satellite imagery tiles were available")

    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    def screen_points(points):
        return [
            (round(_world_pixel(lat, lon, zoom)[0] - left),
             round(_world_pixel(lat, lon, zoom)[1] - top))
            for lat, lon in points
        ]

    full = screen_points(plot_points)
    worked = screen_points(worked_points)
    draw.polygon(full, fill=(37, 99, 235, 24))
    draw.line(full + full[:1], fill=(37, 99, 235, 255), width=5, joint="curve")
    draw.polygon(worked, fill=(245, 158, 11, 95))
    draw.line(worked + worked[:1], fill=(245, 158, 11, 255), width=6, joint="curve")
    draw.rectangle((12, 12, 256, 72), fill=(255, 255, 255, 220))
    draw.line((24, 32, 46, 32), fill=(37, 99, 235, 255), width=5)
    draw.text((54, 24), "Full plot", fill=(20, 30, 40, 255))
    draw.line((142, 32, 164, 32), fill=(245, 158, 11, 255), width=5)
    draw.text((172, 24), "Worked", fill=(20, 30, 40, 255))
    draw.rectangle((WIDTH - 180, HEIGHT - 26, WIDTH - 8, HEIGHT - 6), fill=(255, 255, 255, 210))
    draw.text((WIDTH - 174, HEIGHT - 23), "Imagery: Esri and licensors", fill=(20, 30, 40, 255))
    output = io.BytesIO()
    Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB").save(
        output, format="PNG", optimize=True
    )
    return output.getvalue()


def generate_reported_work_map(name):
    """Best-effort background job; preserve any previously generated image."""
    try:
        report = frappe.get_doc("Reported Work", name)
        plot = frappe.get_doc("Farm Plot", report.plot)
        plot_points = [
            (float(row.latitude), float(row.longitude))
            for row in sorted(plot.polygon or [], key=lambda row: row.order_index or row.idx or 0)
        ]
        worked_points = _coordinates(report.worked_polygon)
        if len(plot_points) < 3 or len(worked_points) < 3:
            return
        content = _render(plot_points, worked_points)
        file_doc = save_file(
            f"reported_work_{name}_map.png", content, "Reported Work", name,
            is_private=1,
        )
        if file_doc and file_doc.file_url:
            frappe.db.set_value(
                "Reported Work", name, "worked_map_image", file_doc.file_url,
                update_modified=False,
            )
    except Exception:
        frappe.log_error(frappe.get_traceback(), f"Reported Work map generation failed: {name}")


def backfill_reported_work_derived_fields():
    """Refresh existing cycle totals and queue maps missing after upgrade."""
    from naseco_fieldopsbackend.input_reconciliation import refresh_crop_cycle_inputs

    reports = frappe.get_all(
        "Reported Work", fields=["name", "crop_cycle", "worked_map_image"]
    )
    for crop_cycle in {row.crop_cycle for row in reports if row.crop_cycle}:
        refresh_crop_cycle_inputs(crop_cycle)
    for report in reports:
        if not report.worked_map_image:
            frappe.enqueue(
                generate_reported_work_map, queue="short",
                enqueue_after_commit=True, name=report.name,
            )


def verify_reported_work_setup():
    """Return a concise site check for the map and provision rollup fields."""
    return {
        "reported_work_map_field": frappe.get_meta("Reported Work").has_field("worked_map_image"),
        "crop_cycle_provisions_field": frappe.get_meta("Crop Cycle").has_field("other_provisions"),
        "provision_rows_field": frappe.get_meta("Reported Work").has_field("provisions"),
        "reported_work_count": frappe.db.count("Reported Work"),
    }
