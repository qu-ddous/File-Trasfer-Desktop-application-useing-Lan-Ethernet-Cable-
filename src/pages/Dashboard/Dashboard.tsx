import React, { useState } from 'react';
import { 
  Send, 
  Download, 
  Monitor, 
  Activity, 
  Network, 
  ShieldCheck, 
  Zap, 
  ArrowUpRight, 
  ArrowDownLeft, 
  Sparkles, 
  Radio, 
  ChevronRight, 
  Cpu,
  Share2,
  AlertTriangle,
  Wrench,
  X,
  Copy,
  Check
} from 'lucide-react';
import { useApp } from '../../context/AppContext';
import { useToast } from '../../context/ToastContext';
import { api } from '../../services/api';
import { formatBytes, formatSpeed } from '../../utils/formatters';

interface DashboardProps {
  onNavigate: (tab: string) => void;
}

export const Dashboard: React.FC<DashboardProps> = ({ onNavigate }) => {
  const { role, setRole, networkStatus, devices, activeTransfers, refreshNetwork, refreshDevices, refreshTransfers } = useApp();
  const { showToast } = useToast();
  const [isConfiguringIp, setIsConfiguringIp] = useState(false);
  const [copiedIp, setCopiedIp] = useState(false);
  const activeTransfer = activeTransfers.length > 0 ? activeTransfers[0] : null;
  const onlinePeers = devices.filter(d => d.is_online);
  const isPeerConnected = onlinePeers.length > 0;
  const mismatchedPeer = networkStatus?.mismatched_peers && networkStatus.mismatched_peers.length > 0 ? networkStatus.mismatched_peers[0] : null;
  const showStaticIpWarning = Boolean(
    networkStatus?.is_connected &&
    !isPeerConnected &&
    (mismatchedPeer || networkStatus?.dhcp_enabled === false)
  );

  const handleEnableAutoIp = async () => {
    setIsConfiguringIp(true);
    try {
      const mode = mismatchedPeer && !mismatchedPeer.ip_address.startsWith('169.254.') ? 'match_ip' : 'dhcp';
      const res = await api.configureEthernet(mode, mismatchedPeer?.ip_address);
      if (res?.status === 'ok') {
        showToast('success', 'Ethernet IP Configured', res.message || 'Auto-IP enabled! Searching for peer...');
      } else {
        showToast('error', 'IP Configuration Failed', res?.message || 'Could not update Ethernet IP.');
      }
      await refreshNetwork();
      await refreshDevices();
    } catch (e: any) {
      showToast('error', 'IP Configuration Error', e?.message || 'Failed to configure Ethernet IP');
    } finally {
      setIsConfiguringIp(false);
    }
  };

  return (
    <div className="space-y-6 pb-8">
      {/* Light Hero Banner */}
      <div className="relative overflow-hidden rounded-3xl p-8 bg-white border border-slate-200 shadow-sm text-slate-800">
        <div className="relative z-10 flex flex-col lg:flex-row lg:items-center justify-between gap-6">
          <div className="space-y-3 max-w-xl">
            <div className="inline-flex items-center gap-1.5 p-1 rounded-2xl bg-slate-100 border border-slate-200">
              <button
                type="button"
                onClick={() => setRole('client')}
                className={`flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl text-xs font-extrabold transition-all cursor-pointer ${
                  role === 'client'
                    ? 'bg-gradient-to-r from-teal-700 to-emerald-800 text-white shadow-sm'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                <Send className="w-3.5 h-3.5" />
                <span>Client Mode (Send Only)</span>
              </button>
              <button
                type="button"
                onClick={() => setRole('host')}
                className={`flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl text-xs font-extrabold transition-all cursor-pointer ${
                  role === 'host'
                    ? 'bg-gradient-to-r from-purple-700 to-violet-900 text-white shadow-sm'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                <Download className="w-3.5 h-3.5" />
                <span>Host Mode (Receive Only)</span>
              </button>
            </div>
            <h2 className="text-3xl font-black tracking-tight text-slate-900">
              {role === 'client' ? 'Client PC — Send Over Ethernet' : 'Host PC — Receive Over Ethernet'}
            </h2>
            <p className="text-slate-600 text-sm font-medium leading-relaxed">
              {role === 'client'
                ? 'Select files or folders and stream them directly to the Host PC over your Ethernet cable. Auto-detects the Host or connect by IP.'
                : 'Ready to receive files and folders from any Client PC connected via Ethernet cable with SHA-256 verification.'}
            </p>
            {role === 'host' && networkStatus?.local_ip && networkStatus.local_ip !== 'Cable Unplugged' && (
              <div className="inline-flex items-center gap-2.5 px-3.5 py-2 rounded-2xl bg-purple-50 border border-purple-200">
                <span className="text-xs font-bold text-purple-800">Host IP:</span>
                <span className="font-mono text-sm font-black text-purple-950">{networkStatus.local_ip}</span>
                <button
                  type="button"
                  onClick={() => {
                    navigator.clipboard?.writeText(networkStatus.local_ip);
                    setCopiedIp(true);
                    showToast('success', 'Host IP Copied', `${networkStatus.local_ip} copied to clipboard.`);
                    setTimeout(() => setCopiedIp(false), 1800);
                  }}
                  className="flex items-center gap-1 px-2.5 py-1 rounded-xl bg-purple-700 hover:bg-purple-800 text-white text-[11px] font-bold cursor-pointer transition-all"
                >
                  {copiedIp ? <Check className="w-3 h-3" /> : <Copy className="w-3 h-3" />}
                  <span>{copiedIp ? 'Copied' : 'Copy IP'}</span>
                </button>
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-3">
            {role === 'client' ? (
              <button
                onClick={() => onNavigate('send')}
                className="flex items-center gap-2.5 px-6 py-3.5 rounded-2xl bg-gradient-to-r from-teal-700 to-emerald-800 hover:from-teal-800 hover:to-emerald-900 text-white font-bold text-sm icon-shine transition-all cursor-pointer transform hover:-translate-y-0.5 active:translate-y-0"
              >
                <Send className="w-5 h-5 text-white" />
                <span>Send Files</span>
              </button>
            ) : (
              <button
                onClick={() => onNavigate('receive')}
                className="flex items-center gap-2.5 px-6 py-3.5 rounded-2xl bg-gradient-to-r from-purple-700 to-violet-900 hover:from-purple-800 hover:to-violet-950 text-white font-bold text-sm icon-shine transition-all cursor-pointer transform hover:-translate-y-0.5 active:translate-y-0"
              >
                <Download className="w-5 h-5 text-white" />
                <span>Receive Files</span>
              </button>
            )}
            <button
              onClick={() => onNavigate('share')}
              className="flex items-center gap-2.5 px-6 py-3.5 rounded-2xl bg-gradient-to-r from-rose-700 to-pink-900 hover:from-rose-800 hover:to-pink-950 text-white font-bold text-sm icon-shine transition-all cursor-pointer transform hover:-translate-y-0.5 active:translate-y-0"
            >
              <Share2 className="w-5 h-5 text-white" />
              <span>Share App (EXE)</span>
            </button>
          </div>
        </div>
      </div>

      {/* Colorful Stats Grid */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {/* Card 1: Real-Time Connection Status */}
        <div className="relative overflow-hidden bg-white rounded-3xl p-5 border border-[#E6EAF2] shadow-sm hover:shadow-md transition-all group">
          <div className="absolute top-0 right-0 w-24 h-24 bg-blue-50 rounded-bl-full -mr-4 -mt-4 transition-transform group-hover:scale-110" />
          <div className="relative z-10">
            <div className="flex items-center justify-between text-[#758096] mb-3">
              <span className="text-[11px] font-bold uppercase tracking-wider">Peer Connection</span>
              <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-indigo-700 to-blue-900 flex items-center justify-center text-white icon-shine">
                <Network className="w-5 h-5" />
              </div>
            </div>
            <div className="flex items-baseline gap-2">
              <span className={`text-2xl font-black ${
                isPeerConnected
                  ? 'text-[#22A06B]'
                  : networkStatus?.is_connected
                  ? 'text-amber-600'
                  : 'text-[#E05252]'
              }`}>
                {isPeerConnected ? 'Connected' : networkStatus?.is_connected ? 'No Peer' : 'Offline'}
              </span>
              {networkStatus?.is_ethernet && (
                <span className={`text-[10px] px-2 py-0.5 rounded-full font-bold ${
                  isPeerConnected
                    ? 'bg-[#22A06B]/15 text-[#22A06B]'
                    : networkStatus?.is_connected
                    ? 'bg-amber-100 text-amber-700'
                    : 'bg-rose-100 text-rose-700'
                }`}>
                  {isPeerConnected ? 'Ethernet' : networkStatus?.is_connected ? 'Cable Ready' : 'Unplugged'}
                </span>
              )}
            </div>
            <p className="text-xs font-semibold text-[#758096] mt-2 truncate">
              {isPeerConnected
                ? `Linked: ${onlinePeers[0].device_name}`
                : networkStatus?.is_connected
                ? `Waiting (${networkStatus?.local_ip || '127.0.0.1'})`
                : 'Connect Ethernet cable'}
            </p>
          </div>
        </div>

        {/* Card 2: Discovered Peers */}
        <div className="relative overflow-hidden bg-white rounded-3xl p-5 border border-[#E6EAF2] shadow-sm hover:shadow-md transition-all group">
          <div className="absolute top-0 right-0 w-24 h-24 bg-purple-50 rounded-bl-full -mr-4 -mt-4 transition-transform group-hover:scale-110" />
          <div className="relative z-10">
            <div className="flex items-center justify-between text-[#758096] mb-3">
              <span className="text-[11px] font-bold uppercase tracking-wider">LAN Peers</span>
              <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-purple-700 to-violet-900 flex items-center justify-center text-white icon-shine">
                <Monitor className="w-5 h-5" />
              </div>
            </div>
            <div className="text-2xl font-black text-[#20263A]">
              {onlinePeers.length}
            </div>
            <p className="text-xs font-semibold text-[#758096] mt-2 truncate">
              {onlinePeers.length > 0
                ? `${onlinePeers.length} online & ready`
                : devices.length > 0
                ? `${devices.length} saved (offline)`
                : 'No peers detected'}
            </p>
          </div>
        </div>

        {/* Card 3: Active Transfers */}
        <div className="relative overflow-hidden bg-white rounded-3xl p-5 border border-[#E6EAF2] shadow-sm hover:shadow-md transition-all group">
          <div className="absolute top-0 right-0 w-24 h-24 bg-emerald-50 rounded-bl-full -mr-4 -mt-4 transition-transform group-hover:scale-110" />
          <div className="relative z-10">
            <div className="flex items-center justify-between text-[#758096] mb-3">
              <span className="text-[11px] font-bold uppercase tracking-wider">Live Streams</span>
              <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-emerald-700 to-teal-900 flex items-center justify-center text-white icon-shine">
                <Activity className="w-5 h-5" />
              </div>
            </div>
            <div className="text-2xl font-black text-[#20263A]">
              {activeTransfers.length}
            </div>
            <p className="text-xs font-semibold text-[#758096] mt-2 truncate">
              {activeTransfers.length > 0
                ? `Streaming ${activeTransfer?.items_count || 1} item(s) (${activeTransfer?.peer_name || 'peer'})`
                : isPeerConnected
                ? 'Ready to transfer'
                : 'Idle — waiting for peer'}
            </p>
          </div>
        </div>

        {/* Card 4: Real-Time Link Speed */}
        <div className="relative overflow-hidden bg-white rounded-3xl p-5 border border-[#E6EAF2] shadow-sm hover:shadow-md transition-all group">
          <div className="absolute top-0 right-0 w-24 h-24 bg-amber-50 rounded-bl-full -mr-4 -mt-4 transition-transform group-hover:scale-110" />
          <div className="relative z-10">
            <div className="flex items-center justify-between text-[#758096] mb-3">
              <span className="text-[11px] font-bold uppercase tracking-wider">Link Speed</span>
              <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-amber-700 to-orange-900 flex items-center justify-center text-white icon-shine">
                <Zap className="w-5 h-5" />
              </div>
            </div>
            <div className="text-2xl font-black text-[#20263A]">
              {activeTransfer && (activeTransfer.current_speed || 0) > 0
                ? formatSpeed(activeTransfer.current_speed || 0)
                : networkStatus?.is_connected
                ? `${networkStatus?.speed_mbps || 1000} Mbps`
                : '0 Mbps'}
            </div>
            <p className="text-xs font-semibold text-[#758096] mt-2 truncate">
              {activeTransfer
                ? 'Live transfer rate'
                : isPeerConnected
                ? 'Ethernet link active'
                : 'No active peer link'}
            </p>
          </div>
        </div>
      </div>

      {/* Ethernet Static IP / Subnet Mismatch Auto-Fix Banner */}
      {showStaticIpWarning && (
        <div className="rounded-3xl border border-amber-300 bg-amber-50 p-5 shadow-sm flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div className="flex items-start gap-3.5">
            <div className="w-10 h-10 rounded-2xl bg-amber-600 text-white flex items-center justify-center shrink-0">
              <AlertTriangle className="w-5 h-5" />
            </div>
            <div>
              <h3 className="text-sm font-extrabold text-amber-950">
                {mismatchedPeer
                  ? `Ethernet Peer Detected on Different IP (${mismatchedPeer.device_name}: ${mismatchedPeer.ip_address})`
                  : `Static Ethernet IP Blocking Auto-Connect (${networkStatus?.local_ip})`}
              </h3>
              <p className="text-xs text-amber-900 mt-1 font-medium">
                {mismatchedPeer
                  ? `Cable is linked! Your Ethernet IP is ${networkStatus?.local_ip} while peer PC is ${mismatchedPeer.ip_address}. Click below to auto-match IPs for direct cable transfer.`
                  : `Your Ethernet port has a manual IP (${networkStatus?.local_ip}) with DHCP disabled, preventing automatic plug-and-play connection with PCs using 169.254.x.x.`}
              </p>
            </div>
          </div>
          <button
            onClick={handleEnableAutoIp}
            disabled={isConfiguringIp}
            className="px-5 py-3 rounded-2xl bg-amber-600 hover:bg-amber-700 disabled:opacity-60 text-white text-xs font-extrabold flex items-center gap-2 shrink-0 cursor-pointer shadow-md"
          >
            <Wrench className="w-4 h-4" />
            <span>{isConfiguringIp ? 'Configuring Ethernet...' : 'Enable Auto-IP (Plug & Play)'}</span>
          </button>
        </div>
      )}

      {/* Live Transfer Progress Panel (Sender & Receiver) */}
      {activeTransfers.length > 0 && (
        <div className="bg-white rounded-3xl border-2 border-indigo-500/25 p-6 shadow-md space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="font-bold text-[#20263A] text-base flex items-center gap-2">
              <Activity className="w-4 h-4 text-emerald-600 animate-pulse" />
              Live File Transfer Progress
            </h3>
            <button
              onClick={() => onNavigate('transfers')}
              className="flex items-center gap-1 text-xs font-bold text-[#3157D5] hover:text-[#2545B8] cursor-pointer"
            >
              <span>Full Monitor</span>
              <ChevronRight className="w-4 h-4" />
            </button>
          </div>
          <div className="space-y-3">
            {activeTransfers.map((t) => {
              const percent = t.total_bytes > 0 ? Math.min(100, Math.round((t.transferred_bytes / t.total_bytes) * 100)) : 0;
              const isSend = t.direction === 'send';
              return (
                <div key={t.transfer_id} className="p-4 rounded-2xl bg-[#F8FAFC] border border-[#E6EAF2] space-y-2.5">
                  <div className="flex items-center justify-between gap-3">
                    <div className="flex items-center gap-3 min-w-0">
                      <div className={`w-9 h-9 rounded-xl flex items-center justify-center text-white shrink-0 ${isSend ? 'bg-indigo-600' : 'bg-emerald-600'}`}>
                        {isSend ? <ArrowUpRight className="w-4 h-4" /> : <ArrowDownLeft className="w-4 h-4" />}
                      </div>
                      <div className="min-w-0">
                        <p className="text-xs font-extrabold text-[#20263A] truncate">
                          {isSend ? 'Sending to' : 'Receiving from'} {t.peer_name}
                          {t.current_item ? ` — ${t.current_item}` : ''}
                        </p>
                        <p className="text-[11px] font-mono text-[#758096]">
                          {formatBytes(t.transferred_bytes)} / {formatBytes(t.total_bytes)}
                        </p>
                      </div>
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                      <span className="px-2.5 py-1 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-700 font-mono font-bold text-[11px]">
                        {formatSpeed(t.current_speed || 0)}
                      </span>
                      <span className="text-sm font-black text-indigo-700">{percent}%</span>
                      <button
                        onClick={() => api.cancelTransfer(t.transfer_id).then(refreshTransfers)}
                        title="Cancel transfer"
                        className="p-1.5 rounded-lg text-rose-500 hover:bg-rose-50 cursor-pointer"
                      >
                        <X className="w-4 h-4" />
                      </button>
                    </div>
                  </div>
                  <div className="w-full bg-white rounded-full h-2.5 overflow-hidden border border-[#E6EAF2]">
                    <div
                      className={`h-full transition-all duration-200 rounded-full ${isSend ? 'bg-gradient-to-r from-indigo-600 to-blue-500' : 'bg-gradient-to-r from-emerald-600 to-teal-500'}`}
                      style={{ width: `${percent}%` }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Discovered LAN Peers Table */}
      <div className="bg-white rounded-3xl border border-[#E6EAF2] p-6 shadow-sm">
        <div className="flex items-center justify-between mb-4">
          <div>
            <h3 className="font-bold text-[#20263A] text-base flex items-center gap-2">
              <Radio className="w-4 h-4 text-[#3157D5] animate-pulse" />
              Connected LAN Computers
            </h3>
            <p className="text-xs text-[#758096]">Computers communicating over UDP broadcast beacons</p>
          </div>
          <button
            onClick={() => onNavigate('devices')}
            className="flex items-center gap-1 text-xs font-bold text-[#3157D5] hover:text-[#2545B8] cursor-pointer"
          >
            <span>View All Devices</span>
            <ChevronRight className="w-4 h-4" />
          </button>
        </div>

        {onlinePeers.length === 0 ? (
          <div className="py-10 text-center bg-gradient-to-b from-[#F5F7FC] to-white rounded-2xl border-2 border-dashed border-[#E6EAF2]">
            <Monitor className="w-10 h-10 text-[#758096]/40 mx-auto mb-2" />
            <p className="text-sm font-bold text-[#20263A]">No Ethernet peers connected right now</p>
            <p className="text-xs text-[#758096] max-w-sm mx-auto mt-1">
              Connect both PCs with an Ethernet cable and start WireDrop on both machines. They will detect each other automatically over the cable.
            </p>
          </div>
        ) : (
          <div className="divide-y divide-[#E6EAF2]">
            {onlinePeers.map((dev) => (
              <div key={dev.device_id} className="py-3.5 flex items-center justify-between hover:bg-[#F5F7FC]/70 px-3 rounded-2xl transition-all">
                <div className="flex items-center gap-3.5">
                  <div className="w-3.5 h-3.5 rounded-full bg-[#22A06B] shadow-sm shadow-[#22A06B]/50 animate-pulse" />
                  <div>
                    <p className="text-sm font-bold text-[#20263A]">{dev.device_name}</p>
                    <p className="text-xs font-mono text-[#758096]">{dev.last_known_ip}:{dev.transfer_port}</p>
                  </div>
                </div>
                <div className="flex items-center gap-3">
                  <span className="text-[11px] px-2.5 py-1 rounded-full bg-emerald-50 text-emerald-700 font-bold">
                    Ethernet Online
                  </span>
                  <button
                    onClick={() => onNavigate('send')}
                    className="px-4 py-2 rounded-xl bg-blue-600 hover:bg-blue-700 text-white text-xs font-bold shadow-sm shadow-blue-500/20 hover:shadow-md transition-all cursor-pointer"
                  >
                    Send File
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};
