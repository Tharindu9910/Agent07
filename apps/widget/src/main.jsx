// Dev harness only. The shipped artifact is the custom element in
// widget-element.jsx; this renders the component directly for `npm run dev`.
import { render } from 'preact';
import App from './App';
import './index.css';

render(<App />, document.getElementById('root'));
