import { Activity, BatteryCharging, Gauge, Save, Sun, Zap } from 'lucide-react';
import { useState, type FormEvent } from 'react';
import { friendlyError, weatherApi } from '../api';
import { dash, ErrorBox, Metric, Page, Panel } from '../components/ui';
import { useLoad, useWx } from '../context';
import type { SimulationConfig } from '../types';

const FIELDS: [keyof SimulationConfig, string, string][] = [
  ['panel_watts', 'Panel wattage (W)', '1'],
  ['battery_capacity_wh', 'Battery capacity (Wh)', '1'],
  ['system_efficiency', 'System efficiency (0–1)', '0.01'],
  ['daily_consumption_wh', 'Daily consumption (Wh)', '1'],
];

export default function IoTPage() {
  const { config: saved, setConfig: setSaved } = useWx();
  const [config, setConfig] = useState<SimulationConfig>(saved);
  const [saveError, setSaveError] = useState('');
  const [saving, setSaving] = useState(false);
  const [savedNote, setSavedNote] = useState(false);
  // Telemetry follows the saved config, not every keystroke.
  const { data, error } = useLoad(() => weatherApi.iot(saved.panel_watts, saved.battery_capacity_wh), [saved.panel_watts, saved.battery_capacity_wh]);

  const change = (key: keyof SimulationConfig, value: number) => { setConfig((c) => ({ ...c, [key]: value })); setSavedNote(false); };
  async function save(e: FormEvent) {
    e.preventDefault();
    setSaveError(''); setSaving(true);
    try {
      const stored = await weatherApi.saveSimulationConfig(config);
      const next = stored && typeof stored.panel_watts === 'number' ? stored : config;
      setConfig(next); setSaved(next); setSavedNote(true);
    } catch (err) {
      setSaveError(friendlyError(err, 'Unable to save configuration'));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Page title="Virtual IoT monitoring" subtitle="All values on this screen are software simulations">
      <ErrorBox error={error || saveError} />
      <Panel title="SIMULATED telemetry" subtitle={data?.recorded_at || 'Generating sample'}>
        <div className="metric-grid metric-grid-tight">
          <Metric label="Panel output" value={dash(data?.panel.estimated_power_w, ' W')} detail="SIMULATED" icon={<Sun />} />
          <Metric label="Battery charge" value={dash(data?.battery.state_of_charge_pct, '%')} detail="SIMULATED" icon={<BatteryCharging />} />
          <Metric label="Stored energy" value={dash(data?.battery.estimated_energy_wh, ' Wh')} detail="SIMULATED" icon={<Activity />} />
          <Metric label="Battery voltage" value={dash(data?.battery.voltage_v, ' V')} detail="SIMULATED" icon={<Zap />} />
          <Metric label="System state" value={data?.state || '—'} detail="SIMULATED charging model" icon={<Gauge />} />
          <Metric label="Daily consumption" value={`${saved.daily_consumption_wh} Wh`} detail="SIMULATED assumption" icon={<Activity />} />
        </div>
        {data?.note && <p className="notice">{data.note}</p>}
      </Panel>
      <Panel title="Simulation configuration" subtitle="Adjust the virtual system parameters. Saved to your account and used for solar estimates and reports.">
        <form className="config-form" onSubmit={save}>
          {FIELDS.map(([key, label, step]) => (
            <label key={key}>{label}
              <input type="number" step={step} min="0" max={key === 'system_efficiency' ? 1 : undefined} required value={config[key]} onChange={(e) => change(key, Number(e.target.value))} />
            </label>
          ))}
          <button className="primary" type="submit" disabled={saving}><Save size={16} />{saving ? 'Saving…' : 'Save simulation'}</button>
          {savedNote && <span className="muted">Saved to your account.</span>}
        </form>
      </Panel>
    </Page>
  );
}
