export interface RunAsCurrent {
  readonly kind: string;
  readonly identity: { readonly identity_id: string; readonly name: string } | null;
}

/** An explicit selection. Unset leaves the hub's default in force. */
export interface RunAsSelection {
  readonly kind: 'builder' | 'person' | 'identity';
  readonly identity_id?: string | null;
}
