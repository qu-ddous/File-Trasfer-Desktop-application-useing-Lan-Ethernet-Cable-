import pytest
import os
import tempfile
import asyncio
from app.protocol import sanitize_relative_path, calculate_sha256, encode_message
from app.network import get_network_interfaces, get_best_lan_ip
from app.database import init_db, load_settings, save_settings, upsert_device, get_devices

def test_sanitize_relative_path():
    assert sanitize_relative_path("folder/subfolder/file.txt") == "folder/subfolder/file.txt"
    assert sanitize_relative_path("../../secret.key") == "secret.key"
    assert sanitize_relative_path("C:\\Windows\\System32\\calc.exe") == "Windows/System32/calc.exe"
    assert sanitize_relative_path("/root/test.txt") == "root/test.txt"

def test_checksum_calculation():
    with tempfile.NamedTemporaryFile(delete=False) as tf:
        tf.write(b"LANShare secure test file data")
        tf_name = tf.name
    try:
        sha = calculate_sha256(tf_name)
        assert len(sha) == 64
        # Deterministic sha256 check
        import hashlib
        expected = hashlib.sha256(b"LANShare secure test file data").hexdigest()
        assert sha == expected
    finally:
        os.remove(tf_name)

def test_database_and_settings():
    init_db()
    cfg = load_settings()
    assert cfg.device_name
    assert cfg.device_id
    
    # Update device name
    cfg.device_name = "TestMachine123"
    save_settings(cfg)
    updated = load_settings()
    assert updated.device_name == "TestMachine123"

    # Upsert peer device
    upsert_device("peer-abc", "PeerLaptop", "192.168.1.50", 52521)
    devs = get_devices(online_device_ids=["peer-abc"])
    peer = next((d for d in devs if d["device_id"] == "peer-abc"), None)
    assert peer is not None
    assert peer["is_online"] is True
    assert peer["last_known_ip"] == "192.168.1.50"

    # Test permanent delete & block
    from app.database import delete_device, get_blocked_device_ids, unblock_device
    delete_device("peer-abc")
    blocked = get_blocked_device_ids()
    assert "peer-abc" in blocked
    devs_after = get_devices()
    assert not any(d["device_id"] == "peer-abc" for d in devs_after)

    # Test unblock
    unblock_device("peer-abc")
    assert "peer-abc" not in get_blocked_device_ids()

def test_network_detection():
    ifaces = get_network_interfaces()
    assert isinstance(ifaces, list)
    for iface in ifaces:
        if "*" in iface["interface_name"] or "wi-fi" in iface["interface_name"].lower():
            assert iface["is_ethernet"] is False
    best = get_best_lan_ip()
    assert "ip_address" in best
    assert "is_up" in best


def test_discovery_wifi_vs_ethernet_mismatch(monkeypatch):
    import json
    from app import discovery as disc_mod
    from app.discovery import DiscoveryEngine

    fake_eth = [{
        "interface_name": "Ethernet",
        "ip_address": "192.168.123.2",
        "netmask": "255.255.255.0",
        "broadcast": "192.168.123.255",
        "mac_address": "00-11-22-33-44-55",
        "is_up": True,
        "speed_mbps": 1000,
        "is_ethernet": True,
        "is_wifi": False,
        "is_loopback": False,
        "dhcp_enabled": False
    }]
    monkeypatch.setattr(disc_mod, "get_active_ethernet_interfaces", lambda: fake_eth)
    monkeypatch.setattr(disc_mod, "is_ip_on_non_ethernet_subnet", lambda ip: ip.startswith("10.10.28."))
    monkeypatch.setattr(disc_mod, "is_ip_on_ethernet_subnet", lambda ip: fake_eth[0] if ip.startswith("192.168.123.") else None)
    monkeypatch.setattr(DiscoveryEngine, "_send_via_ethernet", lambda *args, **kwargs: None)

    init_db()
    eng = DiscoveryEngine("local-id", "LocalPC", 52521, 52520)

    # 1. Wi-Fi beacon must be completely ignored (neither peer nor mismatch)
    eng._handle_datagram(
        json.dumps({"magic": "WIREDROP", "version": "1.0", "type": "BEACON", "device_id": "wifi-pc", "device_name": "WifiPC", "transfer_port": 52521}).encode(),
        ("10.10.28.81", 52520)
    )
    assert eng.get_online_peers() == []
    assert eng.get_mismatched_peers() == []

    # 2. Cable APIPA peer on different subnet (169.254.80.219 vs static 192.168.123.2) is tracked in mismatched_peers
    eng._handle_datagram(
        json.dumps({"magic": "WIREDROP", "version": "1.0", "type": "BEACON", "device_id": "cable-pc", "device_name": "CablePC", "transfer_port": 52521}).encode(),
        ("169.254.80.219", 52520)
    )
    assert eng.get_online_peers() == []
    mismatches = eng.get_mismatched_peers()
    assert len(mismatches) == 1
    assert mismatches[0]["ip_address"] == "169.254.80.219"


def test_configure_ethernet_encoded_command(monkeypatch):
    import base64
    import sys
    from app import network as net_mod

    if sys.platform != "win32":
        return

    calls = []
    class FakeResult:
        def __init__(self, rc):
            self.returncode = rc
            self.stdout = ""
            self.stderr = ""

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        # First call (non-elevated netsh) fails -> triggers Base64 -EncodedCommand launcher
        return FakeResult(1 if len(calls) == 1 else 0)

    monkeypatch.setattr(net_mod, "get_network_interfaces", lambda: [{
        "interface_name": "Ethernet 2",
        "ip_address": "192.168.123.2",
        "netmask": "255.255.255.0",
        "broadcast": "192.168.123.255",
        "mac_address": "00-11-22-33-44-55",
        "is_up": True,
        "speed_mbps": 1000,
        "is_ethernet": True,
        "is_wifi": False,
        "is_loopback": False,
        "dhcp_enabled": False
    }])
    monkeypatch.setattr(net_mod.subprocess, "run", fake_run)
    monkeypatch.setattr(net_mod.time, "sleep", lambda _: None)

    res = net_mod.configure_ethernet_ipv4("dhcp")
    assert res["status"] == "ok"
    assert len(calls) == 2
    launcher_args = calls[1]
    assert "-EncodedCommand" in launcher_args
    decoded_launcher = base64.b64decode(launcher_args[-1]).decode("utf-16-le")
    assert "Start-Process powershell.exe -Verb RunAs" in decoded_launcher


def test_apipa_peer_accepted_with_static_ethernet(monkeypatch):
    from app import network as net_mod

    fake_eth = [{
        "interface_name": "Ethernet",
        "ip_address": "192.168.123.2",
        "netmask": "255.255.255.0",
        "broadcast": "192.168.123.255",
        "mac_address": "00-11-22-33-44-55",
        "is_up": True,
        "speed_mbps": 1000,
        "is_ethernet": True,
        "is_wifi": False,
        "is_loopback": False,
        "dhcp_enabled": False
    }]
    monkeypatch.setattr(net_mod, "get_active_ethernet_interfaces", lambda: fake_eth)
    monkeypatch.setattr(net_mod, "is_ip_on_non_ethernet_subnet", lambda ip: ip.startswith("10.10.28."))

    assert net_mod.is_ip_on_ethernet_subnet("169.254.46.23") is not None
    assert net_mod.is_ip_on_ethernet_subnet("10.10.28.81") is None


def test_transfer_rate_limiter_and_probe_cooldown():
    from app.transfer import TransferEngine
    from app.discovery import DiscoveryEngine

    engine = TransferEngine("local-id", "LocalPC", 52521)
    assert engine._is_rate_limited("127.0.0.1") is False

    for _ in range(15):
        assert engine._is_rate_limited("169.254.46.23") is False
    # 16th rapid connection within 5s is rate-limited
    assert engine._is_rate_limited("169.254.46.23") is True

    disc = DiscoveryEngine("local-id", "LocalPC", 52521, 52520)
    import time
    disc._probe_cooldowns["169.254.46.23"] = time.time()
    # Should return immediately without probing due to 10s cooldown
    asyncio.run(disc._tcp_probe_peers(["169.254.46.23"]))
