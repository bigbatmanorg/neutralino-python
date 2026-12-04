// A React custom component compiled against the renderer's shared React and
// Mantine (they stay external: the page's import map provides them).
import { useState } from 'react';
import { Button, Group, Text } from '@mantine/core';

function ReactCounter({ props, emit }) {
  const [value, setValue] = useState(props.start ?? 0);
  return (
    <Group className="react-counter" gap="sm">
      <Button
        className="react-counter-button"
        onClick={() => {
          const next = value + 1;
          setValue(next);
          emit('changed', { value: next });
        }}
      >
        {props.label ?? 'Increment'}
      </Button>
      <Text className="react-counter-value">{value}</Text>
    </Group>
  );
}

window.NeutralinoUI.registerReactComponent('react-counter', ReactCounter);
