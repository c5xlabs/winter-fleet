import { activationError, tenantOptions } from './activate.model';

describe('activation', () => {
  it('keeps same-name tenants distinct by ID', () => {
    const options = tenantOptions(['first', 'second'].map(tenant_id => ({ tenant_id, name: 'Acme', permissions: [] })));
    expect(options).toEqual([{ value: 'first', label: 'Acme' }, { value: 'second', label: 'Acme' }]);
  });

  it('reports transport failures without displaying raw exceptions', () => {
    expect(activationError(new Error('transport'))).toBe('Could not complete the request.');
    expect(activationError(null)).toBeNull();
  });
});
