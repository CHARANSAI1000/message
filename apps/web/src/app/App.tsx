import { Suspense, useEffect, useState } from 'react';
import { ApiError } from '../shared/api/client';
import { authApi } from '../features/auth/api';
import { AlertTriangle, Eraser, RotateCw } from 'lucide-react';
import { takeGoogleReturn } from '../features/auth/GoogleButton';
import { AuthLayout } from './layouts/AuthLayout';
import { CenteredLayout } from './layouts/CenteredLayout';
import { MessengerLayout } from './layouts/MessengerLayout';
import { AuthPage } from '../features/auth/AuthPage';
import { KeySetupPage } from '../features/auth/KeySetupPage';
import { standaloneRoute } from './routes';
import { ERASED_MARK } from '../shared/lib/localWipe';
import { Vault } from '../features/messenger/services/vault';
import type { Me } from '../shared/types';
import { errorText } from '../shared/lib/format';

type Phase =
  | { kind: 'loading' }
  | { kind: 'auth' }
  | { kind: 'keysetup'; vault: Vault }
  | { kind: 'ready'; vault: Vault }
  | { kind: 'fatal'; message: string }
  | { kind: 'erased' };

/** Top-level flow: standalone pages, or session check → sign in → encryption key → platform. */
export default function App() {
  const standalone = standaloneRoute(location.pathname);
  if (standalone) {
    return (
      <Suspense fallback={<CenteredLayout><div className="spinner" role="status" aria-label="Loading" /></CenteredLayout>}>
        <standalone.Page />
      </Suspense>
    );
  }
  return <PlatformApp />;
}

function PlatformApp() {
  // After a remote erase (Find My Device) the app reloads here with all local data already deleted.
  const [phase, setPhase] = useState<Phase>(() => location.hash === ERASED_MARK ? { kind: 'erased' } : { kind: 'loading' });

  const enter = async (me: Me) => {
    try {
      const vault = await Vault.open(me);
      if (!vault.hasKey && me.key_id === null) {
        await vault.createKey(); // first sign-in: create this browser's key automatically
        setPhase({ kind: 'ready', vault });
      } else {
        setPhase(vault.hasKey ? { kind: 'ready', vault } : { kind: 'keysetup', vault });
      }
    } catch (e) {
      setPhase({ kind: 'fatal', message: errorText(e, 'Could not open your encryption keys') });
    }
  };

  const googleReturn = takeGoogleReturn();

  useEffect(() => {
    if (location.hash === ERASED_MARK) return;
    if (googleReturn) { setPhase({ kind: 'auth' }); return; } // finish Google sign-in on the auth page
    authApi.me().then(enter).catch((e) => {
      setPhase(e instanceof ApiError && e.status === 401 ? { kind: 'auth' } : { kind: 'fatal', message: errorText(e) });
    });
  }, []);

  const signedOut = () => setPhase({ kind: 'auth' });

  switch (phase.kind) {
    case 'erased':
      return (
        <CenteredLayout>
          <div className="card">
            <div className="card-header">
              <span className="card-icon danger"><Eraser size={18} /></span>
              <h2>This device was erased</h2>
            </div>
            <div className="card-body">
              <p className="text-2">The account owner erased ForYou from this device with Find My Device. It has been signed out and its encryption keys and data were deleted.</p>
              <div><button className="btn btn-primary" onClick={() => { history.replaceState(null, '', '/'); setPhase({ kind: 'auth' }); }}>Sign in</button></div>
            </div>
          </div>
        </CenteredLayout>
      );
    case 'loading':
      return <CenteredLayout><div className="spinner" role="status" aria-label="Loading" /></CenteredLayout>;
    case 'fatal':
      return (
        <CenteredLayout>
          <div className="card">
            <div className="card-header">
              <span className="card-icon danger"><AlertTriangle size={18} /></span>
              <h2>Something went wrong</h2>
            </div>
            <div className="card-body">
              <p className="text-2">{phase.message}</p>
              <div><button className="btn btn-primary" onClick={() => location.reload()}><RotateCw size={16} /> Try again</button></div>
            </div>
          </div>
        </CenteredLayout>
      );
    case 'auth':
      return <AuthLayout><AuthPage onDone={enter} googleReturn={googleReturn} /></AuthLayout>;
    case 'keysetup':
      return (
        <CenteredLayout>
          <KeySetupPage vault={phase.vault} onDone={() => setPhase({ kind: 'ready', vault: phase.vault })} onSignOut={signedOut} />
        </CenteredLayout>
      );
    case 'ready':
      return <MessengerLayout vault={phase.vault} onSignedOut={signedOut} />;
  }
}
