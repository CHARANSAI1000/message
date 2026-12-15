import { CloudSun, MapPin, MessageCircle, Phone, Settings, ShieldCheck, Users } from 'lucide-react';
import type { Tab } from '../../shared/types';
import { Avatar } from '../../shared/ui/Avatar';
import { LogoMark } from '../../shared/ui/Logo';

const ITEMS = [
  { id: 'chats', label: 'Chats', Icon: MessageCircle },
  { id: 'calls', label: 'Calls', Icon: Phone },
  { id: 'contacts', label: 'Contacts', Icon: Users },
  { id: 'weather', label: 'Weather', Icon: CloudSun },
  { id: 'devices', label: 'Devices', Icon: MapPin },
  { id: 'admin', label: 'Admin', Icon: ShieldCheck },
  { id: 'settings', label: 'Settings', Icon: Settings },
] as const;

/** Vertical rail on desktop; becomes the bottom tab bar on phones (CSS). */
export function NavRail({ active, me, onChange, visible }: {
  active: Tab; me: { id: string; username: string; avatar_version: number | null }; onChange: (t: Tab) => void;
  /** Tabs to show (services switched off by the admin, and Admin for non-admins, are left out). */
  visible: ReadonlySet<Tab>;
}) {
  return (
    <nav className="rail" aria-label="Main">
      <span className="logo"><LogoMark size={40} /></span>
      <div className="rail-nav">
        {ITEMS.filter(({ id }) => visible.has(id)).map(({ id, label, Icon }) => (
          <button key={id} className={`rail-item ${active === id ? 'active' : ''}`} onClick={() => onChange(id)}
            aria-current={active === id ? 'page' : undefined}>
            <Icon size={21} strokeWidth={active === id ? 2.3 : 1.9} />
            {label}
          </button>
        ))}
      </div>
      <div className="rail-spacer" />
      <button className="rail-me" onClick={() => onChange('settings')} title={`Signed in as ${me.username}`} aria-label="Your profile">
        <Avatar name={me.username} size="sm" userId={me.id} version={me.avatar_version} />
      </button>
    </nav>
  );
}
