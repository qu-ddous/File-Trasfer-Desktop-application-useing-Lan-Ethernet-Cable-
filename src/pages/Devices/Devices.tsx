import React, { useState } from 'react';
import { 
  Monitor, 
  RefreshCw, 
  Link, 
  ShieldCheck, 
  Trash2, 
  Radio, 
  Cpu, 
  Search, 
  CheckCircle2, 
  AlertCircle, 
  Wifi, 
  Activity 
} from 'lucide-react';
import { useApp } from '../../context/AppContext';
import { api } from '../../services/api';
import { useToast } from '../../context/ToastContext';

export const Devices: React.FC = () => {
  const { devices, refreshDevices, refreshNetwork, networkStatus } = useApp();
  const { showToast } = useToast();
  const [manualIp, setManualIp] = useState('');
  const [isConnecting, setIsConnecting] = useState(false);
  const [isFixingIp, setIsFixingIp] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [mismatchAction, setMismatchAction] = useState<{ targetIp: string; suggestedMode: 'dhcp' | 'match_ip'; message: string } | null>(null);

  const onlinePeersCount = devices.filter(d => d.is_online).length;
  const autoMismatchPeer = networkStatus?.mismatched_peers && networkStatus.mismatched_peers.length > 0 ? networkStatus.mismatched_peers[0] : null;

  const handleAutoMatchIp = async (targetIp: string, mode: 'dhcp' | 'match_ip') => {
    setIsFixingIp(true);
    try {
      const cfgRes = await api.configureEthernet(mode, targetIp);
      if (cfgRes?.status === 'ok') {
        showToast('success', 'Ethernet IP Aligned', cfgRes.message || 'Ethernet IP updated. Connecting...');
        await refreshNetwork();
        const connRes = await api.connectManual(targetIp);
        const result = connRes?.result || connRes;
        await refreshDevices();
        if (result?.online) {
          setMismatchAction(null);
          setManualIp('');
          showToast('success', 'Device Connected', `${targetIp} is now ONLINE!`);
          setFeedback(`✓ Auto-configured Ethernet and connected to ${result.device_name || targetIp}!`);
        } else {
          setMismatchAction(null);
          setFeedback(result?.message || 'Ethernet IP updated. Waiting 2-5s for peer discovery...');
        }
      } else {
        showToast('error', 'Auto-Fix Failed', cfgRes?.message || 'Could not update Ethernet IP.');
        setFeedback(cfgRes?.message || 'Administrator permission required to change Ethernet IP.');
      }
    } catch (e: any) {
      showToast('error', 'Auto-Fix Error', e?.message || 'Failed to update Ethernet IP');
    } finally {
      setIsFixingIp(false);
    }
  };

  const handleManualConnect = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!manualIp) return;
    const ip = manualIp.trim();
    setIsConnecting(true);
    setFeedback(null);
    setMismatchAction(null);
    try {
      const res = await api.connectManual(ip);
      const result = res?.result || res;
      await refreshDevices();
      if (result?.status === 'connected' || result?.online) {
        setManualIp('');
        showToast('success', 'Device Connected', result.message || `${ip} is ONLINE via Ethernet!`);
        setFeedback(`✓ Connected! ${result.device_name || ip} (${ip}) is ONLINE over Ethernet.`);
      } else if (result?.status === 'subnet_mismatch') {
        const mode = result.suggested_mode === 'match_ip' ? 'match_ip' : 'dhcp';
        setMismatchAction({ targetIp: ip, suggestedMode: mode, message: result.message });
        showToast('warning', 'Ethernet IP Mismatch', result.message);
        setFeedback(result.message);
      } else if (result?.status === 'error') {
        showToast('error', 'Cannot Connect', result.message || `Could not reach ${ip}`);
        setFeedback(result.message || `Failed to connect to ${ip}`);
      } else {
        setManualIp('');
        showToast('info', 'Device Saved', result?.message || `${ip} added to saved Ethernet devices.`);
        setFeedback(result?.message || `Saved ${ip}. Waiting for peer on Ethernet.`);
      }
    } catch (e: any) {
      showToast('error', 'Connection Error', e.message);
      setFeedback(`Connection error: ${e.message}`);
      await refreshDevices();
    } finally {
      setIsConnecting(false);
    }
  };

  const handlePingDevice = async (ip: string) => {
    setIsConnecting(true);
    try {
      const res = await api.connectManual(ip);
      const result = res?.result || res;
      await refreshDevices();
      if (result?.online || result?.status === 'connected') {
        showToast('success', 'Ping Successful', `Device at ${ip} answered on port 52521.`);
        setFeedback(`✓ Device ${ip} is ONLINE!`);
      } else if (result?.status === 'subnet_mismatch') {
        const mode = result.suggested_mode === 'match_ip' ? 'match_ip' : 'dhcp';
        setMismatchAction({ targetIp: ip, suggestedMode: mode, message: result.message });
        showToast('warning', 'Subnet Mismatch', result.message);
        setFeedback(result.message);
      } else {
        showToast('warning', 'Ping Timeout', result?.message || `No response from ${ip}. Check if WireDrop is running.`);
        setFeedback(result?.message || `Ping sent to ${ip}. Waiting for response...`);
      }
    } catch (e: any) {
      showToast('error', 'Ping Failed', e.message);
      setFeedback(`Ping error: ${e.message}`);
    } finally {
      setIsConnecting(false);
    }
  };

  const handleDeleteDevice = async (deviceId: string) => {
    const dev = devices.find(d => d.device_id === deviceId);
    const devName = dev?.device_name || 'Device';
    try {
      await api.deleteDevice(deviceId);
      await refreshDevices();
      showToast('success', 'Device Permanently Removed', `${devName} is deleted and permanently blocked from reappearing.`);
      setFeedback(`✓ ${devName} permanently removed and blocked.`);
    } catch (e: any) {
      showToast('error', 'Error Removing Device', e.message || 'Could not delete device.');
      console.error('Delete device error:', e);
    }
  };

  const handleClearAllDevices = async () => {
    if (devices.length === 0) return;
    try {
      await api.clearAllDevices();
      await refreshDevices();
      showToast('info', 'All Devices Purged', 'All discovered and saved devices have been permanently cleared.');
      setFeedback('✓ All devices purged from database and memory.');
    } catch (e: any) {
      showToast('error', 'Failed to Clear', e.message);
    }
  };

  const handleTrust = async (deviceId: string) => {
    const dev = devices.find(d => d.device_id === deviceId);
    await api.pairDevice(deviceId, 'trust');
    await refreshDevices();
    showToast('success', 'Device Trusted', `Transfers from ${dev?.device_name || 'this device'} will be auto-accepted.`);
  };

  const handleUnpair = async (deviceId: string) => {
    await api.pairDevice(deviceId, 'unpair');
    await refreshDevices();
    showToast('info', 'Device Untrusted', 'Manual approval required for transfers.');
  };

  return (
    <div className="space-y-6 w-full pb-12">
      {/* Light Hero Banner */}
      <div className="relative overflow-hidden rounded-3xl p-8 bg-white border border-slate-200 shadow-sm text-slate-800">
        <div className="relative z-10 flex flex-col md:flex-row md:items-center justify-between gap-6">
          <div className="space-y-2 max-w-xl">
            <h2 className="text-3xl font-black tracking-tight text-slate-900">
              LAN Network Devices
            </h2>
            <p className="text-slate-600 text-sm font-medium leading-relaxed">
              Auto-discover peers on the Ethernet network segment or enter an IP once to save it permanently. Saved devices remain available even across restarts.
            </p>
          </div>

          <div className="flex items-center gap-3">
            <button
              onClick={() => refreshDevices()}
              className="flex items-center gap-2 px-5 py-3 rounded-2xl bg-indigo-600 hover:bg-indigo-700 text-white font-bold text-xs shadow-md shadow-indigo-500/20 transition-all cursor-pointer hover:shadow-lg transform hover:-translate-y-0.5"
            >
              <RefreshCw className="w-4 h-4" /> Scan Network
            </button>
          </div>
        </div>
      </div>

      {(mismatchAction || (networkStatus?.is_connected && onlinePeersCount === 0 && (autoMismatchPeer || networkStatus?.dhcp_enabled === false))) && (
        <div className="p-5 rounded-3xl bg-amber-50 border border-amber-300 flex flex-col md:flex-row md:items-center justify-between gap-4 shadow-sm">
          <div className="flex items-start gap-3">
            <AlertCircle className="w-5 h-5 shrink-0 text-amber-600 mt-0.5" />
            <div className="text-xs text-amber-950 space-y-1">
              <p className="font-extrabold text-sm">
                {mismatchAction
                  ? `Subnet Mismatch with ${mismatchAction.targetIp}`
                  : autoMismatchPeer
                  ? `Found Ethernet Peer on Different Subnet (${autoMismatchPeer.device_name}: ${autoMismatchPeer.ip_address})`
                  : `Ethernet Static IP Detected (${networkStatus?.local_ip})`}
              </p>
              <p className="font-medium text-amber-900">
                {mismatchAction
                  ? mismatchAction.message
                  : autoMismatchPeer
                  ? `Your PC is ${networkStatus?.local_ip} while peer is ${autoMismatchPeer.ip_address}. Switch Ethernet to Auto-IP so both connect automatically.`
                  : `Ethernet is locked to static IP (${networkStatus?.local_ip}) with DHCP off. Enable Auto-IP (Plug & Play) so automatic discovery works across direct cables.`}
              </p>
            </div>
          </div>
          <button
            onClick={() =>
              handleAutoMatchIp(
                mismatchAction?.targetIp || autoMismatchPeer?.ip_address || '',
                mismatchAction?.suggestedMode || (autoMismatchPeer && !autoMismatchPeer.ip_address.startsWith('169.254.') ? 'match_ip' : 'dhcp')
              )
            }
            disabled={isFixingIp}
            className="px-5 py-3 rounded-2xl bg-amber-600 hover:bg-amber-700 disabled:opacity-60 text-white text-xs font-extrabold shrink-0 cursor-pointer shadow-md"
          >
            {isFixingIp ? 'Configuring IP...' : 'Auto-Match Ethernet IP & Connect'}
          </button>
        </div>
      )}

      {feedback && (
        <div className="p-4 rounded-2xl bg-indigo-50 border border-indigo-200 flex items-center justify-between gap-3 text-xs font-bold text-indigo-900 shadow-sm">
          <div className="flex items-center gap-2.5">
            <Activity className="w-4 h-4 shrink-0 text-indigo-600" />
            <span>{feedback}</span>
          </div>
          <button onClick={() => setFeedback(null)} className="text-indigo-400 hover:text-indigo-700 text-xs font-bold">Dismiss</button>
        </div>
      )}

      {/* Manual IP Connect Bar */}
      <form onSubmit={handleManualConnect} className="bg-white rounded-3xl border border-slate-200 p-5 shadow-sm flex gap-4 items-center">
        <div className="w-10 h-10 rounded-2xl bg-gradient-to-br from-indigo-700 to-blue-900 text-white flex items-center justify-center shrink-0 icon-shine">
          <Link className="w-5 h-5" />
        </div>
        <input
          type="text"
          placeholder="Enter PC IP Address (e.g. 192.168.1.100 or 169.254.10.20) — will save to list permanently"
          value={manualIp}
          onChange={(e) => setManualIp(e.target.value)}
          className="flex-1 text-xs font-semibold bg-slate-50 border border-slate-200 px-4 py-3 rounded-2xl focus:outline-none focus:ring-2 focus:ring-indigo-500/20 focus:border-indigo-500 text-slate-900"
        />
        <button
          type="submit"
          disabled={isConnecting || !manualIp}
          className="px-6 py-3 rounded-2xl bg-indigo-600 hover:bg-indigo-700 disabled:bg-slate-200 text-white text-xs font-bold transition-all shadow-md shadow-indigo-500/20 hover:shadow-lg cursor-pointer transform hover:-translate-y-0.5"
        >
          {isConnecting ? 'Saving & Pinging...' : 'Save & Connect IP'}
        </button>
      </form>

      {/* Devices List */}
      <div className="bg-white rounded-3xl border border-slate-200 p-6 shadow-sm">
        <div className="flex items-center justify-between mb-4">
          <h3 className="font-extrabold text-base text-slate-900 flex items-center gap-2">
            <Monitor className="w-5 h-5 text-indigo-600" />
            Connected & Saved Computers ({devices.length})
          </h3>
          <div className="flex items-center gap-3">
            {devices.length > 0 && (
              <button
                onClick={handleClearAllDevices}
                className="px-3 py-1.5 rounded-xl border border-rose-200 text-rose-700 hover:bg-rose-50 text-[11px] font-bold transition-all cursor-pointer flex items-center gap-1.5"
                title="Permanently remove all discovered and saved computers"
              >
                <Trash2 className="w-3.5 h-3.5" />
                Clear All Devices
              </button>
            )}
            <span className="text-xs text-slate-500 font-medium">Auto-refreshes</span>
          </div>
        </div>

        {devices.length === 0 ? (
          <div className="py-14 text-center text-xs text-slate-500 bg-slate-50 rounded-2xl p-6 border border-slate-200">
            <Monitor className="w-10 h-10 text-slate-400 mx-auto mb-2 opacity-50" />
            <p className="font-bold text-sm text-slate-800">No peer devices active</p>
            <p className="mt-1">Connect the Ethernet cable or type the other computer's IP address above to save it.</p>
          </div>
        ) : (
          <div className="divide-y divide-slate-100">
            {devices.map((dev) => (
              <div key={dev.device_id} className="py-4 flex items-center justify-between hover:bg-slate-50/80 px-4 rounded-2xl transition-all">
                <div className="flex items-center gap-4">
                  <div className="w-11 h-11 rounded-2xl bg-gradient-to-br from-cyan-700 to-sky-900 flex items-center justify-center text-white icon-shine">
                    <Monitor className="w-5 h-5" />
                  </div>
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-extrabold text-sm text-slate-900">{dev.device_name}</span>
                      {dev.is_online ? (
                        <span className="text-[10px] px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 font-extrabold">Online</span>
                      ) : (
                        <span className="text-[10px] px-2 py-0.5 rounded-full bg-slate-100 text-slate-600 font-bold">Saved / Offline</span>
                      )}
                    </div>
                    <p className="text-xs font-mono text-slate-500 mt-0.5">{dev.last_known_ip} &bull; Socket Port {dev.transfer_port}</p>
                  </div>
                </div>

                <div className="flex items-center gap-2.5">
                  <button
                    onClick={() => handlePingDevice(dev.last_known_ip)}
                    title="Ping this device"
                    className="px-3 py-1.5 rounded-xl border border-slate-200 hover:bg-slate-100 text-xs font-bold text-slate-700 cursor-pointer shadow-xs transition-all flex items-center gap-1.5"
                  >
                    <RefreshCw className="w-3.5 h-3.5 text-slate-500" /> Ping
                  </button>

                  {dev.paired_status === 'trusted' ? (
                    <span className="flex items-center gap-1 text-xs text-emerald-700 font-bold px-3 py-1.5 bg-emerald-50 border border-emerald-200 rounded-xl shadow-xs">
                      <ShieldCheck className="w-4 h-4 text-emerald-600" /> Trusted
                    </span>
                  ) : (
                    <button
                      onClick={() => handleTrust(dev.device_id)}
                      className="px-3 py-1.5 rounded-xl border border-slate-200 hover:bg-slate-50 text-xs font-bold text-slate-700 cursor-pointer shadow-xs hover:shadow-sm transition-all"
                    >
                      Trust
                    </button>
                  )}

                  <button
                    onClick={() => handleDeleteDevice(dev.device_id)}
                    title="Remove from saved devices list"
                    className="text-slate-400 hover:text-red-600 p-2 rounded-xl hover:bg-red-50 transition-all cursor-pointer"
                  >
                    <Trash2 className="w-4 h-4" />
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
