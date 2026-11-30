(function () {
  'use strict';

  const limit = 4.5;
  const seed = [
    { time: '06:00', value: 2.0 }, { time: '08:00', value: 2.1 },
    { time: '10:00', value: 2.0 }, { time: '12:00', value: 2.2 }
  ];
  let readings = seed.slice();
  const rows = document.getElementById('rows');
  const chart = document.getElementById('trend');
  const result = document.getElementById('result');
  const input = document.getElementById('val');

  function render() {
    rows.innerHTML = readings.map(({ time, value }) => {
      const out = value > limit;
      return '<tr><td>' + time + '</td><td class="' + (out ? 'out' : '') + '">' +
        value.toFixed(1) + '</td><td class="state' + (out ? ' out' : '') + '">' +
        (out ? 'Out of range' : 'OK') + '</td></tr>';
    }).join('');

    // Keep the normal chart scale near 8 mm/s and expand for higher values.
    const ceiling = Math.max(8, ...readings.map(reading => reading.value));
    const y = value => (86 - value * 76 / ceiling).toFixed(1);
    const x = index => (12 + index * 296 / (readings.length - 1)).toFixed(1);
    const points = readings.map(({ value }, index) => x(index) + ',' + y(value)).join(' ');
    const latest = readings[readings.length - 1].value;
    chart.innerHTML =
      '<rect x="0" y="' + y(limit) + '" width="320" height="' + (96 - y(limit)) +
        '" fill="var(--brand)" opacity=".12"/>' +
      '<line x1="0" x2="320" y1="' + y(limit) + '" y2="' + y(limit) +
        '" stroke="var(--brand)" stroke-dasharray="4 4"/>' +
      '<polyline points="' + points + '" fill="none" stroke="var(--ink)" stroke-width="2"/>' +
      '<circle cx="308" cy="' + y(latest) + '" r="5" fill="' +
        (latest > limit ? 'var(--alarm)' : 'var(--brand)') + '"/>';
    chart.setAttribute('aria-label', 'Latest vibration reading ' + latest.toFixed(1) +
      ' mm/s. Limit ' + limit.toFixed(1) + ' mm/s.');
  }

  function logReading() {
    const text = input.value.trim().replace(',', '.');
    const value = Number(text);
    if (!/^\d*(?:\.\d+)?$/.test(text) || !text || value < 0 || value > 10) {
      result.className = 'result';
      result.textContent = 'Enter a number between 0 and 10.';
      input.setAttribute('aria-invalid', 'true');
      return;
    }

    input.removeAttribute('aria-invalid');
    const now = new Date();
    const time = ('0' + now.getHours()).slice(-2) + ':' + ('0' + now.getMinutes()).slice(-2);
    readings.push({ time, value });
    if (readings.length > 8) readings.shift();
    render();
    // Keep the displayed value precise enough to explain a flag near the limit.
    const display = value > limit && value.toFixed(1) === limit.toFixed(1)
      ? String(value) : value.toFixed(1);
    if (value > limit) {
      result.className = 'result alarm';
      const label = document.createElement('b');
      label.textContent = 'Out of range:';
      result.textContent = ' ' + display + ' mm/s is above the 4.5 mm/s limit. ' +
        'Logentra flags it and lists it as unacknowledged until someone adds a note. ' +
        'If an auto-create rule is on for this equipment and parameter, a work order can open.';
      result.prepend(label);
    } else {
      result.className = 'result ok';
      result.textContent = 'Logged ' + display + ' mm/s. Within limits.';
    }
  }

  document.getElementById('log').addEventListener('click', logReading);
  input.addEventListener('keydown', event => {
    if (event.key === 'Enter' && !event.isComposing) logReading();
  });
  document.querySelectorAll('.try button').forEach(button => {
    button.addEventListener('click', () => {
      input.value = button.dataset.v;
      input.removeAttribute('aria-invalid');
      input.focus();
    });
  });
  document.getElementById('reset').addEventListener('click', () => {
    readings = seed.slice();
    input.value = '2.1';
    input.removeAttribute('aria-invalid');
    result.className = 'result';
    result.textContent = '';
    render();
  });

  const tablist = document.getElementById('install-tabs');
  const tabs = Array.from(tablist.querySelectorAll('button'));
  tablist.setAttribute('role', 'tablist');
  tablist.setAttribute('aria-label', 'Install by operating system');
  tabs.forEach(tab => {
    const panel = document.getElementById(tab.dataset.panel);
    tab.setAttribute('role', 'tab');
    tab.setAttribute('aria-controls', panel.id);
    panel.setAttribute('role', 'tabpanel');
    panel.setAttribute('aria-labelledby', tab.id);
    tab.addEventListener('click', () => activateTab(tab));
  });

  function activateTab(active) {
    tabs.forEach(tab => {
      tab.tabIndex = tab === active ? 0 : -1;
      tab.setAttribute('aria-selected', String(tab === active));
      document.getElementById(tab.dataset.panel).hidden = tab !== active;
    });
  }

  tablist.addEventListener('keydown', event => {
    const current = tabs.indexOf(event.target);
    const destinations = {ArrowLeft: current - 1, ArrowRight: current + 1, Home: 0, End: tabs.length - 1};
    if (!Object.hasOwn(destinations, event.key)) return;
    event.preventDefault();
    const next = tabs[(destinations[event.key] + tabs.length) % tabs.length];
    activateTab(next);
    next.focus();
  });
  activateTab(tabs[0]);
  tablist.hidden = false;

  document.querySelectorAll('.cmd').forEach(block => {
    const copy = block.querySelector('button');
    const commands = block.querySelector('pre');
    const status = block.nextElementSibling;
    copy.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(commands.textContent);
        status.textContent = 'Commands copied.';
      } catch {
        commands.focus();
        const selection = window.getSelection();
        const range = document.createRange();
        range.selectNodeContents(commands);
        selection.removeAllRanges();
        selection.addRange(range);
        status.textContent = 'Commands selected. Copy them using your browser or keyboard.';
      }
    });
    copy.hidden = false;
  });

  render();
  document.getElementById('demo-controls').hidden = false;
}());
