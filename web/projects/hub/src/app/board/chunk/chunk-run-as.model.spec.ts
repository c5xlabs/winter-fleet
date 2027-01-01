import { withoutRunAsFailure, withRunAsFailure } from './chunk-run-as.model';

describe('run-as failures', () => {
  it('keeps each chunk\'s own, falling back to a plain statement where the error gives no reason', () => {
    const one = withRunAsFailure(new Map(), 'ch_a', { detail: 'The identity was retired.' });
    const both = withRunAsFailure(one, 'ch_b', new TypeError('network'));
    expect([...both]).toEqual([
      ['ch_a', 'The identity was retired.'],
      ['ch_b', 'Could not change who this chunk runs as.'],
    ]);
    expect([...withoutRunAsFailure(both, 'ch_a')]).toEqual([['ch_b', 'Could not change who this chunk runs as.']]);
  });
});
