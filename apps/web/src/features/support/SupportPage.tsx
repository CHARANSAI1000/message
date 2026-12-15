import { Ban, CircleCheck, LifeBuoy, Mail, PowerOff, Send } from 'lucide-react';
import { useEffect, useState, type FormEvent } from 'react';
import { Alert } from '../../shared/ui/Alert';
import { CodeInput } from '../../shared/ui/CodeInput';
import { Logo } from '../../shared/ui/Logo';
import { errorText } from '../../shared/lib/format';
import { supportApi, takeFragment, type CaseForm } from './support.api';
import './support.css';

/** Read once when the page loads (and wiped from the address bar), so the token never stays in history. */
const CANCEL_TOKEN = takeFragment('cancel');

type View =
  | { k: 'form' }
  | { k: 'code'; ref: string }
  | { k: 'done'; ref: string }
  | { k: 'cancel' };

const EMPTY: CaseForm = { identifier: '', device_name: '', last_used: '', fir_number: '', contact_email: '' };

/** Public page: "My phone was lost or stolen and I can't sign in". Works signed out. */
export default function SupportPage() {
  const [view, setView] = useState<View>(CANCEL_TOKEN !== null ? { k: 'cancel' } : { k: 'form' });

  return (
    <div className="support-page">
      <main className="support-wrap">
        <div className="support-top">
          <a href="/" aria-label="ForYou home"><Logo size={30} /></a>
          <a href="/">Sign in instead</a>
        </div>
        {view.k === 'cancel' && <CancelCase token={CANCEL_TOKEN ?? ''} onNew={() => setView({ k: 'form' })} />}
        {view.k === 'form' && <CaseFormView onOpened={(ref) => setView({ k: 'code', ref })} />}
        {view.k === 'code' && <CodeStep caseRef={view.ref} onDone={() => setView({ k: 'done', ref: view.ref })} />}
        {view.k === 'done' && <Done caseRef={view.ref} />}
        {view.k !== 'cancel' && <Guidance />}
      </main>
    </div>
  );
}

function CaseFormView({ onOpened }: { onOpened: (ref: string) => void }) {
  const [form, setForm] = useState<CaseForm>(EMPTY);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const set = (key: keyof CaseForm) => (e: { target: { value: string } }) => setForm((f) => ({ ...f, [key]: e.target.value }));

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      const { case_ref } = await supportApi.open({ ...form, identifier: form.identifier.trim(), contact_email: form.contact_email.trim() });
      onOpened(case_ref);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <header>
        <p className="eyebrow">Support</p>
        <h1>My phone was lost or stolen</h1>
        <p className="text-2">
          If you can still sign in on any other phone or computer, you don't need support: sign in and open
          <strong> Find My Device</strong> to locate, ring, lock or erase it right away. Use this form only if the lost phone was
          the only device you were signed in on.
        </p>
      </header>
      <form className="card" onSubmit={(e) => void submit(e)}>
        <div className="card-body">
          <label className="field">
            <span>Your ForYou account email or username</span>
            <input className="input" required minLength={3} maxLength={254} autoCapitalize="none" spellCheck={false}
              autoComplete="username" value={form.identifier} onChange={set('identifier')} />
          </label>
          <div className="support-grid2">
            <label className="field">
              <span>Name of the lost device</span>
              <input className="input" required maxLength={60} placeholder="e.g. Asha's Pixel" value={form.device_name} onChange={set('device_name')} />
            </label>
            <label className="field">
              <span>Police complaint (FIR) number</span>
              <input className="input" required minLength={3} maxLength={60} value={form.fir_number} onChange={set('fir_number')} />
            </label>
          </div>
          <label className="field">
            <span>Roughly when and where was it last used?</span>
            <input className="input" maxLength={200} placeholder="e.g. Yesterday around 8 pm, Hyderabad" value={form.last_used} onChange={set('last_used')} />
          </label>
          <label className="field">
            <span>Contact email for this case</span>
            <input className="input" type="email" required maxLength={254} autoComplete="email" placeholder="An inbox you can open now"
              value={form.contact_email} onChange={set('contact_email')} />
            <span className="hint">We send the case reference here and, after verification, the private live-location link.</span>
          </label>
          {error && <Alert kind="error">{error}</Alert>}
          <div><button className="btn btn-primary" disabled={busy}><Send size={16} /> {busy ? 'Sending…' : 'Open a support case'}</button></div>
        </div>
      </form>
    </>
  );
}

function CodeStep({ caseRef, onDone }: { caseRef: string; onDone: () => void }) {
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const verify = async (value: string) => {
    if (value.length !== 6) return;
    setBusy(true);
    setError('');
    try {
      await supportApi.verifyCode(caseRef, value);
      onDone();
    } catch (err) {
      setError(errorText(err));
      setCode('');
    } finally {
      setBusy(false);
    }
  };

  const resend = async () => {
    setError('');
    try {
      await supportApi.resendCode(caseRef);
      setNotice('If the case matches an account, a new code is on its way to the account email.');
    } catch (err) {
      setError(errorText(err));
    }
  };

  return (
    <section className="card">
      <div className="card-header">
        <span className="card-icon"><Mail size={18} /></span>
        <div><h2>Enter the code we emailed to your account</h2>
          <p className="small text-3">Case reference <span className="mono">{caseRef}</span>, also sent to your contact email</p></div>
      </div>
      <div className="card-body">
        <p className="text-2">
          If the details match a ForYou account, we sent a 6-digit code to <strong>the email address of that account</strong> (not the
          contact email). Open that inbox — on a computer or a friend's phone — and enter the code here. It proves you own the account.
        </p>
        <form className="stack" onSubmit={(e) => { e.preventDefault(); void verify(code); }}>
          <CodeInput value={code} onChange={setCode} onComplete={(c) => void verify(c)} disabled={busy} />
          {notice && <Alert kind="info">{notice}</Alert>}
          {error && <Alert kind="error">{error}</Alert>}
          <div className="row-wrap">
            <button className="btn btn-primary" disabled={busy || code.length !== 6}>{busy ? 'Checking…' : 'Confirm code'}</button>
            <button type="button" className="btn btn-ghost" onClick={() => void resend()}>Send a new code</button>
          </div>
        </form>
        <p className="hint">Can't open the account's inbox? Support can't verify the case without it, and never changes account emails or passwords.</p>
      </div>
    </section>
  );
}

function Done({ caseRef }: { caseRef: string }) {
  return (
    <section className="card">
      <div className="card-header">
        <span className="card-icon"><CircleCheck size={18} /></span>
        <div><h2>Code confirmed</h2><p className="small text-3">Case reference</p></div>
      </div>
      <div className="card-body">
        <div className="support-ref">{caseRef}</div>
        <p className="text-2">
          Support now checks your account details and your FIR number. When everything matches, the case is verified and, for 24 hours,
          support can help with the device you named. You'll get emails at each step. Keep the case reference.
        </p>
      </div>
    </section>
  );
}

function CancelCase({ token, onNew }: { token: string; onNew: () => void }) {
  const [state, setState] = useState<{ k: 'working' } | { k: 'done'; ref: string; status: string } | { k: 'error'; msg: string }>({ k: 'working' });

  useEffect(() => {
    if (!token) { setState({ k: 'error', msg: "This cancel link isn't valid." }); return; }
    supportApi.cancel(token)
      .then((r) => setState({ k: 'done', ref: r.case_ref, status: r.status }))
      .catch((err) => setState({ k: 'error', msg: errorText(err) }));
  }, [token]);

  return (
    <section className="card">
      <div className="card-header">
        <span className="card-icon danger"><Ban size={18} /></span>
        <div><h2>Cancel a support case</h2><p className="small text-3">From the link in the email to your account</p></div>
      </div>
      <div className="card-body">
        {state.k === 'working' && <div className="spinner" role="status" aria-label="Cancelling" />}
        {state.k === 'error' && <Alert kind="error">{state.msg}</Alert>}
        {state.k === 'done' && (state.status === 'cancelled' ? (
          <>
            <Alert kind="success">Support case <span className="mono">{state.ref}</span> is cancelled. Support can't act on your devices for it.</Alert>
            <p className="text-2">
              If you didn't open this case, someone may know your username or email. Consider changing your password and checking
              your signed-in devices in Settings.
            </p>
          </>
        ) : (
          <Alert kind="info">Support case <span className="mono">{state.ref}</span> is already {state.status}. Nothing more to do.</Alert>
        ))}
        <div><button className="btn btn-ghost btn-sm" onClick={onNew}>Open a new support case instead</button></div>
      </div>
    </section>
  );
}

function Guidance() {
  return (
    <section className="card">
      <div className="card-header">
        <span className="card-icon"><LifeBuoy size={18} /></span>
        <div><h2>What happens next</h2><p className="small text-3">What support can and can't do</p></div>
      </div>
      <div className="card-body">
        <ol className="support-list">
          <li>We email the account's own address at once, with a link to cancel if it wasn't you.</li>
          <li>Verification needs all three: the code sent to the account email, account details that match, and your police complaint (FIR) number.</li>
          <li>Once verified, for 24 hours and only for the device you named, support can:
            <ul className="support-list">
              <li>send you a private link (to your contact email) showing the phone's live location on a map, valid 24 hours;</li>
              <li>turn on <strong>Lost mode</strong> with a message and a number to call;</li>
              <li>make it <strong>ring</strong>;</li>
              <li><strong>erase</strong> ForYou's data from it (it is signed out at once).</li>
            </ul>
          </li>
          <li>Support never recovers accounts, never signs anyone in, and never changes passwords or emails. Cases close after 7 days.</li>
        </ol>
        <Alert kind="warning">
          <span className="row"><PowerOff size={14} /> <strong>Not possible:</strong></span> switching a phone off remotely. Android and iPhone
          don't allow apps to do it, and a switched-off phone can't be located anyway.
        </Alert>
        <div>
          <h2>Block the phone on all Indian mobile networks</h2>
          <p className="text-2">
            Report it on <strong>Sanchar Saathi</strong> (CEIR), the Department of Telecommunications portal at
            <span className="mono"> sancharsaathi.gov.in</span>, using the phone's IMEI number (on the box or bill) and your FIR. The
            phone is then blocked on every network in India, and you can unblock it there if you get it back. Also ask your mobile
            operator to block the SIM and issue a replacement.
          </p>
        </div>
      </div>
    </section>
  );
}
