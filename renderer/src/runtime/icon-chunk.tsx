// The icon registry chunk: statically imports the curated Tabler icons, so it is
// split off the main bundle and loaded lazily (see icons.tsx).
import type { IconProps } from '@tabler/icons-react';
import { ICONS } from '../generated/icon-registry';

export const FALLBACK_ICON = 'help-circle';

export default function IconChunk({ name, ...rest }: IconProps & { name: string }) {
  const known = Object.prototype.hasOwnProperty.call(ICONS, name);
  const C = ICONS[known ? name : FALLBACK_ICON]!;
  return <C data-icon={known ? name : 'unknown'} {...rest} />;
}
