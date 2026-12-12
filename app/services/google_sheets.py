# app/services/google_sheets.py
"""Optional Google Sheets sync (Apps Script web-app endpoint).

Enabled only when the "Google Sheets sync" module is ON in Settings AND
GOOGLE_SHEETS_WEBHOOK_URL is set in the environment.
"""
import os
import json
import requests
from app.utils.formatting import format_clock


def _sheet_url():
    return (os.getenv('GOOGLE_SHEETS_WEBHOOK_URL') or '').strip()


def sheets_enabled():
    try:
        from flask import current_app
        return bool(_sheet_url()) and current_app.module_on('sheets')
    except Exception:
        return False


def send_booking_to_sheet(booking):
    """Send booking data to Google Sheets (call this AFTER admin approves)."""
    if not sheets_enabled():
        return False
    GOOGLE_SHEET_URL = _sheet_url()
    try:
        data = {
            "type": "booking",
            "customer_name": getattr(booking, "customer_name", "") or "",
            "customer_phone": getattr(booking, "customer_phone", "") or "",
            "booking_code": getattr(booking, "booking_code", "") or "",
            "stadium": booking.stadium.name if getattr(booking, "stadium", None) else "-",
            "date": booking.date.strftime('%Y-%m-%d') if getattr(booking, "date", None) else "",
            "hours": (
                f"{format_clock(booking.start_time, plain=True)}-{format_clock(booking.end_time, plain=True)}"
                if getattr(booking, "start_time", None) and getattr(booking, "end_time", None)
                else ""
            ),
            "price": float(getattr(booking, "final_price", 0) or 0),
            "status": getattr(booking, "status", "") or ""
        }

        response = requests.post(
            GOOGLE_SHEET_URL,
            data=json.dumps(data),
            headers={'Content-Type': 'text/plain;charset=utf-8'},
            timeout=30
        )

        print(f"✅ Booking sent to Google Sheets: {response.status_code}")
        return True

    except Exception as e:
        print(f"❌ Error sending booking to Google Sheets: {e}")
        return False


def send_order_to_sheet(order, items_text):
    """Send order data to Google Sheets"""
    if not sheets_enabled():
        return False
    GOOGLE_SHEET_URL = _sheet_url()
    try:
        delivery_method = (getattr(order, "delivery_method", "") or "").lower()

        if delivery_method == "delivery":
            area = getattr(order, "area", None)
            address = getattr(order, "address", None)

            if area and address:
                address_text = f"{area} - {address}"
            elif address:
                address_text = str(address)
            elif area:
                address_text = str(area)
            else:
                address_text = "عنوان غير متوفر"
        else:
            address_text = "استلام من المتجر"

        data = {
            "type": "order",
            "customer_name": getattr(order, "customer_name", "") or "",
            "customer_phone": getattr(order, "customer_phone", "") or "",
            "products": items_text or "",
            "total": float(getattr(order, "total_price", 0) or 0),
            "address": address_text,
            "status": getattr(order, "status", "") or ""
        }

        response = requests.post(
            GOOGLE_SHEET_URL,
            data=json.dumps(data),
            headers={'Content-Type': 'text/plain;charset=utf-8'},
            timeout=30
        )

        print(f"✅ Order sent to Google Sheets: {response.status_code}")
        return True

    except Exception as e:
        print(f"❌ Error sending order to Google Sheets: {e}")
        return False