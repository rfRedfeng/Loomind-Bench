import type { ComponentType } from 'react';
export type Schema = Record<string, unknown>;
export type ComponentInstance = { id: string; type: string; bind?: string; props?: Record<string, unknown>; autoHeight?: boolean; heightModes?: ('fixed' | 'auto')[]; defaultSize?: [number, number]; minSize?: [number, number]; maxSize?: [number, number | null]; autoMaxHeight?: number | null };
export type PageDefinition = { id: string; route: string; label: string; purpose?: string; when?: string; formatVersion: number; schemaVersion: number; revision: string; schema: Schema; components: ComponentInstance[] };
export type GridBox = { id: string; x: number; y: number; w: number; h: number; hidden?: boolean };
export type PageLayout = { revision: string; desktop: GridBox[] | import('./regions').Regions; mobile: GridBox[] | import('./regions').Regions };
export type PagePayload = { project_gallery?: boolean; id: string; label: string; route: string; definition?: PageDefinition; data: unknown; revision: number; config_revision?: string; bindings?: Record<string, Record<string, string>>; layout: PageLayout; layout_revision: number; capabilities: { writeData: boolean; saveLayout: boolean } };
export type PageEntry = { legacy_view?: boolean; id: string; route: string; label: string; kind: 'dashboard' | 'legacy' | 'system' };
export type ComponentProps = {
  /** Every input declared in binding.json, resolved. Single-input components
   *  find theirs under `data`; multi-input ones read `inputs.completed` etc. */
  inputs: Record<string, unknown>;
  /** inputs.data — kept so the twelve existing components need no change. */
  data: unknown;
  config: Record<string, unknown>;
  autoHeight?: boolean;
  refresh: () => void;
  reload: () => void;
  writeData?: (data: unknown) => Promise<void>;
};
export type ComponentRegistration = {
  id: string;
  name?: string;
  version?: string;
  description?: string;
  dataSchema: Schema;
  /** Declared inputs, keyed by the name used in binding.json. A component that
   *  only reads `data` declares just that one. */
  inputs?: Record<string, Schema>;
  defaultSize?: [number, number];
  minSize?: [number, number];
  maxSize?: [number, number | null];
  heightModes?: ('fixed' | 'auto')[];
  defaultHeightMode?: 'fixed' | 'auto';
  autoMaxHeight?: number | null;
  inputAlternatives?: string[][];
  configFields?: Record<string, {label: string; type?: 'string' | 'number' | 'json' | 'boolean'; options?: string[]}>;
  render: ComponentType<ComponentProps>;
};
