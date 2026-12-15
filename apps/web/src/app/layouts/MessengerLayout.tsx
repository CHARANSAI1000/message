import { WifiOff } from 'lucide-react';
import { lazy, Suspense, useEffect, useMemo, useState } from 'react';
import { usersApi } from '../../features/messenger/api/users.api';
import { platformApi, type Features } from '../../features/admin/api';
import { Alert } from '../../shared/ui/Alert';
import { CallOverlay } from '../../features/messenger/components/CallOverlay';
import { DeviceAgentOverlay } from '../../features/devices/components/DeviceAgentOverlay';
import { NavRail } from './NavRail';
import { useMessenger } from '../../features/messenger/hooks/useMessenger';
import { CallsPage } from '../../features/messenger/pages/CallsPage';
import { ChatsPage } from '../../features/messenger/pages/ChatsPage';
import { ContactsPage } from '../../features/messenger/pages/ContactsPage';
import { ConversationPage } from '../../features/messenger/pages/ConversationPage';
import { EmptyConversation } from '../../features/messenger/pages/EmptyConversation';
import { SettingsPage } from '../../features/settings/SettingsPage';
import { CallEngine, type CallView } from '../../features/messenger/services/calls';
import { DeviceAgent } from '../../features/devices/services/deviceAgent';
import { registerNativePush } from '../../shared/lib/native';
import { refreshPushSubscription, registerServiceWorker } from '../../shared/lib/push';
import { Realtime } from '../../shared/lib/realtime';
import { unlockAudio } from '../../shared/lib/sounds';
import type { Vault } from '../../features/messenger/services/vault';
import { MODULE_TABS, type Me, type Tab, type User } from '../../shared/types';

// Platform modules load on first use, so the messenger stays small and fast to open.
const WeatherApp = lazy(() => import('../../features/weather/WeatherApp'));
const AdminPage = lazy(() => import('../../features/admin/AdminPage').then((m) => ({ default: m.AdminPage })));
const DevicesPage = lazy(() => import('../../features/devices/DevicesPage').then((m) => ({ default: m.DevicesPage })));

/**
 * Desktop: nav rail | list pane (chats, calls or contacts) | main pane (conversation / settings).
 * Phone: one pane at a time; `data-view` tells the CSS which one.
 */
export function MessengerLayout({ vault, onSignedOut }: { vault: Vault; onSignedOut: () => void }) {
  const [tab, setTab] = useState<Tab>('chats');
  const [openPeer, setOpenPeer] = useState<string | null>(null);
  const [me, setMe] = useState<Me>(vault.me);
  const [, setConnected] = useState(false);
  const [call, setCall] = useState<CallView | null>(null);
  const [callError, setCallError] = useState('');

  const [rt, setRt] = useState<Realtime | null>(null);
  const [engine, setEngine] = useState<CallEngine | null>(null);
  // Create the socket + call engine in an effect so mount/unmount/remount (React StrictMode) is clean.
  const [agent, setAgent] = useState<DeviceAgent | null>(null);
  useEffect(() => {
    const realtime = new Realtime(setConnected);
    const calls = new CallEngine(vault, realtime, setCall);
    // Find My Device runs on every signed-in device (only reports if the owner turned it on here).
    const finder = new DeviceAgent(realtime);
    void finder.start();
    setRt(realtime);
    setEngine(calls);
    setAgent(finder);
    return () => { calls.dispose(); finder.dispose(); realtime.close(); };
  }, [vault]);
  // Who is typing to me right now (for the chat list).
  const [typingPeers, setTypingPeers] = useState<Record<string, number>>({});
  useEffect(() => {
    if (!rt) return;
    return rt.on('typing', (e) => {
      const from = String(e.from);
      setTypingPeers((t) => {
        const next = { ...t };
        if (e.state) next[from] = Date.now() + 6000; else delete next[from];
        return next;
      });
    });
  }, [rt]);

  useEffect(() => {
    void registerNativePush().catch(() => undefined);
    void registerServiceWorker()?.then(() => refreshPushSubscription()).catch(() => undefined);
    const unlock = () => unlockAudio();
    window.addEventListener('pointerdown', unlock, { once: true });
    return () => window.removeEventListener('pointerdown', unlock);
  }, []);

  // Which platform services are on (the admin can switch them off; updates live).
  const [features, setFeatures] = useState<Features | null>(null);
  useEffect(() => {
    const load = () => { void platformApi.features().then(setFeatures).catch(() => undefined); };
    load();
    const off = rt?.on('features_changed', load);
    const poll = window.setInterval(() => { if (!document.hidden) load(); }, 60_000);
    return () => { off?.(); window.clearInterval(poll); };
  }, [rt]);
  const visible = useMemo(() => {
    const on = (k: keyof Features) => !features || features[k];
    const tabs: Tab[] = [];
    if (on('messenger')) tabs.push('chats', 'calls', 'contacts');
    if (on('weather')) tabs.push('weather');
    if (on('devices')) tabs.push('devices');
    if (me.role === 'admin') tabs.push('admin');
    tabs.push('settings');
    return new Set(tabs);
  }, [features, me.role]);
  // If the open tab was just switched off, move to the first available one.
  useEffect(() => {
    if (!visible.has(tab)) setTab([...visible][0] ?? 'settings');
  }, [visible, tab]);

  const state = useMessenger(vault, rt, onSignedOut, openPeer);

  const openChat = (user: User) => {
    state.rememberUsers([user]);
    setOpenPeer(user.id);
    if (tab === 'settings' || MODULE_TABS.includes(tab)) setTab('chats');
  };

  const changeTab = (next: Tab) => {
    setTab(next);
    if (next === 'settings' || MODULE_TABS.includes(next)) setOpenPeer(null);
  };

  const startCall = async (peerId: string, video: boolean) => {
    setCallError('');
    try {
      const peer = state.users[peerId] ?? await usersApi.get(peerId);
      if (!engine) throw new Error('Still connecting — try again in a moment');
      await engine.start(peer, video);
    } catch (e) {
      setCallError(e instanceof Error ? e.message : 'Could not start the call');
    }
  };

  const updateMe = (next: Me) => {
    vault.setMe(next);
    setMe({ ...vault.me });
  };

  const peer = openPeer ? state.users[openPeer] : undefined;
  const isModule = MODULE_TABS.includes(tab);
  const mode = isModule ? 'module' : tab === 'settings' ? 'settings' : peer ? 'chat' : 'list';
  const view = mode === 'list' ? 'list' : 'main';
  const inCall = call !== null;

  return (
    <div className="app" data-mode={mode} data-view={view}>
      <NavRail active={tab} me={me} onChange={changeTab} visible={visible} />

      <section className="list-pane" aria-label={tab}>
        {state.offline && <div className="offline"><WifiOff size={14} /> Reconnecting…</div>}
        {tab === 'contacts' ? (
          <ContactsPage contacts={state.contacts} blocked={state.blocked} activePeer={openPeer} onOpen={openChat} onChanged={state.refreshContacts} myId={me.id} />
        ) : tab === 'calls' ? (
          <CallsPage userId={me.id} users={state.users} inCall={inCall} onCall={(id, video) => void startCall(id, video)} />
        ) : (
          <ChatsPage threads={state.threads} users={state.users} activePeer={openPeer} onOpen={setOpenPeer} onNewChat={() => changeTab('contacts')}
            typing={Object.keys(typingPeers).filter((id) => typingPeers[id] > Date.now())} />
        )}
      </section>

      <section className="main-pane">
        {callError && <div className="call-error"><Alert kind="error">{callError}</Alert></div>}
        {isModule
          ? <Suspense fallback={<div className="module-loading"><div className="spinner" role="status" aria-label="Loading" /></div>}>
              {tab === 'weather' ? <WeatherApp /> : tab === 'admin' ? <AdminPage /> : <DevicesPage me={me} agent={agent} rt={rt} />}
            </Suspense>
          : tab === 'settings'
          ? <SettingsPage vault={vault} me={me} onMeChange={updateMe} onSignedOut={onSignedOut} />
          : peer
            ? <ConversationPage
                key={peer.id}
                vault={vault}
                peer={peer}
                messages={state.messages.filter((m) => m.peerId === peer.id)}
                blocked={state.blocked.has(peer.id)}
                onBack={() => setOpenPeer(null)}
                onSent={(m) => state.addMessages([m])}
                onPeerRefreshed={(u) => state.rememberUsers([u])}
                onHide={state.hide}
                onCall={(video) => void startCall(peer.id, video)}
                inCall={inCall}
                rt={rt}
              />
            : <EmptyConversation onNewChat={() => changeTab('contacts')} />}
      </section>

      {call && engine && <CallOverlay call={call} engine={engine} />}
      {agent && <DeviceAgentOverlay agent={agent} />}
    </div>
  );
}
