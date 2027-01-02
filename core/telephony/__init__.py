"""Zero-cost Android ADB + Bluetooth HFP telephony and multilingual live call engine."""
from core.telephony.android_hfp_bridge import (
    AndroidHFPTransport,
    CallTransport,
    find_adb_exe,
    list_adb_devices,
    list_bluetooth_hfp_endpoints,
    preflight_hardware_check,
    sanitize_phone_number,
)
from core.telephony.call_session import MultilingualCallEngine, build_opening_script
from core.telephony.mail_alert_watcher import extract_interview_alert, scan_gmail_shortlist_alerts

__all__ = [
    "AndroidHFPTransport",
    "CallTransport",
    "MultilingualCallEngine",
    "build_opening_script",
    "extract_interview_alert",
    "find_adb_exe",
    "list_adb_devices",
    "list_bluetooth_hfp_endpoints",
    "preflight_hardware_check",
    "sanitize_phone_number",
    "scan_gmail_shortlist_alerts",
]
