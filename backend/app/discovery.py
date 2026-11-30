import asyncio
import json
import logging
import socket
import time
from typing import Dict, Any, Callable, List, Optional
from app.database import upsert_device
from app.network import (
    get_active_ethernet_interfaces,
    is_ip_on_ethernet_subnet,
)

logger = logging.getLogger(__name__)


class DiscoveryEngine:
    def __init__(
        self,
        device_id: str,
        device_name: str,
        transfer_port: int,
        discovery_port: int,
        on_device_discovered: Optional[Callable[[Dict[str, Any]], Any]] = None,
        on_device_lost: Optional[Callable[[str], Any]] = None,
    ):
        self.device_id = device_id
        self.device_name = device_name
        self.transfer_port = transfer_port
        self.discovery_port = discovery_port
        self.on_device_discovered = on_device_discovered
        self.on_device_lost = on_device_lost

        self.running = False
        self.known_peers: Dict[str, Dict[str, Any]] = {}  # device_id -> details
        self.blocked_device_ids: set = set()
        self._listener_task: Optional[asyncio.Task] = None
        self._beacon_task: Optional[asyncio.Task] = None
        self._cleanup_task: Optional[asyncio.Task] = None
        self._transport = None

    async def start(self):
        if self.running:
            return
        self.running = True
        try:
            from app.database import get_blocked_device_ids
            self.blocked_device_ids = set(get_blocked_device_ids())
        except Exception:
            pass
        logger.info(f"Starting Ethernet-only UDP Discovery on port {self.discovery_port}...")

        loop = asyncio.get_running_loop()

        # Setup UDP listener with SO_BROADCAST and SO_REUSEADDR
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            sock.bind(("", self.discovery_port))
        except Exception as e:
            logger.warning(f"Failed to bind UDP discovery port {self.discovery_port}: {e}. Retrying.")
            sock.bind(("0.0.0.0", self.discovery_port))
        sock.setblocking(False)

        class UDPProtocol(asyncio.DatagramProtocol):
            def __init__(proto_self, engine: 'DiscoveryEngine'):
                proto_self.engine = engine

            def datagram_received(proto_self, data: bytes, addr):
                proto_self.engine._handle_datagram(data, addr)

            def error_received(proto_self, exc):
                err_str = str(exc)
                if any(code in err_str for code in ("1231", "1232", "10051", "10065")):
                    logger.debug(f"UDP unrouted broadcast warning: {exc}")
                else:
                    logger.warning(f"UDP protocol notice: {exc}")

        transport, _ = await loop.create_datagram_endpoint(
            lambda: UDPProtocol(self),
            sock=sock
        )
        self._transport = transport

        self._beacon_task = asyncio.create_task(self._beacon_loop())
        self._cleanup_task = asyncio.create_task(self._cleanup_loop())

    async def stop(self):
        self.running = False
        if self._beacon_task:
            self._beacon_task.cancel()
        if self._cleanup_task:
            self._cleanup_task.cancel()
        if self._transport:
            self._transport.close()
        logger.info("UDP Discovery stopped.")

    def _send_via_ethernet(self, eth_ip: str, msg: bytes, target_ip: str):
        """Sends a UDP packet physically bound to a specific Ethernet adapter IP (zero Wi-Fi)."""
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.setblocking(False)
            sock.bind((eth_ip, 0))
            sock.sendto(msg, (target_ip, self.discovery_port))
        except (OSError, socket.error):
            pass
        finally:
            if sock:
                try:
                    sock.close()
                except Exception:
                    pass

    def _drop_peer_now(self, peer_id: str):
        if peer_id in self.known_peers:
            del self.known_peers[peer_id]
            if self.on_device_lost:
                try:
                    asyncio.create_task(self.on_device_lost(peer_id))
                except RuntimeError:
                    pass

    def _handle_datagram(self, data: bytes, addr):
        try:
            msg = json.loads(data.decode("utf-8"))
            if msg.get("magic") not in ("WIREDROP", "LANSHARE") or msg.get("version") != "1.0":
                return
            peer_id = msg.get("device_id")
            if not peer_id or peer_id == self.device_id or peer_id in self.blocked_device_ids:
                return

            ip = addr[0]

            # STRICT ETHERNET GUARD: Reject any packet coming over Wi-Fi, Virtual, or unplugged links!
            eth_iface = is_ip_on_ethernet_subnet(ip)
            if not eth_iface:
                logger.debug(f"Ignored non-Ethernet / Wi-Fi discovery packet from {ip}")
                return

            # Reject packets claiming to come from our own local Ethernet IP
            if ip == eth_iface["ip_address"]:
                return

            peer_data = {
                "device_id": peer_id,
                "device_name": msg.get("device_name", "Unknown"),
                "ip_address": ip,
                "transfer_port": msg.get("transfer_port", self.transfer_port),
                "os": msg.get("os", "Windows"),
                "last_seen": time.time()
            }

            old_peer = self.known_peers.get(peer_id)
            is_new = old_peer is None
            name_changed = (old_peer is not None and old_peer.get("device_name") != peer_data["device_name"])
            self.known_peers[peer_id] = peer_data

            upsert_device(peer_id, peer_data["device_name"], ip, peer_data["transfer_port"])

            if (is_new or name_changed) and self.on_device_discovered:
                asyncio.create_task(self.on_device_discovered(peer_data))

            # Reply with PONG bound directly to the matching physical Ethernet adapter
            msg_type = msg.get("type")
            if msg_type in ("PING", "BEACON"):
                pong = json.dumps({
                    "magic": "WIREDROP",
                    "version": "1.0",
                    "type": "PONG",
                    "device_id": self.device_id,
                    "device_name": self.device_name,
                    "transfer_port": self.transfer_port,
                    "os": "Windows",
                    "timestamp": time.time()
                }).encode("utf-8")
                self._send_via_ethernet(eth_iface["ip_address"], pong, ip)

        except Exception as e:
            logger.debug(f"Error handling discovery datagram from {addr}: {e}")

    async def _beacon_loop(self):
        from app.database import get_devices
        while self.running:
            try:
                eth_ifaces = get_active_ethernet_interfaces()

                # If NO physical Ethernet cable is connected, drop any lingering peers immediately!
                if not eth_ifaces:
                    for pid in list(self.known_peers.keys()):
                        self._drop_peer_now(pid)
                    await asyncio.sleep(1.5)
                    continue

                # Also drop any known peer whose IP no longer belongs to an active Ethernet subnet
                for pid, info in list(self.known_peers.items()):
                    if not is_ip_on_ethernet_subnet(info.get("ip_address", "")):
                        self._drop_peer_now(pid)

                local_ips = {i["ip_address"] for i in eth_ifaces}

                msg = json.dumps({
                    "magic": "WIREDROP",
                    "version": "1.0",
                    "type": "BEACON",
                    "device_id": self.device_id,
                    "device_name": self.device_name,
                    "transfer_port": self.transfer_port,
                    "os": "Windows",
                    "timestamp": time.time()
                }).encode("utf-8")

                # Force-bind UDP broadcast out of each physical Ethernet adapter (zero Wi-Fi)
                for eth in eth_ifaces:
                    eth_ip = eth["ip_address"]
                    parts = eth_ip.split(".")
                    targets = {"255.255.255.255"}
                    if eth.get("broadcast"):
                        targets.add(eth["broadcast"])
                    if len(parts) == 4:
                        targets.add(f"{parts[0]}.{parts[1]}.{parts[2]}.255")
                        if eth_ip.startswith("169.254."):
                            targets.add("169.254.255.255")

                    for t in targets:
                        self._send_via_ethernet(eth_ip, msg, t)

                # Unicast ONLY to saved peers that actually fall inside an active Ethernet subnet
                ethernet_saved_ips = []
                try:
                    saved_devices = get_devices()
                    for d in saved_devices:
                        target_ip = d.get("last_known_ip", "")
                        if not target_ip or target_ip in local_ips:
                            continue
                        eth_match = is_ip_on_ethernet_subnet(target_ip)
                        if eth_match:
                            ethernet_saved_ips.append(target_ip)
                            self._send_via_ethernet(eth_match["ip_address"], msg, target_ip)
                except Exception:
                    pass

                # Fast TCP Ping probe on Ethernet subnet (.1-.5) & Ethernet saved IPs if no peers online yet
                if not self.known_peers and eth_ifaces:
                    probe_targets = set(ethernet_saved_ips)
                    for eth in eth_ifaces:
                        parts = eth["ip_address"].split(".")
                        if len(parts) == 4 and not eth["ip_address"].startswith("169.254."):
                            prefix = f"{parts[0]}.{parts[1]}.{parts[2]}"
                            for host_num in range(1, 6):
                                candidate = f"{prefix}.{host_num}"
                                if candidate not in local_ips:
                                    probe_targets.add(candidate)
                    if probe_targets:
                        asyncio.create_task(self._tcp_probe_peers(list(probe_targets)))
            except Exception as e:
                logger.debug(f"Error in beacon loop: {e}")

            await asyncio.sleep(1.5)

    async def _tcp_probe_peers(self, target_ips: List[str]):
        """Fast fallback TCP PING probe on Ethernet-only IPs when Windows Firewall drops UDP broadcast."""
        from app.protocol import encode_message, read_message

        async def probe_one(ip: str):
            eth_match = is_ip_on_ethernet_subnet(ip)
            if not eth_match or ip == eth_match["ip_address"]:
                return
            writer = None
            try:
                # local_addr binds the TCP connection strictly to the Ethernet IP so it cannot route over Wi-Fi
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(
                        ip,
                        self.transfer_port,
                        local_addr=(eth_match["ip_address"], 0)
                    ),
                    timeout=0.5
                )
                writer.write(encode_message({"type": "PING"}))
                await writer.drain()
                pong = await asyncio.wait_for(read_message(reader), timeout=0.6)
                peer_id = pong.get("device_id")
                if not peer_id or peer_id == self.device_id or peer_id in self.blocked_device_ids:
                    return
                peer_data = {
                    "device_id": peer_id,
                    "device_name": pong.get("device_name", f"PC ({ip})"),
                    "ip_address": ip,
                    "transfer_port": self.transfer_port,
                    "os": "Windows",
                    "last_seen": time.time()
                }
                is_new = peer_id not in self.known_peers
                self.known_peers[peer_id] = peer_data
                upsert_device(peer_id, peer_data["device_name"], ip, self.transfer_port)
                if is_new and self.on_device_discovered:
                    asyncio.create_task(self.on_device_discovered(peer_data))
            except Exception:
                pass
            finally:
                if writer:
                    try:
                        writer.close()
                    except Exception:
                        pass

        await asyncio.gather(*(probe_one(ip) for ip in target_ips), return_exceptions=True)

    async def _cleanup_loop(self):
        while self.running:
            now = time.time()
            timeout = 6.0  # Mark offline quickly within 6s if cable unplugged or peer closed
            for peer_id, info in list(self.known_peers.items()):
                if now - info["last_seen"] > timeout or not is_ip_on_ethernet_subnet(info.get("ip_address", "")):
                    self._drop_peer_now(peer_id)

            await asyncio.sleep(2.0)

    def get_online_peers(self) -> List[Dict[str, Any]]:
        return list(self.known_peers.values())

    def remove_peer(self, device_id: str):
        self.blocked_device_ids.add(device_id)
        self.known_peers.pop(device_id, None)
        for pid, pdata in list(self.known_peers.items()):
            if pid == device_id or pdata.get("device_id") == device_id:
                self.known_peers.pop(pid, None)

    def unblock_peer(self, device_id: str):
        self.blocked_device_ids.discard(device_id)

    async def broadcast_beacon_once(self):
        """Immediately transmits a beacon packet out of physical Ethernet adapters only."""
        if not self.running:
            return
        try:
            eth_ifaces = get_active_ethernet_interfaces()
            if not eth_ifaces:
                return
            msg = json.dumps({
                "magic": "WIREDROP",
                "version": "1.0",
                "type": "BEACON",
                "device_id": self.device_id,
                "device_name": self.device_name,
                "transfer_port": self.transfer_port,
                "os": "Windows",
                "timestamp": time.time()
            }).encode("utf-8")

            for eth in eth_ifaces:
                eth_ip = eth["ip_address"]
                parts = eth_ip.split(".")
                targets = {"255.255.255.255"}
                if eth.get("broadcast"):
                    targets.add(eth["broadcast"])
                if len(parts) == 4:
                    targets.add(f"{parts[0]}.{parts[1]}.{parts[2]}.255")
                    if eth_ip.startswith("169.254."):
                        targets.add("169.254.255.255")
                for t in targets:
                    self._send_via_ethernet(eth_ip, msg, t)

            logger.info(f"Broadcasted updated Ethernet beacon: '{self.device_name}'")
        except Exception as e:
            logger.warning(f"Error broadcasting immediate beacon: {e}")

    async def add_manual_peer(self, ip: str, port: int) -> Dict[str, Any]:
        """
        Manually connects or pings a peer strictly over an active Ethernet adapter.
        Rejects Wi-Fi / unreachable IPs when no matching Ethernet link exists.
        """
        from app.database import get_devices, upsert_device
        from app.protocol import encode_message, read_message
        ip = ip.strip()

        eth_match = is_ip_on_ethernet_subnet(ip)
        if not eth_match:
            return {
                "status": "error",
                "target": ip,
                "online": False,
                "message": f"IP {ip} is not on an active Ethernet cable subnet. Connect the Ethernet cable and ensure both PCs share the same subnet (e.g. 169.254.x.x or 192.168.123.x)."
            }

        existing_devices = get_devices()
        existing = next((d for d in existing_devices if d.get("last_known_ip") == ip), None)

        peer_id = existing["device_id"] if existing else f"peer-{ip.replace('.', '-')}"
        peer_name = existing["device_name"] if existing else f"LAN PC ({ip})"
        transfer_port = existing["transfer_port"] if existing else self.transfer_port

        # Send direct UDP PING bound to Ethernet
        msg = json.dumps({
            "magic": "WIREDROP",
            "version": "1.0",
            "type": "PING",
            "device_id": self.device_id,
            "device_name": self.device_name,
            "transfer_port": self.transfer_port,
            "os": "Windows"
        }).encode("utf-8")
        self._send_via_ethernet(eth_match["ip_address"], msg, ip)

        # Active TCP socket check bound to the Ethernet adapter IP
        tcp_online = False
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(ip, transfer_port, local_addr=(eth_match["ip_address"], 0)),
                timeout=3.0
            )
            writer.write(encode_message({"type": "PING"}))
            await writer.drain()
            pong = await asyncio.wait_for(read_message(reader), timeout=2.0)
            if pong.get("device_id"):
                peer_id = pong["device_id"]
                peer_name = pong.get("device_name", peer_name)
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
            tcp_online = True
        except Exception as e:
            logger.debug(f"Manual peer TCP ping to {ip}:{transfer_port} did not connect yet: {e}")

        upsert_device(peer_id, peer_name, ip, transfer_port)
        if tcp_online:
            self.known_peers[peer_id] = {
                "device_id": peer_id,
                "device_name": peer_name,
                "ip_address": ip,
                "transfer_port": transfer_port,
                "os": "Windows",
                "last_seen": time.time()
            }
            if self.on_device_discovered:
                asyncio.create_task(self.on_device_discovered(self.known_peers[peer_id]))

        return {
            "status": "connected" if tcp_online else "saved",
            "target": ip,
            "device_id": peer_id,
            "device_name": peer_name,
            "online": tcp_online,
            "message": f"Connected via Ethernet to {peer_name}!" if tcp_online else f"Saved {ip}. Waiting for peer on Ethernet."
        }
