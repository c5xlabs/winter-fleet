import type { Meta, StoryObj } from '@storybook/angular-vite';
import { ChunkPeople } from './chunk-people';

const at = '2026-07-13T12:00:00Z';
const meta: Meta<ChunkPeople> = {
  title: 'Board/Chunk people',
  component: ChunkPeople,
  args: {
    detail: {
      accountable: 'Morgan', awaitingPerson: 'Morgan',
      accountableHistory: [
        { name: 'Morgan', cause: 'promoted', at },
        { name: 'Sam', cause: 'ingested', at: '2026-07-12T10:00:00Z' },
      ],
    },
    actsState: 'ready',
    acts: [
      { id: '2', kind: 'chunk.resume', actor: 'Taylor', at },
      { id: '1', kind: 'chunk.pause', actor: 'Alex', at: '2026-07-13T11:00:00Z' },
    ],
  },
};
export default meta;
export const Waiting: StoryObj<ChunkPeople> = {};
