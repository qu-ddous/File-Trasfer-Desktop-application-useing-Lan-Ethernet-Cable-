import ipaddress
import psutil
import socket
import logging
from typing import List, Dict, Any, Optional

logger = logging.getLogger(__name__)

_NON_ETHERNET_KEYWORDS = (
    "*",  # Windows Microsoft Wi-Fi Direct Virtual Adapter ("Local Area Connection* 1", etc.)
    "wi-fi", "wifi", "wlan", "wireless",
    "virtual", "vethernet", "vmware", "vbox", "hyper-v",
    "cellular", "mobile", "bluetooth", "docker", "wsl",
    "loopback", "pseudo", "teredo", "isatap", "tap", "tun", "vpn", "npcap"
)


def _is_physical_ethernet_name(iface_name: str) -> bool:
    lower_name = iface_name.lower()
    if any(k in lower_name for k in _NON_ETHERNET_KEYWORDS):
        return False
    return (
        "ethernet" in lower_name
        or lower_name.startswith("eth")
        or "lan" in lower_name
        or "local area connection" in lower_name
    )


def get_network_interfaces() -> List[Dict[str, Any]]:
    """
    Enumerates all network interfaces using real hardware link state (isup).
    Strictly separates physical Ethernet cables from Wi-Fi and Windows Virtual Adapters.
    """
    interfaces = []
    stats = psutil.net_if_stats()
    addrs = psutil.net_if_addrs()

    for iface_name, iface_addrs in addrs.items():
        iface_stat = stats.get(iface_name)
        hw_is_up = bool(iface_stat.isup) if iface_stat else False
        speed = iface_stat.speed if iface_stat else 0

        ipv4_entries = []
        mac = None
        broadcast = None

        for addr in iface_addrs:
            if addr.family == socket.AF_INET:
                ip_val = addr.address
                default_mask = "255.255.0.0" if ip_val.startswith("169.254.") else "255.255.255.0"
                netmask_val = addr.netmask or default_mask
                ipv4_entries.append((ip_val, netmask_val))
                if addr.broadcast:
                    broadcast = addr.broadcast
            elif getattr(addr, "family", None) == getattr(psutil, "AF_LINK", -1) or addr.family == 17:
                mac = addr.address

        lower_name = iface_name.lower()
        is_loopback = ("loopback" in lower_name or any(ip == "127.0.0.1" for ip, _ in ipv4_entries))
        is_wifi = (
            "wi-fi" in lower_name
            or "wifi" in lower_name
            or "wlan" in lower_name
            or "wireless" in lower_name
            or "*" in lower_name  # Microsoft Wi-Fi Direct Virtual Adapters
        )
        is_ethernet = _is_physical_ethernet_name(iface_name) and not is_loopback

        # Never treat disconnected cables (hw_is_up == False) as online just because a static IP exists!
        effective_is_up = hw_is_up and not is_loopback
        if is_ethernet and hw_is_up and speed <= 0:
            # Windows reports speed > 0 when physically linked; speed == 0 means no link carrier
            effective_is_up = False

        for ip, netmask in ipv4_entries:
            calc_bcast = broadcast
            if not calc_bcast:
                try:
                    net = ipaddress.IPv4Network(f"{ip}/{netmask}", strict=False)
                    calc_bcast = str(net.broadcast_address)
                except Exception:
                    calc_bcast = "255.255.255.255"

            interfaces.append({
                "interface_name": iface_name,
                "ip_address": ip,
                "netmask": netmask,
                "broadcast": calc_bcast,
                "mac_address": mac or "",
                "is_up": effective_is_up,
                "speed_mbps": speed if effective_is_up else 0,
                "is_ethernet": is_ethernet,
                "is_wifi": is_wifi,
                "is_loopback": is_loopback
            })

    return interfaces


def get_active_ethernet_interfaces() -> List[Dict[str, Any]]:
    """Returns ONLY physically plugged-in, carrier-active Ethernet cable interfaces."""
    return [
        i for i in get_network_interfaces()
        if i["is_ethernet"]
        and not i["is_wifi"]
        and not i["is_loopback"]
        and i["is_up"]
        and not i["ip_address"].startswith("127.")
    ]


def is_ip_on_ethernet_subnet(peer_ip: str) -> Optional[Dict[str, Any]]:
    """
    Verifies that peer_ip falls strictly within an active physical Ethernet adapter's subnet.
    Returns the matching Ethernet interface dict, or None if the IP came over Wi-Fi / non-Ethernet.
    """
    try:
        addr = ipaddress.IPv4Address(peer_ip.strip())
    except Exception:
        return None

    for eth in get_active_ethernet_interfaces():
        try:
            net = ipaddress.IPv4Network(f"{eth['ip_address']}/{eth['netmask']}", strict=False)
            if addr in net:
                return eth
        except Exception:
            continue
    return None


def is_ip_on_wifi_subnet(peer_ip: str) -> bool:
    """Returns True if peer_ip belongs to any non-Ethernet/Wi-Fi adapter subnet (e.g. Wi-Fi LAN)."""
    try:
        addr = ipaddress.IPv4Address(peer_ip.strip())
    except Exception:
        return False

    for iface in get_network_interfaces():
        if iface["is_wifi"] and iface["is_up"]:
            try:
                net = ipaddress.IPv4Network(f"{iface['ip_address']}/{iface['netmask']}", strict=False)
                if addr in net:
                    return True
            except Exception:
                continue
    return False


def get_best_lan_ip() -> Optional[Dict[str, Any]]:
    """
    Picks ONLY an active physical Ethernet cable adapter.
    Never falls back to Wi-Fi or Microsoft Wi-Fi Direct virtual adapters.
    """
    active_ethernets = get_active_ethernet_interfaces()
    if active_ethernets:
        return active_ethernets[0]

    # Check if Ethernet hardware exists even when unplugged
    ifaces = get_network_interfaces()
    physical_eths = [i for i in ifaces if i["is_ethernet"] and not i["is_loopback"]]
    if physical_eths:
        eth = physical_eths[0]
        return {
            "interface_name": eth["interface_name"],
            "ip_address": "Cable Unplugged",
            "netmask": "255.255.255.0",
            "broadcast": "255.255.255.255",
            "mac_address": eth["mac_address"],
            "is_up": False,
            "speed_mbps": 0,
            "is_ethernet": True,
            "is_wifi": False,
            "is_loopback": False
        }

    return {
        "interface_name": "Ethernet (Cable Unplugged)",
        "ip_address": "Cable Unplugged",
        "netmask": "255.255.255.0",
        "broadcast": "255.255.255.255",
        "mac_address": "",
        "is_up": False,
        "speed_mbps": 0,
        "is_ethernet": True,
        "is_wifi": False,
        "is_loopback": True
    }
