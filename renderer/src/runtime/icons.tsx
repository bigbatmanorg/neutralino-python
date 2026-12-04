// Named icons backed by the locally bundled Tabler registry (no CDN, works offline).
// The registry is a lazy chunk: pages without icons never load it.
import { lazy, Suspense, type CSSProperties } from 'react';
import { getThemeColor, useMantineTheme } from '@mantine/core';

const Chunk = lazy(() => import('./icon-chunk'));

export interface NamedIconProps {
  name: string;
  size?: number | string;
  color?: string;
  stroke?: number;
  style?: CSSProperties;
  label?: string;
  id?: string;
}

/** Renders registry icon `name`; unknown names show a placeholder icon. */
export function NamedIcon({ name, size = '1em', color, stroke, style, label, id }: NamedIconProps) {
  const theme = useMantineTheme();
  const css = color ? getThemeColor(color, theme) : undefined;
  const box: CSSProperties = { display: 'inline-block', width: size, height: size, flex: 'none', ...style };
  return (
    <Suspense fallback={<span aria-hidden style={box} data-icon-loading="" />}>
      <Chunk
        name={name}
        size={size}
        color={css}
        stroke={stroke}
        style={style}
        aria-hidden={label ? undefined : true}
        aria-label={label}
        role={label ? 'img' : undefined}
        data-ui-id={id}
      />
    </Suspense>
  );
}
