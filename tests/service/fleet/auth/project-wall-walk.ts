import type { HubApi } from '../../../harness/fixtures';
import { type Ask, REQUESTS, STREAM } from './project-wall-requests';
import type { Records } from './project-wall-world';

/**
 * Whose records a request names; `none` names no project's. `mixed` names the person's own but for one of the other
 * project's, and `unmixed` the same with one that does not exist in its place.
 */
export type Subject = 'own' | 'other' | 'missing' | 'mixed' | 'unmixed' | 'none';

export interface Answer {
  request: string;
  subject: Subject;
  status: number;
  /** Whether the status is the one its request gives; a write that gives none is to be refused. */
  asExpected: boolean;
  /** Whether its request says the answer holds nothing of any project. */
  blank: boolean;
  /** The whole answer, with each value the request itself named written as that value's name. */
  text: string;
}

export interface Operation {
  route: string;
  /** Whether it takes `?project=`. */
  filters: boolean;
}

type Client = Pick<HubApi, 'get' | 'post' | 'put' | 'patch' | 'delete'>;
/** A person's session, and a second one a request may end. */
export interface Asker { session: Client; spare: Client }

const VERBS = ['get', 'post', 'put', 'patch', 'delete'] as const;
/** Headers that vary with the moment or the connection and say nothing of the hub's records. */
const TRANSPORT = new Set(['date', 'connection', 'content-length', 'transfer-encoding', 'server', 'keep-alive', 'set-cookie']);

/** Every route the hub declares. */
export async function declared(api: HubApi): Promise<Operation[]> {
  const { paths } = (await api.get('/openapi.json')).body as { paths: Record<string, Record<string, { parameters?: { name: string; in: string }[] }>> };
  return Object.entries(paths).flatMap(([path, operations]) => VERBS.filter((verb) => verb in operations).map((verb) => ({
    route: `${verb.toUpperCase()} ${path}`,
    filters: (operations[verb]!.parameters ?? []).some((parameter) => parameter.in === 'query' && parameter.name === 'project'),
  })));
}

/** The declared routes no request is given for, and the requests given for a route the hub does not declare. */
export function unmatched(operations: Operation[], requests: Record<string, unknown> = REQUESTS): { unasked: string[]; undeclared: string[] } {
  const routes = new Set(operations.map(({ route }) => route));
  return {
    unasked: [...routes].filter((route) => route !== STREAM && !(route in requests)),
    undeclared: Object.keys(requests).filter((route) => !routes.has(route)),
  };
}

/** A value of the shape of `value` that names nothing. */
function missing(value: string): string {
  if (/^\d+$/.test(value)) return String(Number(value) + 9000);
  return /_[0-9A-Z]{26}$/.test(value) ? `${value.slice(0, -4)}ZZZZ` : `${value}-missing`;
}

function fill(value: unknown, take: (name: string) => string): unknown {
  if (typeof value === 'string') return value.replace(/\{(\w+)\}/g, (_, name: string) => take(name));
  if (Array.isArray(value)) return value.map((each) => fill(each, take));
  if (value !== null && typeof value === 'object') return Object.fromEntries(Object.entries(value).map(([key, each]) => [key, fill(each, take)]));
  return value;
}

const literally = (value: string): string => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

async function send(asker: Asker, route: string, ask: Ask, records: Records, subject: Subject): Promise<Answer> {
  const named = new Map<string, string>();
  const take = (name: string): string => {
    const value = records[name];
    if (value === undefined) throw new Error(`${route} names ${name}, and the world holds no such record`);
    named.set(name, value);
    return value;
  };
  const [method, template] = route.split(' ') as [string, string];
  const url = template.replace(/\{(\w+)\}/g, (_, name: string) => encodeURIComponent(take(ask.ids?.[name] ?? name)));
  const params = fill(ask.query, take) as Record<string, string> | undefined;
  const data = fill(ask.body, take);
  const client = ask.spare ? asker.spare : asker.session;
  const answer = await client[method.toLowerCase() as (typeof VERBS)[number]](url, { params, data, headers: ask.headers, maxRedirects: 0 });
  const headers = Object.entries(answer.headers).filter(([name]) => !TRANSPORT.has(name)).sort();
  let text = `${answer.status} ${JSON.stringify(headers)} ${typeof answer.body === 'string' ? answer.body : JSON.stringify(answer.body)}`;
  if (ask.varies !== undefined) text = text.replace(ask.varies, '<varies>');
  for (const [name, value] of named) text = text.replace(new RegExp(`(?<![\\w-])${literally(value)}(?![\\w-])`, 'g'), `<${name}>`);
  const expected = subject === 'own' || subject === 'none' ? (ask.own ?? (method === 'GET' ? 200 : undefined)) : undefined;
  const asExpected = expected === undefined ? answer.status >= 400 || method === 'GET' : answer.status === expected;
  return { request: `${route}${JSON.stringify([ask.ids, ask.query, ask.body].filter((part) => part !== undefined))}`, subject, status: answer.status, asExpected, blank: ask.blank === true, text };
}

/** What `route` is asked: its requests, and each again filtered to one project where the route takes `?project=`. */
function asked({ route, filters }: Operation): Ask[] {
  const asks = [REQUESTS[route]!].flat();
  if (!filters || !route.startsWith('GET ')) return asks;
  return asks.flatMap((ask) => (ask.query?.project === undefined ? [ask, { ...ask, query: { ...ask.query, project: '{project}' } }] : [ask]));
}

/**
 * Asks every declared route all it is asked, naming `own`'s records, `other`'s, and none that exist. A write naming
 * `own`'s is sent only where its request says what it answers; `reads` leaves every write out. A request that names
 * several records is also asked with each of them in turn swapped for the other project's among `own`'s.
 */
export async function walk(asker: Asker, operations: Operation[], own: Records, other: Records, reads = false): Promise<Answer[]> {
  const theirs = Object.keys(own).filter((name) => name in other && own[name] !== other[name]);
  const none = { ...other, ...Object.fromEntries(theirs.map((name) => [name, missing(other[name]!)])) };
  const answers: Answer[] = [];
  for (const operation of operations) {
    const { route } = operation;
    const read = route.startsWith('GET ');
    if (route === STREAM || (reads && !read)) continue;
    for (const ask of asked(operation)) {
      const text = JSON.stringify([route.replace(/\{(\w+)\}/g, (_, name: string) => `{${ask.ids?.[name] ?? name}}`), ask.query, ask.body]);
      const names = theirs.filter((name) => text.includes(`{${name}}`));
      if (names.length === 0) {
        answers.push(await send(asker, route, ask, own, 'none'));
        continue;
      }
      if (ask.only === 'own') {
        answers.push(await send(asker, route, ask, own, 'own'));
        continue;
      }
      if (read || ask.own !== undefined) answers.push(await send(asker, route, ask, own, 'own'));
      answers.push(await send(asker, route, ask, other, 'other'), await send(asker, route, ask, none, 'missing'));
      if (reads || names.length === 1) continue;
      for (const name of names.filter((each) => each !== ask.tenants)) {
        for (const [subject, records] of [['mixed', other], ['unmixed', none]] as const) {
          const answer = await send(asker, route, ask, { ...own, [name]: records[name]! }, subject);
          answers.push({ ...answer, request: `${answer.request} but ${name}` });
        }
      }
    }
  }
  return answers;
}

const key = (answer: Answer): string => `${answer.request} (${answer.subject})`;

/** Each answer holding one of `marks`, with the marks it holds. */
export function leaks(answers: Answer[], marks: Iterable<string>): string[] {
  const all = [...marks];
  return answers.flatMap((answer) => {
    const text = answer.text.toLowerCase();
    const found = all.filter((mark) => text.includes(mark.toLowerCase()));
    return found.length === 0 ? [] : [`${key(answer)}: ${found.join(', ')}`];
  });
}

/** Each request the two walks were answered differently. */
export function differences(before: Answer[], after: Answer[]): string[] {
  const then = new Map(before.map((answer) => [key(answer), answer.text]));
  const now = new Map(after.map((answer) => [key(answer), answer.text]));
  return [...new Set([...then.keys(), ...now.keys()])].filter((request) => then.get(request) !== now.get(request))
    .map((request) => `${request}:\n  ${then.get(request)}\n  ${now.get(request)}`);
}

/** Each request naming another project's record that is answered otherwise than one naming a record that does not exist. */
export function tells(answers: Answer[]): string[] {
  const absent = new Map(answers.filter(({ subject }) => subject === 'missing' || subject === 'unmixed').map((answer) => [answer.request, answer.text]));
  return answers.filter((answer) => (answer.subject === 'other' || answer.subject === 'mixed') && absent.get(answer.request) !== answer.text)
    .map((answer) => `${answer.request}:\n  ${answer.text}\n  ${absent.get(answer.request)}`);
}

/** Everything the two walks show a person that the wall was to keep from them, given `marks`, the strings only it holds. */
export function breaches(rest: Answer[], worked: Answer[], marks: string[]): string[] {
  return [...leaks(rest, marks), ...leaks(worked, marks), ...tells(rest), ...tells(worked), ...differences(rest, worked)];
}

/** The kinds of id every project of a tenant shares: graphs, their nodes, urgencies, roles, and the tenant's own. */
const SHARED = /^(gr|nd|urg|rol|ten)_/;

/** Every id among `records`, and in `answers` to a request naming the other project's, but for the shared ones and those in `known`. */
export function idsOf(records: string[], answers: Answer[], known: Iterable<string>): string[] {
  const texts = [...records, ...answers.filter(({ subject }) => subject === 'other').map(({ text }) => text)];
  const found = new Set(texts.flatMap((text) => text.match(/\b[a-z]+_[0-9A-Z]{26}\b/g) ?? []));
  for (const id of known) found.delete(id);
  return [...found].filter((id) => !SHARED.test(id));
}

/** The person's reads that name no record and in which the tenant's admin, asking the same, was shown nothing of the other project. */
export function unseen(person: Answer[], adminRest: Answer[], adminWorked: Answer[], marks: string[]): string[] {
  const shown = [...leaks(adminRest, marks), ...differences(adminRest, adminWorked)];
  return person.filter(({ subject, status, blank }) => subject === 'none' && status === 200 && !blank).map(key)
    .filter((request) => request.startsWith('GET ') && !shown.some((line) => line.startsWith(`${request}:`)));
}
