export interface ChunkAct {
  readonly id: string;
  readonly at: string;
  readonly kind: string;
  readonly person: string | undefined;
  readonly identity: string | undefined;
  readonly via: string | null;
}
