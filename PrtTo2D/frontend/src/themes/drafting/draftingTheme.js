import { defineTheme } from '@astryxdesign/core/theme';
import { neutralTheme } from '@astryxdesign/theme-neutral/built';

// "Astryx Neutral — Drawing Studio" (design reference): monochrome surfaces and hairlines so CAD face colours,
// linework and tolerance data stand out; mint green for the one primary action, semantic colours for status only.
const background = '#FAFAFA';
const surface = '#FFFFFF';
const containerLow = '#F4F4F5';
const containerHigh = '#E4E4E7';
const onSurface = '#18181B';
const onSurfaceVariant = '#52525B';
const outline = '#71717A';
const outlineVariant = '#E4E4E7';
const primary = '#86EFAC';
const onPrimary = '#052E16';
const primaryContainer = '#4ADE80';
const success = '#15803D'; // also the readable green for accent text and icons (on white 5.0:1)
const successContainer = '#DCFCE7';
const warning = '#B45309';
const warningContainer = '#FEF3C7';
const info = '#0369A1';
const infoContainer = '#E0F2FE';
const error = '#DC2626';
const errorContainer = '#FEE2E2';

export const colorModes = ['light'];

export const draftingTheme = defineTheme({
  name: 'drafting',
  extends: neutralTheme,
  typography: {
    scale: { base: 13, ratio: 1.2 },
    body: { family: 'Inter', fallbacks: '"Segoe UI", Roboto, Helvetica, Arial, sans-serif' },
    heading: { family: 'DM Sans', fallbacks: '"Segoe UI", Helvetica, Arial, sans-serif' },
    code: { family: 'Fira Code', fallbacks: 'Consolas, "Liberation Mono", monospace' },
  },
  radius: { base: 8, multiplier: 1.5 }, // curved 8–24px corners
  tokens: {
    '--color-background-body': background,
    '--color-background-surface': surface,
    '--color-background-card': surface,
    '--color-background-popover': surface,
    '--color-background-muted': containerLow,

    '--color-accent': primary,
    '--color-accent-muted': successContainer,
    '--color-text-accent': success,
    '--color-icon-accent': success,
    '--color-on-accent': onPrimary,

    '--color-text-primary': onSurface,
    '--color-text-secondary': onSurfaceVariant,
    '--color-icon-primary': onSurface,
    '--color-icon-secondary': onSurfaceVariant,

    '--color-success': success,
    '--color-text-success': success,
    '--color-icon-success': success,
    '--color-success-muted': successContainer,
    '--color-warning': warning,
    '--color-text-warning': warning,
    '--color-icon-warning': warning,
    '--color-warning-muted': warningContainer,
    '--color-info': info,
    '--color-text-info': info,
    '--color-icon-info': info,
    '--color-info-muted': infoContainer,
    '--color-error': error,
    '--color-text-error': error,
    '--color-icon-error': error,
    '--color-error-muted': errorContainer,

    '--color-border': outlineVariant,
    '--color-border-emphasized': outline,
    '--color-border-control': containerHigh,
  },
  components: {
    // The one primary action is mint with dark green text, like "Upload STEP assembly" in the reference.
    button: {
      'variant:primary': { backgroundColor: primary, color: onPrimary },
      'variant:secondary': { backgroundColor: surface, borderWidth: '1px', borderStyle: 'solid', borderColor: outlineVariant },
    },
    'segmented-control': { base: { backgroundColor: containerLow, borderWidth: '1px', borderStyle: 'solid', borderColor: outlineVariant } },
    'segmented-control-item': { selected: { backgroundColor: primary, color: onPrimary } },
    // Selected part: a container-low row with a primary-container edge.
    item: { selected: { backgroundColor: containerLow, boxShadow: `inset 3px 0 0 ${primaryContainer}` } },
  },
});
