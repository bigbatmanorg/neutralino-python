// Application-owned compiled React component (P05.02): hooks, the renderer's
// Mantine theme and provider, Python commands through onCommand, a render
// error on request (contained by the boundary, reported to Python).
import { useEffect, useRef, useState } from 'react';
import { Badge, Button, Group, useMantineTheme } from '@mantine/core';
import { useDisclosure } from '@mantine/hooks';

function Probe({ props, emit, onCommand }) {
  const theme = useMantineTheme();
  const [count, setCount] = useState(props.start ?? 0);
  const [open, { toggle }] = useDisclosure(false);
  const [broken, setBroken] = useState(false);
  const latest = useRef({ count, open });
  latest.current = { count, open };
  useEffect(() => {
    onCommand((name, data) => {
      if (name === 'get') return { ...latest.current, primary: theme.primaryColor, label: props.label };
      if (name === 'add') {
        setCount((c) => c + data);
        return null;
      }
      if (name === 'break') {
        setBroken(true);
        return null;
      }
      throw new Error(`unknown command ${name}`);
    });
    return () => onCommand(null);
  }, [onCommand, theme.primaryColor, props.label]);
  if (broken) throw new Error('render boom');
  return (
    <Group className="react-probe" data-primary={theme.primaryColor} data-open={String(open)}>
      <Badge className="react-probe-label">{props.label}</Badge>
      <Button
        className="react-probe-btn"
        onClick={() => {
          toggle();
          setCount(count + 1);
          emit('inc', { count: count + 1 });
        }}
      >
        {count}
      </Button>
    </Group>
  );
}

window.NeutralinoUI.registerReactComponent('react-probe', Probe);
