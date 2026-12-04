export interface ContractEntry {
  name: string;
  renderer: { adapter: string; component?: string; text?: string; extract?: string; [k: string]: unknown };
  props: Record<string, { kind: string; py: string }>;
  slots: string[];
  children: boolean;
  events: Record<string, string>;
  /** event name -> how the React callback args become the typed `value` payload */
  payloads?: Record<string, string>;
  value: { prop: string; sync?: string; event?: string } | null;
}
