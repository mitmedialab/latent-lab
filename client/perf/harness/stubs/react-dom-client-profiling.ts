// react-dom/client stand-in that routes createRoot through the profiling
// build, so <React.Profiler onRender> fires in a production bundle.
// `react-dom` itself is aliased to `react-dom/profiling` in vite.config.mjs.
import * as ReactDOM from 'react-dom';

export const createRoot = (ReactDOM as any).createRoot;
export const hydrateRoot = (ReactDOM as any).hydrateRoot;
export default ReactDOM;
