"""Multi-transport zero-cost telephony engine: Android ADB+HFP, Free SIP VoIP, WS API & iPhone Phone Link."""
from core.telephony.android_hfp_bridge import (
    AndroidHFPTransport,
    CallTransport,
    find_adb_exe,
    list_adb_devices,
    list_bluetooth_hfp_endpoints,
    preflight_hardware_check,
    sanitize_phone_number,
)
from core.telephony.audio_utils import (
    load_telephony_config,
    pcm16_to_ulaw,
    pcm16_to_wav_bytes,
    resample_pcm16,
    save_telephony_config,
    tts_to_pcm16,
    ulaw_to_pcm16,
)
from core.telephony.call_session import MultilingualCallEngine, build_opening_script
from core.telephony.iphone_phonelink_bridge import (
    IPhonePhoneLinkTransport,
    list_iphone_hfp_endpoints,
    preflight_iphone_phonelink_check,
)
from core.telephony.mail_alert_watcher import extract_interview_alert, scan_gmail_shortlist_alerts
from core.telephony.sip_transport import SipVoipTransport, normalize_sip_uri, preflight_sip_check
from core.telephony.ws_call_transport import (
    CallRelayHub,
    CallRoom,
    WebSocketCallTransport,
    get_call_relay_hub,
    mount_call_routes,
    preflight_ws_call_check,
)

__all__ = [
    "AndroidHFPTransport",
    "CallRelayHub",
    "CallRoom",
    "CallTransport",
    "IPhonePhoneLinkTransport",
    "MultilingualCallEngine",
    "SipVoipTransport",
    "WebSocketCallTransport",
    "build_opening_script",
    "extract_interview_alert",
    "find_adb_exe",
    "get_call_relay_hub",
    "list_adb_devices",
    "list_bluetooth_hfp_endpoints",
    "list_iphone_hfp_endpoints",
    "load_telephony_config",
    "mount_call_routes",
    "normalize_sip_uri",
    "pcm16_to_ulaw",
    "pcm16_to_wav_bytes",
    "preflight_hardware_check",
    "preflight_iphone_phonelink_check",
    "preflight_sip_check",
    "preflight_ws_call_check",
    "resample_pcm16",
    "sanitize_phone_number",
    "save_telephony_config",
    "scan_gmail_shortlist_alerts",
    "tts_to_pcm16",
    "ulaw_to_pcm16",
]
