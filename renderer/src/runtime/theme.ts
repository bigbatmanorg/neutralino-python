// Wire theme (from Python's normalize_theme) -> Mantine theme override.
// Shared by the page provider (main.tsx) and nested theme scopes.
import { createTheme, type MantineThemeOverride } from '@mantine/core';
import type { Props } from './store';

export function buildTheme(t: Props): MantineThemeOverride {
  const o: Record<string, unknown> = {};
  if (t.primaryColor) o.primaryColor = t.primaryColor;
  if (t.radius !== undefined) o.defaultRadius = t.radius;
  if (t.fontFamily) o.fontFamily = t.fontFamily;
  if (t.fontFamilyMonospace) o.fontFamilyMonospace = t.fontFamilyMonospace;
  if (t.colors) o.colors = t.colors;
  if (t.spacing) o.spacing = t.spacing;
  if (t.fontSizes) o.fontSizes = t.fontSizes;
  if (t.reducedMotion !== undefined) o.respectReducedMotion = t.reducedMotion;
  return createTheme(o as MantineThemeOverride);
}
