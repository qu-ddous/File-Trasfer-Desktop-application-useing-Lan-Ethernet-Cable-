import React, { useEffect, useState, createContext, useContext } from 'react';
import { api } from '../services/api';
import { PeerDevice, NetworkStatus, TransferSessionInfo, IncomingRequestData, LogEntry } from '../types';

export type AppRole = 'client' | 'host';

interface AppContextType {
  role: AppRole;
  setRole: (role: AppRole) => void;
  networkStatus: NetworkStatus | null;
  devices: PeerDevice[];
  activeTransfers: TransferSessionInfo[];
  incomingRequest: IncomingRequestData | null;
  logs: LogEntry[];
  setIncomingRequest: (req: IncomingRequestData | null) => void;
  refreshNetwork: () => Promise<void>;
  refreshDevices: () => Promise<void>;
  refreshTransfers: () => Promise<void>;
  refreshLogs: () => Promise<void>;
  clearLogs: () => Promise<void>;
}

const AppContext = createContext<AppContextType | null>(null);

export const AppProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [role, setRoleState] = useState<AppRole>(() => {
    try {
      const saved = localStorage.getItem('wiredrop_role');
      if (saved === 'host' || saved === 'client') return saved;
    } catch {
      // ignore storage errors
    }
    return 'client';
  });

  const setRole = (nextRole: AppRole) => {
    setRoleState(nextRole);
    try {
      localStorage.setItem('wiredrop_role', nextRole);
    } catch {
      // ignore storage errors
    }
  };

  const [networkStatus, setNetworkStatus] = useState<NetworkStatus | null>(null);
  const [devices, setDevices] = useState<PeerDevice[]>([]);
  const [activeTransfers, setActiveTransfers] = useState<TransferSessionInfo[]>([]);
  const [incomingRequest, setIncomingRequest] = useState<IncomingRequestData | null>(null);
  const [logs, setLogs] = useState<LogEntry[]>([]);

  const refreshNetwork = async () => {
    try {
      const data = await api.getNetworkStatus();
      setNetworkStatus(data);
    } catch (e) {
      console.error('Failed to get network status', e);
    }
  };

  const refreshDevices = async () => {
    try {
      const data = await api.getDevices();
      setDevices(data.devices || []);
    } catch (e) {
      console.error('Failed to get devices', e);
    }
  };

  const refreshTransfers = async () => {
    try {
      const data = await api.getActiveTransfers();
      setActiveTransfers(data.active || []);
    } catch (e) {
      console.error('Failed to get active transfers', e);
    }
  };

  const refreshLogs = async () => {
    try {
      const res = await api.getLogs();
      if (res && res.logs) {
        setLogs(res.logs);
      }
    } catch (e) {
      console.error('Failed to fetch logs', e);
    }
  };

  const clearLogs = async () => {
    try {
      await api.clearLogs();
      setLogs([]);
    } catch (e) {
      console.error('Failed to clear logs', e);
    }
  };

  useEffect(() => {
    refreshNetwork();
    refreshDevices();
    refreshTransfers();
    refreshLogs();

    // Check for pending incoming transfer requests via REST polling fallback
    const checkPendingRequests = async () => {
      try {
        const res = await api.getPendingRequests();
        if (res && res.pending && res.pending.length > 0) {
          const req = res.pending[0];
          setIncomingRequest((prev) => {
            if (!prev || prev.transfer_id !== req.transfer_id) {
              if ((window as any).electronAPI?.showNotification) {
                (window as any).electronAPI.showNotification(
                  'Incoming File Transfer',
                  `${req.sender_name} wants to send ${req.total_items} item(s)`
                );
              }
              return req;
            }
            return prev;
          });
        }
      } catch (e) {
        // quiet fallback
      }
    };

    // Poll every 1.5 seconds for fast real-time sync
    const interval = setInterval(() => {
      refreshNetwork();
      refreshDevices();
      refreshTransfers();
      checkPendingRequests();
    }, 1500);

    // Setup self-healing auto-reconnecting WebSocket
    let ws: WebSocket | null = null;
    let reconnectTimeout: any = null;
    let isUnmounted = false;

    const connectWS = () => {
      if (isUnmounted) return;
      try {
        ws = new WebSocket('ws://127.0.0.1:52522/ws');

        ws.onopen = () => {
          // Connected cleanly
        };

        ws.onmessage = (event) => {
          try {
            const msg = JSON.parse(event.data);
            if (msg.event === 'incoming_transfer_request') {
              setIncomingRequest(msg.data);
              if ((window as any).electronAPI?.showNotification) {
                (window as any).electronAPI.showNotification(
                  'Incoming File Transfer',
                  `${msg.data.sender_name} wants to send ${msg.data.total_items} item(s)`
                );
              }
            } else if (msg.event === 'incoming_transfer_started' || msg.event === 'transfer_started') {
              const d = msg.data || {};
              if (d.transfer_id && d.direction) {
                setActiveTransfers((prev) => {
                  const idx = prev.findIndex((t) => t.transfer_id === d.transfer_id);
                  const nextItem: TransferSessionInfo = {
                    transfer_id: d.transfer_id,
                    direction: d.direction,
                    peer_id: d.peer_id || '',
                    peer_name: d.peer_name || 'Peer',
                    total_bytes: d.total_bytes || 0,
                    transferred_bytes: d.transferred_bytes || 0,
                    current_speed: d.current_speed || 0,
                    current_item: d.current_item || '',
                    save_path: d.save_path || '',
                    status: 'transferring',
                    items_count: d.items_count || d.total_items || 1
                  };
                  if (idx >= 0) {
                    const copy = [...prev];
                    copy[idx] = { ...copy[idx], ...nextItem };
                    return copy;
                  }
                  return [nextItem, ...prev];
                });
              }
              if (msg.event === 'incoming_transfer_started') {
                setIncomingRequest(null);
              }
              refreshTransfers();
            } else if (msg.event === 'transfer_progress') {
              const d = msg.data || {};
              if (d.transfer_id) {
                let matched = false;
                setActiveTransfers((prev) => {
                  const idx = prev.findIndex((t) => t.transfer_id === d.transfer_id);
                  if (idx === -1) return prev;
                  matched = true;
                  const copy = [...prev];
                  copy[idx] = {
                    ...copy[idx],
                    status: 'transferring',
                    transferred_bytes: d.transferred_bytes ?? copy[idx].transferred_bytes,
                    total_bytes: d.total_bytes ?? copy[idx].total_bytes,
                    current_speed: d.current_speed ?? copy[idx].current_speed,
                    current_item: d.current_item ?? copy[idx].current_item
                  };
                  return copy;
                });
                if (!matched) refreshTransfers();
              }
            } else if (
              msg.event === 'transfer_completed' ||
              msg.event === 'transfer_failed' ||
              msg.event === 'transfer_cancelled'
            ) {
              if (msg.event === 'transfer_completed') {
                setIncomingRequest(null);
              }
              refreshTransfers();
            } else if (msg.event === 'transfer_rejected') {
              setIncomingRequest(null);
              refreshTransfers();
            } else if (msg.event === 'device_discovered' || msg.event === 'device_lost') {
              refreshDevices();
              refreshNetwork();
            } else if (msg.event === 'log') {
              setLogs((prev) => [...prev.slice(-499), msg.data]);
            }
          } catch (err) {
            console.error('Error parsing WS message', err);
          }
        };

        ws.onclose = () => {
          if (!isUnmounted) {
            reconnectTimeout = setTimeout(connectWS, 2000);
          }
        };

        ws.onerror = () => {
          if (ws) ws.close();
        };
      } catch (err) {
        if (!isUnmounted) {
          reconnectTimeout = setTimeout(connectWS, 2500);
        }
      }
    };

    connectWS();
    checkPendingRequests();

    return () => {
      isUnmounted = true;
      clearInterval(interval);
      if (reconnectTimeout) clearTimeout(reconnectTimeout);
      if (ws) ws.close();
    };
  }, []);

  return (
    <AppContext.Provider
      value={{
        role,
        setRole,
        networkStatus,
        devices,
        activeTransfers,
        incomingRequest,
        logs,
        setIncomingRequest,
        refreshNetwork,
        refreshDevices,
        refreshTransfers,
        refreshLogs,
        clearLogs
      }}
    >
      {children}
    </AppContext.Provider>
  );
};

export const useApp = () => {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error('useApp must be used within AppProvider');
  return ctx;
};
