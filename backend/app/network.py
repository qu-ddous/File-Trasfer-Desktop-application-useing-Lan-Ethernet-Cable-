import ipaddress
import psutil
import socket
import subprocess
import sys
import time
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


def _get_dhcp_enabled_map() -> Dict[str, bool]:
    """Reads Windows registry TCP/IP interface EnableDHCP flags in <2ms without subprocess overhead."""
    ip_dhcp_map: Dict[str, bool] = {}
    if sys.platform != "win32":
        return ip_dhcp_map
    try:
        import winreg
        reg_path = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, reg_path) as root:
            idx = 0
            while True:
                try:
                    subkey_name = winreg.EnumKey(root, idx)
                    idx += 1
                    with winreg.OpenKey(root, subkey_name) as sk:
                        def _q(name: str):
                            try:
                                return winreg.QueryValueEx(sk, name)[0]
                            except FileNotFoundError:
                                return None
                        enable_dhcp = _q("EnableDHCP")
                        if enable_dhcp is None:
                            continue
                        is_dhcp = bool(enable_dhcp)
                        static_ips = _q("IPAddress") or []
                        dhcp_ip = _q("DhcpIPAddress")
                        if isinstance(static_ips, str):
                            static_ips = [static_ips]
                        for ip_item in static_ips:
                            if ip_item and ip_item != "0.0.0.0":
                                ip_dhcp_map[str(ip_item)] = is_dhcp
                        if dhcp_ip and dhcp_ip != "0.0.0.0":
                            ip_dhcp_map[str(dhcp_ip)] = is_dhcp
                except OSError:
                    break
    except Exception:
        pass
    return ip_dhcp_map


def get_network_interfaces() -> List[Dict[str, Any]]:
    """
    Enumerates all network interfaces using real hardware link state (isup).
    Strictly separates physical Ethernet cables from Wi-Fi and Windows Virtual Adapters.
    """
    interfaces = []
    stats = psutil.net_if_stats()
    addrs = psutil.net_if_addrs()
    dhcp_map = _get_dhcp_enabled_map()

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

            dhcp_enabled = dhcp_map.get(ip)
            if dhcp_enabled is None and ip.startswith("169.254."):
                dhcp_enabled = True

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
                "is_loopback": is_loopback,
                "dhcp_enabled": dhcp_enabled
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
    Verifies that peer_ip falls strictly within an active physical Ethernet adapter's subnet,
    or is a link-local APIPA (169.254.x.x) address reachable over an active physical Ethernet cable.
    Returns the matching Ethernet interface dict, or None if the IP came over Wi-Fi / non-Ethernet.
    """
    try:
        addr = ipaddress.IPv4Address(peer_ip.strip())
    except Exception:
        return None

    eth_ifaces = get_active_ethernet_interfaces()
    for eth in eth_ifaces:
        try:
            net = ipaddress.IPv4Network(f"{eth['ip_address']}/{eth['netmask']}", strict=False)
            if addr in net:
                return eth
        except Exception:
            continue

    # Direct Ethernet cable connections commonly use link-local APIPA (169.254.x.x) on one side
    # even when the other PC has a static IP (e.g., 192.168.123.2). Accept it if Ethernet is up
    # and the IP does not belong to any non-Ethernet / Wi-Fi / virtual adapter.
    if peer_ip.strip().startswith("169.254.") and eth_ifaces and not is_ip_on_non_ethernet_subnet(peer_ip):
        return eth_ifaces[0]

    return None


def add_route_for_apipa_peer(peer_ip: str, iface_name: str) -> bool:
    """
    Attempts to add a session-only on-link route for 169.254.0.0/16 on the given Ethernet
    interface so a PC with a static IP can reach an APIPA peer over the cable.
    Runs silently without UAC prompts; returns True if the command succeeded.
    """
    if sys.platform != "win32" or not peer_ip.strip().startswith("169.254.") or not iface_name:
        return False
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            [
                "netsh", "interface", "ipv4", "add", "route",
                "169.254.0.0/16", iface_name, "nexthop=0.0.0.0", "store=active"
            ],
            capture_output=True,
            text=True,
            timeout=3,
            creationflags=creationflags,
        )
        return proc.returncode == 0
    except Exception:
        return False


def is_ip_on_wifi_subnet(peer_ip: str) -> bool:
    """Returns True if peer_ip belongs to any non-Ethernet/Wi-Fi adapter subnet (e.g. Wi-Fi LAN)."""
    try:
        addr = ipaddress.IPv4Address(peer_ip.strip())
    except Exception:
        return False

    for iface in get_network_interfaces():
        if iface["is_wifi"] and iface["is_up"]:
            if iface["ip_address"].startswith("169.254."):
                if str(addr) == iface["ip_address"]:
                    return True
                continue
            try:
                net = ipaddress.IPv4Network(f"{iface['ip_address']}/{iface['netmask']}", strict=False)
                if addr in net:
                    return True
            except Exception:
                continue
    return False


def is_ip_on_non_ethernet_subnet(peer_ip: str) -> bool:
    """
    Returns True if peer_ip falls inside ANY non-Ethernet interface subnet (Wi-Fi,
    Microsoft Wi-Fi Direct virtual adapters, Cellular, VPN/Virtual, or Loopback).
    """
    try:
        addr = ipaddress.IPv4Address(peer_ip.strip())
    except Exception:
        return True

    if addr.is_loopback:
        return True

    for iface in get_network_interfaces():
        if iface["is_ethernet"]:
            continue
        if not iface["is_up"] and not iface["is_wifi"]:
            continue
        ip_str = iface["ip_address"]
        if ip_str.startswith("169.254."):
            # Link-local APIPA 169.254.x.x can coexist on Ethernet; match only the virtual adapter's exact IP, never the /16 range.
            if iface["is_up"] and str(addr) == ip_str:
                return True
            continue
        try:
            net = ipaddress.IPv4Network(f"{ip_str}/{iface['netmask']}", strict=False)
            if addr in net:
                return True
        except Exception:
            continue
    return False


def get_ethernet_arp_neighbors(eth_ip: str) -> List[str]:
    """
    Reads dynamic/reachable IPv4 neighbor IPs directly from Windows ARP cache for a specific Ethernet IP.
    Helps discover APIPA (169.254.x.x) peers even when UDP broadcasts are dropped by a firewall.
    """
    if sys.platform != "win32" or not eth_ip or eth_ip == "Cable Unplugged":
        return []
    neighbors: List[str] = []
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            ["arp", "-a", "-N", eth_ip],
            capture_output=True,
            text=True,
            timeout=2.5,
            creationflags=creationflags,
        )
        for line in proc.stdout.splitlines():
            parts = line.strip().split()
            if len(parts) < 3:
                continue
            cand_ip, mac_or_type, entry_type = parts[0], parts[1], parts[2].lower()
            if entry_type != "dynamic":
                continue
            if cand_ip == eth_ip or cand_ip.endswith(".255") or cand_ip.startswith(("224.", "239.", "255.", "127.")):
                continue
            if is_ip_on_ethernet_subnet(cand_ip) and not is_ip_on_non_ethernet_subnet(cand_ip):
                neighbors.append(cand_ip)
    except Exception:
        pass
    return neighbors


def configure_ethernet_ipv4(mode: str = "dhcp", target_peer_ip: Optional[str] = None) -> Dict[str, Any]:
    """
    Reconfigures the physical Ethernet adapter on Windows for direct cable plug-and-play:
    - mode='dhcp': switches Ethernet to Automatic IP (Windows acquires 169.254.x.x or router DHCP).
    - mode='match_ip': assigns a non-conflicting static IP in target_peer_ip's /24 subnet.
    Runs netsh directly if already elevated, or invokes UAC elevation when needed.
    """
    if sys.platform != "win32":
        return {"status": "error", "message": "Automatic IP configuration is supported on Windows only."}

    ifaces = get_network_interfaces()
    eths = [i for i in ifaces if i["is_ethernet"] and not i["is_loopback"] and i["is_up"]]
    if not eths:
        eths = [i for i in ifaces if i["is_ethernet"] and not i["is_loopback"]]
    if not eths:
        return {"status": "error", "message": "No physical Ethernet adapter found on this PC."}

    iface_name = eths[0]["interface_name"]
    safe_iface = iface_name.replace('"', "")

    if mode == "match_ip" and target_peer_ip and not target_peer_ip.strip().startswith("169.254."):
        try:
            peer_addr = ipaddress.IPv4Address(target_peer_ip.strip())
            octets = str(peer_addr).split(".")
            last = int(octets[3])
            host = 250 if last != 250 else 251
            new_local_ip = f"{octets[0]}.{octets[1]}.{octets[2]}.{host}"
            netsh_cmd = f'netsh interface ipv4 set address name="{safe_iface}" static {new_local_ip} 255.255.255.0'
            action_desc = f"Configured '{iface_name}' to {new_local_ip}/24 to match peer {target_peer_ip}."
        except Exception as e:
            return {"status": "error", "message": f"Invalid target IP {target_peer_ip}: {e}"}
    else:
        netsh_cmd = f'netsh interface ipv4 set address name="{safe_iface}" source=dhcp'
        action_desc = f"Switched '{iface_name}' to Automatic IP (Plug & Play APIPA/DHCP)."

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    direct = subprocess.run(netsh_cmd, shell=True, capture_output=True, text=True, timeout=10, creationflags=creationflags)
    if direct.returncode != 0:
        import base64
        safe_ps_iface = safe_iface.replace("'", "''")
        if mode == "match_ip" and target_peer_ip and not target_peer_ip.strip().startswith("169.254."):
            inner_ps = f"netsh interface ipv4 set address name='{safe_ps_iface}' static {new_local_ip} 255.255.255.0; exit $LASTEXITCODE"
        else:
            inner_ps = f"netsh interface ipv4 set address name='{safe_ps_iface}' source=dhcp; exit $LASTEXITCODE"
        encoded_inner = base64.b64encode(inner_ps.encode("utf-16-le")).decode("ascii")
        launcher_ps = (
            "$p = Start-Process powershell.exe -Verb RunAs -PassThru -Wait -WindowStyle Hidden "
            f"-ArgumentList '-NoProfile','-WindowStyle','Hidden','-EncodedCommand','{encoded_inner}'; "
            "exit $p.ExitCode"
        )
        encoded_launcher = base64.b64encode(launcher_ps.encode("utf-16-le")).decode("ascii")
        elev = subprocess.run(
            ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-EncodedCommand", encoded_launcher],
            capture_output=True, text=True, timeout=45, creationflags=creationflags
        )
        if elev.returncode != 0:
            return {
                "status": "error",
                "message": "Administrator permission was cancelled or failed. Click 'Yes' when Windows asks to allow changes to your device."
            }

    # Allow Windows ~3s to transition link IP (e.g. APIPA 169.254.x.x assignment)
    time.sleep(3.0)
    updated = get_best_lan_ip()
    return {
        "status": "ok",
        "interface": iface_name,
        "message": action_desc,
        "best_lan": updated
    }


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
            "is_loopback": False,
            "dhcp_enabled": eth.get("dhcp_enabled")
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
        "is_loopback": True,
        "dhcp_enabled": None
    }
