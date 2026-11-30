import asyncio
import logging
import os
import sys
from typing import List, Dict, Any, Optional
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Depends, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from fastapi.responses import FileResponse, HTMLResponse

from app.config import (
    APP_NAME,
    DATA_DIR,
    DEFAULT_API_PORT,
    DEFAULT_DISCOVERY_PORT,
    DEFAULT_TRANSFER_PORT,
    AppSettings
)
from app.database import (
    init_db,
    load_settings,
    save_settings,
    get_devices,
    update_device_pairing,
    get_transfers_history,
    get_transfer_details,
    clear_history
)
from app.network import get_network_interfaces, get_best_lan_ip, configure_ethernet_ipv4
from app.discovery import DiscoveryEngine
from app.transfer import TransferEngine

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("WireDropAPI")

import collections
import time

class RingLogHandler(logging.Handler):
    def __init__(self, capacity=1000):
        super().__init__()
        self.logs = collections.deque(maxlen=capacity)

    def emit(self, record):
        try:
            msg = self.format(record)
            entry = {
                "id": str(time.time_ns()),
                "time": time.strftime("%H:%M:%S", time.localtime(record.created)),
                "level": record.levelname,
                "logger": record.name,
                "message": msg
            }
            self.logs.append(entry)
            try:
                loop = asyncio.get_running_loop()
                if loop and loop.is_running():
                    loop.create_task(broadcast_ws_event({"event": "log", "data": entry}))
            except RuntimeError:
                pass
        except Exception:
            pass

ring_log_handler = RingLogHandler()
ring_log_handler.setFormatter(logging.Formatter("%(message)s"))
logging.getLogger().addHandler(ring_log_handler)

# Global instances
discovery_engine: Optional[DiscoveryEngine] = None
transfer_engine: Optional[TransferEngine] = None
connected_websockets: List[WebSocket] = []

async def broadcast_ws_event(event_dict: Dict[str, Any]):
    """Broadcasts real-time events to all connected UI clients."""
    disconnected = []
    for ws in connected_websockets:
        try:
            await ws.send_json(event_dict)
        except Exception:
            disconnected.append(ws)
    for ws in disconnected:
        if ws in connected_websockets:
            connected_websockets.remove(ws)

@asynccontextmanager
async def lifespan(app: FastAPI):
    global discovery_engine, transfer_engine
    init_db()
    settings = load_settings()

    # Purge any stale peers cached over Wi-Fi so only physical Ethernet peers remain
    try:
        from app.network import is_ip_on_wifi_subnet
        from app.database import delete_device as _purge_dev
        for cached_dev in get_devices():
            if is_ip_on_wifi_subnet(cached_dev.get("last_known_ip", "")):
                logger.info(f"Purging stale Wi-Fi cached peer: {cached_dev.get('device_name')} ({cached_dev.get('last_known_ip')})")
                _purge_dev(cached_dev["device_id"])
    except Exception as pe:
        logger.debug(f"Startup Wi-Fi cache check note: {pe}")

    logger.info(f"Initializing {APP_NAME} for device: {settings.device_name} ({settings.device_id})")

    # Start Transfer Engine
    transfer_engine = TransferEngine(
        device_id=settings.device_id,
        device_name=settings.device_name,
        port=settings.transfer_port,
        broadcast_event_cb=broadcast_ws_event
    )
    await transfer_engine.start()

    # Start Discovery Engine
    async def on_device_found(dev: Dict[str, Any]):
        await broadcast_ws_event({"event": "device_discovered", "data": dev})

    async def on_device_lost(dev_id: str):
        await broadcast_ws_event({"event": "device_lost", "data": {"device_id": dev_id}})

    discovery_engine = DiscoveryEngine(
        device_id=settings.device_id,
        device_name=settings.device_name,
        transfer_port=settings.transfer_port,
        discovery_port=settings.discovery_port,
        on_device_discovered=on_device_found,
        on_device_lost=on_device_lost
    )
    await discovery_engine.start()

    # Self-healing Windows Defender Firewall check on startup
    def auto_configure_firewall():
        if sys.platform != "win32":
            return
        try:
            import subprocess
            cmds = [
                'netsh advfirewall firewall add rule name="WireDrop Transfer TCP 52521" dir=in action=allow protocol=TCP localport=52521 profile=any',
                'netsh advfirewall firewall add rule name="WireDrop Discovery UDP 52520" dir=in action=allow protocol=UDP localport=52520 profile=any',
                'netsh advfirewall firewall add rule name="WireDrop Web Share TCP 52522" dir=in action=allow protocol=TCP localport=52522 profile=any'
            ]
            for c in cmds:
                subprocess.run(c, shell=True, capture_output=True, timeout=3)
            logger.info("Windows Defender Firewall rules verified for ports 52520, 52521, 52522.")
        except Exception as fe:
            logger.debug(f"Auto-firewall registration note: {fe}")

    asyncio.create_task(asyncio.to_thread(auto_configure_firewall))

    yield

    # Teardown
    if discovery_engine:
        await discovery_engine.stop()
    if transfer_engine:
        await transfer_engine.stop()

app = FastAPI(title=APP_NAME, lifespan=lifespan)

# Allow local frontend requests (Electron renderer & localhost dev)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ----------------- Models -----------------
class SendRequest(BaseModel):
    peer_ip: str
    peer_port: int
    peer_id: str
    peer_name: str
    file_paths: List[str]

class AcceptRequest(BaseModel):
    save_path: Optional[str] = None

class ConnectManualRequest(BaseModel):
    ip: str
    port: Optional[int] = DEFAULT_DISCOVERY_PORT

class PairRequest(BaseModel):
    device_id: str
    action: str  # 'pair', 'unpair', 'trust'

class DiagnosticPingRequest(BaseModel):
    ip: str
    port: Optional[int] = DEFAULT_TRANSFER_PORT

class ConfigureEthernetRequest(BaseModel):
    mode: str = "dhcp"
    target_ip: Optional[str] = None

# ----------------- Endpoints -----------------

@app.get("/api/logs")
async def get_logs():
    return {"logs": list(ring_log_handler.logs)}

@app.post("/api/logs/clear")
async def clear_logs():
    ring_log_handler.logs.clear()
    return {"status": "ok"}

@app.post("/api/diagnostics/ping")
async def diagnostic_ping(req: DiagnosticPingRequest):
    t0 = time.time()
    ip = req.ip.strip()
    port = req.port or DEFAULT_TRANSFER_PORT
    logger.info(f"Running diagnostic ping to {ip}:{port}...")
    try:
        connect_task = asyncio.open_connection(ip, port)
        reader, writer = await asyncio.wait_for(connect_task, timeout=3.0)
        from app.protocol import encode_message, read_message
        writer.write(encode_message({"type": "PING"}))
        await writer.drain()
        pong = await asyncio.wait_for(read_message(reader), timeout=2.0)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        rtt = int((time.time() - t0) * 1000)
        logger.info(f"Diagnostic ping to {ip}:{port} SUCCESS: {pong} ({rtt}ms)")
        peer_id = pong.get("device_id")
        peer_name = pong.get("device_name", "WireDrop Peer")
        if peer_id and discovery_engine and peer_id != discovery_engine.device_id:
            from app.network import is_ip_on_ethernet_subnet
            if is_ip_on_ethernet_subnet(ip):
                peer_data = {
                    "device_id": peer_id,
                    "device_name": peer_name,
                    "ip_address": ip,
                    "transfer_port": port,
                    "os": "Windows",
                    "last_seen": time.time(),
                }
                is_new = peer_id not in discovery_engine.known_peers
                discovery_engine.known_peers[peer_id] = peer_data
                upsert_device(peer_id, peer_name, ip, port)
                if is_new and discovery_engine.on_device_discovered:
                    asyncio.create_task(discovery_engine.on_device_discovered(peer_data))
        return {
            "success": True,
            "ip": ip,
            "port": port,
            "rtt_ms": rtt,
            "device_id": peer_id or "peer",
            "device_name": peer_name,
            "message": f"Connected! Peer '{peer_name}' answered on port {port} in {rtt}ms."
        }
    except asyncio.TimeoutError:
        logger.warning(f"Diagnostic ping to {ip}:{port} timed out")
        return {
            "success": False,
            "ip": ip,
            "port": port,
            "error": "Timeout",
            "message": f"Connection timed out to {ip}:{port}. Check if WireDrop is open on the target PC and Windows Firewall allows incoming connections on port {port}."
        }
    except Exception as e:
        logger.warning(f"Diagnostic ping to {ip}:{port} failed: {e}")
        return {
            "success": False,
            "ip": ip,
            "port": port,
            "error": str(e),
            "message": f"Cannot connect to {ip}:{port} ({e}). Ensure Ethernet cable is connected and both computers are on the same subnet (e.g. 192.168.x.x or 169.254.x.x)."
        }

# ----------------- Endpoints -----------------

@app.get("/api/health")
async def health_check():
    return {
        "status": "ok",
        "app": APP_NAME,
        "discovery_running": discovery_engine.running if discovery_engine else False,
        "transfer_listening": transfer_engine.server is not None if transfer_engine else False
    }

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    connected_websockets.append(websocket)
    try:
        while True:
            # Keep-alive receive
            data = await websocket.receive_text()
    except WebSocketDisconnect:
        if websocket in connected_websockets:
            connected_websockets.remove(websocket)

@app.get("/api/network/interfaces")
async def list_interfaces():
    return {
        "interfaces": get_network_interfaces(),
        "best_lan": get_best_lan_ip()
    }

@app.get("/api/network/status")
async def network_status():
    best = get_best_lan_ip()
    online_peers = discovery_engine.get_online_peers() if discovery_engine else []
    mismatched_peers = discovery_engine.get_mismatched_peers() if discovery_engine else []
    active_count = len(transfer_engine.active_transfers) if transfer_engine else 0
    return {
        "is_connected": best["is_up"] if best else False,
        "active_interface": best["interface_name"] if best else "None",
        "local_ip": best["ip_address"] if best else "127.0.0.1",
        "is_ethernet": best["is_ethernet"] if best else False,
        "speed_mbps": best["speed_mbps"] if best else 0,
        "dhcp_enabled": best.get("dhcp_enabled") if best else None,
        "discovered_devices_count": len(online_peers),
        "mismatched_peers": mismatched_peers,
        "active_transfers_count": active_count
    }

@app.post("/api/network/configure-ethernet")
async def configure_ethernet(req: ConfigureEthernetRequest):
    res = await asyncio.to_thread(configure_ethernet_ipv4, req.mode, req.target_ip)
    if discovery_engine and res.get("status") == "ok":
        discovery_engine.mismatched_peers.clear()
        await discovery_engine.broadcast_beacon_once()
    return res

@app.get("/api/devices")
async def list_devices():
    online_ids = [p["device_id"] for p in discovery_engine.get_online_peers()] if discovery_engine else []
    return {
        "devices": get_devices(online_ids),
        "online_peers": discovery_engine.get_online_peers() if discovery_engine else []
    }

@app.post("/api/devices/connect")
async def connect_manual_device(req: ConnectManualRequest):
    if not discovery_engine:
        raise HTTPException(status_code=500, detail="Discovery engine not ready")
    res = await discovery_engine.add_manual_peer(req.ip, req.port or DEFAULT_DISCOVERY_PORT)
    return {"status": "success", "result": res}

@app.delete("/api/devices")
async def clear_all_saved_devices():
    from app.database import clear_all_devices
    if discovery_engine:
        discovery_engine.known_peers.clear()
        discovery_engine.blocked_device_ids.clear()
    clear_all_devices()
    await broadcast_ws_event({"event": "devices_cleared", "data": {}})
    return {"status": "success", "message": "All devices purged."}

@app.delete("/api/devices/{device_id}")
async def remove_device(device_id: str):
    if discovery_engine:
        discovery_engine.remove_peer(device_id)
    delete_device(device_id)
    await broadcast_ws_event({"event": "device_lost", "data": {"device_id": device_id}})
    return {"status": "success", "device_id": device_id}

@app.post("/api/devices/pair")
async def pair_device(req: PairRequest):
    if req.action == "trust":
        update_device_pairing(req.device_id, "trusted")
    elif req.action == "pair":
        update_device_pairing(req.device_id, "paired")
    elif req.action == "unpair":
        update_device_pairing(req.device_id, "unpaired")
    else:
        raise HTTPException(status_code=400, detail="Invalid action")
    return {"status": "success", "device_id": req.device_id, "paired_status": req.action}

@app.post("/api/transfers/send")
async def send_files(req: SendRequest):
    if not transfer_engine:
        raise HTTPException(status_code=500, detail="Transfer engine not ready")
    if not req.file_paths:
        raise HTTPException(status_code=400, detail="No files or folders selected")
    for p in req.file_paths:
        if not os.path.exists(p):
            raise HTTPException(status_code=404, detail=f"Path not found: {p}")
            
    transfer_id = await transfer_engine.start_send_transfer(
        peer_ip=req.peer_ip,
        peer_port=req.peer_port,
        peer_id=req.peer_id,
        peer_name=req.peer_name,
        file_paths=req.file_paths
    )
    return {"status": "started", "transfer_id": transfer_id}

@app.get("/api/transfers")
async def list_active_transfers():
    if not transfer_engine:
        return {"active": []}
    res = []
    for tid, s in transfer_engine.active_transfers.items():
        res.append({
            "transfer_id": tid,
            "direction": s.direction,
            "peer_id": s.peer_id,
            "peer_name": s.peer_name,
            "total_bytes": s.total_bytes,
            "transferred_bytes": s.transferred_bytes,
            "current_speed": s.current_speed,
            "current_item": s.current_item,
            "save_path": s.save_path,
            "status": s.status,
            "items_count": len(s.items)
        })
    return {"active": res}

@app.get("/api/transfers/incoming")
async def get_pending_incoming_transfers():
    if not transfer_engine:
        return {"pending": []}
    return {"pending": list(transfer_engine.pending_requests_data.values())}

@app.get("/api/transfers/{transfer_id}")
async def get_transfer(transfer_id: str):
    details = get_transfer_details(transfer_id)
    if not details:
        raise HTTPException(status_code=404, detail="Transfer not found")
    return details

@app.post("/api/transfers/{transfer_id}/accept")
async def accept_incoming(transfer_id: str, req: AcceptRequest):
    if not transfer_engine:
        raise HTTPException(status_code=500, detail="Transfer engine not ready")
    transfer_engine.accept_transfer(transfer_id, req.save_path)
    return {"status": "accepted", "transfer_id": transfer_id}

@app.post("/api/transfers/{transfer_id}/reject")
async def reject_incoming(transfer_id: str):
    if not transfer_engine:
        raise HTTPException(status_code=500, detail="Transfer engine not ready")
    transfer_engine.reject_transfer(transfer_id)
    return {"status": "rejected", "transfer_id": transfer_id}

@app.post("/api/transfers/{transfer_id}/cancel")
async def cancel_transfer(transfer_id: str):
    if not transfer_engine:
        raise HTTPException(status_code=500, detail="Transfer engine not ready")
    transfer_engine.cancel_transfer(transfer_id)
    return {"status": "cancelled", "transfer_id": transfer_id}

@app.get("/api/history")
async def get_history(limit: int = 50):
    return {"history": get_transfers_history(limit)}

@app.delete("/api/history")
async def clear_transfers_history():
    clear_history()
    return {"status": "history_cleared"}

@app.get("/api/settings")
async def read_settings():
    return load_settings()

@app.put("/api/settings")
async def update_settings(cfg: AppSettings):
    save_settings(cfg)
    if discovery_engine:
        discovery_engine.device_name = cfg.device_name
        asyncio.create_task(discovery_engine.broadcast_beacon_once())
    if transfer_engine:
        transfer_engine.device_name = cfg.device_name
    logger.info(f"Updated settings: local device name is now '{cfg.device_name}'")
    return {"status": "saved", "settings": cfg}

# ----------------- Quick Share App Installer Over LAN -----------------

def get_installed_app_dir() -> Optional[str]:
    """Finds the root directory of the running WireDrop Electron app (containing WireDrop.exe & resources/)."""
    candidates = [
        os.path.abspath(os.path.join(os.path.dirname(sys.executable), "..", "..")), # Programs\WireDrop\resources\backend\run.exe -> Programs\WireDrop
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "release", "win-unpacked")),
        os.path.abspath(os.path.join(os.getcwd(), "release", "win-unpacked")),
        os.path.abspath(os.getcwd()),
    ]
    for d in candidates:
        if os.path.isfile(os.path.join(d, "WireDrop.exe")) and os.path.isdir(os.path.join(d, "resources")):
            return d
    return None

def get_bundle_paths():
    """Dynamically finds the local WireDrop Installer (.exe) and ZIP distribution package."""
    home = os.path.expanduser("~")
    search_dirs = [
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "release")),
        os.path.abspath(os.path.join(os.getcwd(), "release")),
        os.path.abspath(os.path.join(sys.executable, "..", "..", "release")),
        os.path.abspath(os.path.join(sys.executable, "..", "..", "..", "release")),
        os.path.join(home, "Downloads"),
        os.path.join(home, "Desktop"),
        DATA_DIR,
    ]

    zip_path = None
    exe_path = None

    preferred_exes = [
        "WireDrop Setup 1.0.0.exe",
        "LANShare Setup 1.0.0.exe",
    ]
    preferred_zips = [
        "WireDrop-Windows-x64.zip",
        "WireDrop-Portable.zip",
        "LANShare-Windows-x64.zip",
    ]

    for d in search_dirs:
        if not os.path.isdir(d):
            continue
        for name in preferred_exes:
            candidate = os.path.join(d, name)
            if os.path.exists(candidate) and not exe_path:
                exe_path = candidate
                break
        for name in preferred_zips:
            candidate = os.path.join(d, name)
            if os.path.exists(candidate) and not zip_path:
                zip_path = candidate
                break

    for d in search_dirs:
        if not os.path.isdir(d):
            continue
        try:
            for item in os.listdir(d):
                full_p = os.path.join(d, item)
                if not os.path.isfile(full_p):
                    continue
                lower = item.lower()
                if not exe_path and lower.endswith(".exe") and ("wiredrop" in lower and "setup" in lower):
                    exe_path = full_p
                if not zip_path and lower.endswith(".zip") and ("wiredrop" in lower or "lanshare" in lower):
                    zip_path = full_p
        except Exception:
            pass

    return zip_path, exe_path

def build_or_get_portable_zip() -> Optional[str]:
    """Returns an existing ZIP or packages the currently installed WireDrop app into a portable ZIP."""
    zip_path, _ = get_bundle_paths()
    if zip_path and os.path.exists(zip_path):
        return zip_path

    app_dir = get_installed_app_dir()
    if not app_dir:
        return None

    target_zip = os.path.join(DATA_DIR, "WireDrop-Portable.zip")
    # Rebuild if missing or older than WireDrop.exe / app.asar
    asar_path = os.path.join(app_dir, "resources", "app.asar")
    ref_mtime = max(
        os.path.getmtime(os.path.join(app_dir, "WireDrop.exe")),
        os.path.getmtime(asar_path) if os.path.exists(asar_path) else 0,
    )
    if os.path.exists(target_zip) and os.path.getmtime(target_zip) >= ref_mtime:
        return target_zip

    import zipfile
    tmp_zip = target_zip + ".tmp"
    logger.info(f"Creating portable WireDrop package from {app_dir}...")
    try:
        with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
            for root, _, files in os.walk(app_dir):
                for file in files:
                    if file.lower().startswith("uninstall"):
                        continue
                    full_path = os.path.join(root, file)
                    rel_path = os.path.relpath(full_path, app_dir)
                    zf.write(full_path, os.path.join("WireDrop", rel_path))
        if os.path.exists(target_zip):
            os.remove(target_zip)
        os.rename(tmp_zip, target_zip)
        logger.info(f"Portable WireDrop package ready: {target_zip}")
        return target_zip
    except Exception as e:
        logger.error(f"Failed to create portable ZIP: {e}")
        if os.path.exists(tmp_zip):
            try:
                os.remove(tmp_zip)
            except Exception:
                pass
        return None

def check_firewall_ports_open() -> Dict[str, bool]:
    """Checks Windows Defender Firewall inbound rules for WireDrop ports (no admin needed)."""
    result = {"port_52520": False, "port_52521": False, "port_52522": False, "all_open": False}
    if sys.platform != "win32":
        return {"port_52520": True, "port_52521": True, "port_52522": True, "all_open": True}
    try:
        import subprocess
        out = subprocess.run(
            ["netsh", "advfirewall", "firewall", "show", "rule", "name=all"],
            capture_output=True, text=True, timeout=4
        ).stdout
        lower_out = out.lower()
        result["port_52520"] = "52520" in lower_out or "wiredrop discovery" in lower_out
        result["port_52521"] = "52521" in lower_out or "wiredrop transfer" in lower_out
        result["port_52522"] = "52522" in lower_out or "wiredrop web share" in lower_out or "wiredrop api" in lower_out or "wiredrop all" in lower_out
        result["all_open"] = result["port_52520"] and result["port_52521"] and result["port_52522"]
    except Exception as e:
        logger.debug(f"Firewall status check note: {e}")
    return result

@app.get("/api/system/firewall/status")
async def get_firewall_status():
    return await asyncio.to_thread(check_firewall_ports_open)

@app.get("/api/share/info")
async def get_share_app_info():
    best = get_best_lan_ip()
    ip = best["ip_address"] if best else "127.0.0.1"
    ip_valid = bool(ip and ip != "127.0.0.1" and "Unplugged" not in ip)
    ifaces = get_network_interfaces()
    all_ips = [
        i["ip_address"] for i in ifaces
        if i["is_up"] and not i["is_loopback"] and not i["ip_address"].startswith("127.") and "Unplugged" not in i["ip_address"]
    ]
    zip_path, exe_path = get_bundle_paths()
    can_self_zip = get_installed_app_dir() is not None
    fw = await asyncio.to_thread(check_firewall_ports_open)
    return {
        "share_url": f"http://{ip}:52522/download" if ip_valid else "http://127.0.0.1:52522/download",
        "ip_valid": ip_valid,
        "all_ips": list(dict.fromkeys(all_ips)),
        "has_zip": (zip_path is not None) or can_self_zip,
        "has_exe": exe_path is not None,
        "exe_name": os.path.basename(exe_path) if exe_path else None,
        "zip_name": os.path.basename(zip_path) if zip_path else ("WireDrop-Portable.zip" if can_self_zip else None),
        "ip": ip,
        "port": 52522,
        "firewall_open": fw["port_52522"],
        "firewall_all_open": fw["all_open"],
    }

@app.get("/download", response_class=HTMLResponse)
async def web_download_landing():
    best = get_best_lan_ip()
    ip = best["ip_address"] if best else "127.0.0.1"
    zip_path, exe_path = get_bundle_paths()
    has_exe = exe_path is not None
    has_zip = (zip_path is not None) or (get_installed_app_dir() is not None)
    
    buttons_html = ""
    if has_exe:
        buttons_html += '<a href="/download/exe" class="btn btn-primary">⬇ Download WireDrop Setup (.exe)</a>'
    if has_zip:
        btn_class = "btn btn-secondary" if has_exe else "btn btn-primary"
        buttons_html += f'<a href="/download/zip" class="{btn_class}">📦 Download Portable WireDrop (.zip)</a>'
    if not buttons_html:
        buttons_html = '<p style="color:#F87171;font-weight:700;">No WireDrop package found on host machine.</p>'

    step1 = "Click <strong>Download WireDrop Setup</strong> above." if has_exe else "Click <strong>Download Portable WireDrop (.zip)</strong> above."
    step2 = "Run the downloaded installer on this computer." if has_exe else "Right-click the downloaded ZIP file and click <strong>Extract All</strong>, then open <strong>WireDrop.exe</strong>."
    
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>WireDrop - Direct Ethernet Download</title>
    <style>
        * {{ box-sizing: border-box; margin: 0; padding: 0; }}
        body {{
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
            background: #0B0F19;
            color: #F1F5F9;
            display: flex;
            align-items: center;
            justify-content: center;
            min-height: 100vh;
            padding: 30px 20px;
        }}
        .container {{
            max-width: 540px;
            width: 100%;
            background: #111827;
            border: 1px solid #1F2937;
            border-radius: 28px;
            padding: 40px 32px;
            box-shadow: 0 25px 60px -15px rgba(0, 0, 0, 0.7), 0 0 40px rgba(59, 130, 246, 0.15);
            text-align: center;
        }}
        .brand-badge {{
            display: inline-flex;
            align-items: center;
            gap: 8px;
            background: rgba(59, 130, 246, 0.15);
            color: #60A5FA;
            border: 1px solid rgba(59, 130, 246, 0.3);
            padding: 6px 16px;
            border-radius: 9999px;
            font-size: 11px;
            font-weight: 800;
            letter-spacing: 0.8px;
            text-transform: uppercase;
            margin-bottom: 20px;
        }}
        .brand-badge span {{
            width: 8px;
            height: 8px;
            border-radius: 50%;
            background: #10B981;
            box-shadow: 0 0 8px #10B981;
            display: inline-block;
        }}
        h1 {{
            font-size: 32px;
            font-weight: 900;
            letter-spacing: -0.5px;
            color: #FFFFFF;
            margin-bottom: 8px;
        }}
        .subtitle {{
            color: #94A3B8;
            font-size: 14px;
            line-height: 1.5;
            margin-bottom: 30px;
        }}
        .ip-tag {{
            color: #38BDF8;
            font-family: monospace;
            font-weight: 700;
        }}
        .download-actions {{
            display: flex;
            flex-direction: column;
            gap: 14px;
            margin-bottom: 30px;
        }}
        .btn {{
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 12px;
            padding: 16px 24px;
            border-radius: 18px;
            font-weight: 800;
            font-size: 15px;
            text-decoration: none;
            transition: all 0.2s ease;
            box-shadow: 0 8px 20px rgba(0, 0, 0, 0.3);
        }}
        .btn-primary {{
            background: linear-gradient(135deg, #2563EB 0%, #1D4ED8 100%);
            color: #FFFFFF;
            border: 1px solid #3B82F6;
        }}
        .btn-primary:hover {{
            background: linear-gradient(135deg, #1D4ED8 0%, #1E40AF 100%);
            transform: translateY(-2px);
            box-shadow: 0 12px 25px rgba(37, 99, 235, 0.4);
        }}
        .btn-secondary {{
            background: #1F2937;
            color: #E2E8F0;
            border: 1px solid #374151;
        }}
        .btn-secondary:hover {{
            background: #374151;
            transform: translateY(-2px);
            color: #FFFFFF;
        }}
        .guide-box {{
            background: #0B0F19;
            border: 1px solid #1F2937;
            border-radius: 20px;
            padding: 22px;
            text-align: left;
            font-size: 13px;
            color: #94A3B8;
        }}
        .guide-box h4 {{
            color: #F1F5F9;
            font-size: 13px;
            font-weight: 800;
            margin-bottom: 12px;
            display: flex;
            align-items: center;
            gap: 8px;
            text-transform: uppercase;
            letter-spacing: 0.5px;
        }}
        .guide-box ol {{
            padding-left: 20px;
        }}
        .guide-box li {{
            margin-bottom: 8px;
            line-height: 1.5;
        }}
        .guide-box li strong {{
            color: #E2E8F0;
        }}
        .footer-note {{
            margin-top: 24px;
            font-size: 11px;
            color: #64748B;
            font-family: monospace;
        }}
    </style>
</head>
<body>
    <div class="container">
        <div class="brand-badge">
            <span></span> Direct Ethernet Link Ready
        </div>
        <h1>Get WireDrop</h1>
        <p class="subtitle">
            Host PC (<span class="ip-tag">{ip}</span>) is ready to stream the WireDrop application directly to this computer over the local Ethernet cable.
        </p>

        <div class="download-actions">
            {buttons_html}
        </div>

        <div class="guide-box">
            <h4>⚡ Quick Setup Instructions</h4>
            <ol>
                <li>{step1}</li>
                <li>{step2}</li>
                <li>Both computers will automatically link over the Ethernet cable at <strong>1000 Mbps</strong>. No internet required!</li>
            </ol>
        </div>

        <div class="footer-note">
            Zero Cloud &bull; Direct Kernel Sockets &bull; Port 52522
        </div>
    </div>
</body>
</html>"""
    return HTMLResponse(content=html)

@app.get("/download/exe")
async def download_exe():
    _, exe_path = get_bundle_paths()
    if exe_path and os.path.exists(exe_path):
        filename = os.path.basename(exe_path)
        return FileResponse(
            exe_path, 
            media_type="application/vnd.microsoft.portable-executable", 
            filename=filename,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'}
        )
    raise HTTPException(status_code=404, detail="WireDrop Setup executable not found on host machine.")

@app.get("/download/zip")
async def download_zip():
    zip_path = await asyncio.to_thread(build_or_get_portable_zip)
    if zip_path and os.path.exists(zip_path):
        filename = os.path.basename(zip_path)
        return FileResponse(
            zip_path, 
            media_type="application/zip", 
            filename=filename,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'}
        )
    raise HTTPException(status_code=404, detail="WireDrop ZIP package could not be built on host machine.")

@app.get("/download/app")
async def download_app_bundle():
    _, exe_path = get_bundle_paths()
    if exe_path and os.path.exists(exe_path):
        return await download_exe()
    return await download_zip()

@app.post("/api/system/fix-firewall")
async def trigger_firewall_rule():
    """
    Invokes elevated PowerShell (-EncodedCommand) to remove Public-profile Block rules
    and allow WireDrop ports 52520, 52521, 52522 across all profiles.
    """
    if sys.platform != "win32":
        return {"status": "triggered", "message": "Firewall rule check skipped on non-Windows."}
    try:
        import base64
        import subprocess
        inner_ps = (
            "Get-NetFirewallRule | Where-Object { ($_.DisplayName -eq 'run.exe' -or $_.DisplayName -eq 'WireDrop.exe' -or $_.DisplayName -like '*WireDrop*') -and $_.Action -eq 'Block' } | Remove-NetFirewallRule -ErrorAction SilentlyContinue; "
            "netsh advfirewall firewall delete rule name='WireDrop Transfer TCP 52521' | Out-Null; "
            "netsh advfirewall firewall add rule name='WireDrop Transfer TCP 52521' dir=in action=allow protocol=TCP localport=52521 profile=any | Out-Null; "
            "netsh advfirewall firewall delete rule name='WireDrop Discovery UDP 52520' | Out-Null; "
            "netsh advfirewall firewall add rule name='WireDrop Discovery UDP 52520' dir=in action=allow protocol=UDP localport=52520 profile=any | Out-Null; "
            "netsh advfirewall firewall delete rule name='WireDrop Web Share TCP 52522' | Out-Null; "
            "netsh advfirewall firewall add rule name='WireDrop Web Share TCP 52522' dir=in action=allow protocol=TCP localport=52522 profile=any | Out-Null"
        )
        encoded_inner = base64.b64encode(inner_ps.encode("utf-16-le")).decode("ascii")
        launcher_ps = (
            "$p = Start-Process powershell.exe -Verb RunAs -PassThru -Wait -WindowStyle Hidden "
            f"-ArgumentList '-NoProfile','-WindowStyle','Hidden','-EncodedCommand','{encoded_inner}'; "
            "exit $p.ExitCode"
        )
        encoded_launcher = base64.b64encode(launcher_ps.encode("utf-16-le")).decode("ascii")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = await asyncio.to_thread(
            subprocess.run,
            ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-EncodedCommand", encoded_launcher],
            capture_output=True, text=True, timeout=45, creationflags=creationflags
        )
        if res.returncode == 0:
            return {"status": "ok", "message": "Windows Firewall updated cleanly."}
        return {"status": "error", "message": "Administrator prompt was declined or failed."}
    except Exception as e:
        logger.error(f"Error launching firewall setup: {e}")
        return {"status": "error", "message": str(e)}
