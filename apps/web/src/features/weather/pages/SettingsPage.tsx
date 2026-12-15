import { Page, Panel } from '../components/ui';
import { useWx } from '../context';

export default function SettingsPage() {
  const { location, config, goTo } = useWx();
  return (
    <Page title="Settings" subtitle="Your selected location and module preferences">
      <Panel title="Selected location" subtitle="Used by every section of this module">
        <p className="notice">
          {location ? `${location.name} · ${location.latitude}, ${location.longitude}${location.is_default ? ' · default' : ''}` : 'No saved location yet — showing Hyderabad, India.'}
        </p>
        <div className="row-actions settings-actions"><button type="button" onClick={() => goTo('locations')}>Manage locations</button></div>
      </Panel>
      <Panel title="Solar system" subtitle="Panel size and battery used for estimates, reports and the virtual IoT feed">
        <p className="notice">Panel {config.panel_watts} W · battery {config.battery_capacity_wh} Wh · efficiency {config.system_efficiency} · consumption {config.daily_consumption_wh} Wh/day</p>
        <div className="row-actions settings-actions"><button type="button" onClick={() => goTo('iot')}>Edit simulation</button></div>
      </Panel>
      <Panel title="Service status" subtitle="Connection details are managed by the app administrator">
        <p className="notice">Weather and warning information may be unavailable when a service is disconnected. Missing information does not mean conditions are safe. Follow local authorities for emergency instructions.</p>
        <p className="notice">The cyclone monitor checks once a minute while this module is open and the tab is visible. It stops when you leave the module.</p>
      </Panel>
    </Page>
  );
}
