import type { SettingGroupSpec } from './hub-settings-spec.model';

/** What happens to work whose accountable person has left. */
export const PEOPLE_SETTING_GROUP: SettingGroupSpec = {
  id: 'work-people',
  title: 'Work and its people',
  intro: 'Every chunk and cadence answers to one person. This decides what happens to their work after they leave.',
  settings: [
    {
      key: 'access.start_check',
      title: 'Work whose person has left',
      prose:
        'Checks, before each step or cadence run starts, that the person the work answers to is still a member. A ' +
        'step already running always finishes. Nothing is held while sign-in is off. A step that acts on the hub is held ' +
        'under either choice.',
      kind: {
        type: 'enum',
        choices: [
          { value: 'log', label: 'Log', description: 'The hub starts the work and records a warning.' },
          {
            value: 'enforce',
            label: 'Enforce',
            description: 'The hub holds the work until the person is a member again or someone takes it over.',
          },
        ],
      },
    },
  ],
};
