// A compiled React component built against the renderer's shared React and
// Mantine (externalized: the page import map resolves them).
import { useState } from 'react';
import { Button, useMantineTheme } from '@mantine/core';
import { useCounter } from '@mantine/hooks';

function Widget({ props, emit }) {
  const [n, setN] = useState(props.start ?? 0);
  const [hookCount, h] = useCounter(0);
  const theme = useMantineTheme();
  return (
    <div className="react-widget" data-primary={theme.primaryColor} data-hook={hookCount}>
      <Button className="react-widget-btn" onClick={() => { setN(n + 1); h.increment(); emit('inc', { n: n + 1 }); }}>
        {props.label ?? 'React'} {n}
      </Button>
    </div>
  );
}

window.NeutralinoUI.registerReactComponent('react-widget', Widget);
