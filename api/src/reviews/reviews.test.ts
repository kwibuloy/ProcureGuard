import request from 'supertest';
import { beforeAll, describe, expect, it, vi } from 'vitest';
import { createApp } from '../app.js';
import type { Db } from '../queries.js';
import { randomBytes, scryptSync } from 'node:crypto';
import { hashPassword, needsRehash, verifyPassword } from './passwords.js';
import { SESSION_COOKIE, WRITE_HEADER } from './routes.js';

let HASH = '';
beforeAll(async () => {
  HASH = await hashPassword('correct horse battery');
});

/** A fake database with one reviewer ("ana") and whatever sessions get stored. */
function fakeDb(account: Record<string, unknown> = {}, { addressLocked = false } = {}) {
  const sessions = new Set<string>();
  const query = vi.fn(async (sql: string, params: unknown[] = []) => {
    if (sql.includes('FROM reviewers WHERE username')) {
      return params[0] === 'ana'
        ? {
            rows: [
              {
                id: 3,
                username: 'ana',
                displayName: 'Ana Reyes',
                hash: HASH,
                disabled: false,
                locked: false,
                ...account,
              },
            ],
          }
        : { rows: [] };
    }
    if (sql.includes('SELECT locked_until > now() AS locked FROM login_failures')) {
      return { rows: addressLocked ? [{ locked: true }] : [] };
    }
    if (sql.includes('INSERT INTO reviewer_sessions')) sessions.add(params[0] as string);
    if (sql.includes('FROM reviewer_sessions s JOIN reviewers')) {
      return sessions.has(params[0] as string)
        ? { rows: [{ id: 3, username: 'ana', displayName: 'Ana Reyes' }] }
        : { rows: [] };
    }
    if (sql.includes('INSERT INTO contract_reviews')) {
      return { rows: params[0] === 404 ? [] : [{ id: 1, createdAt: '2026-11-20T00:00:00Z' }] };
    }
    return { rows: [] };
  });
  return { db: { query } as unknown as Db, query, sessions };
}

const signIn = (app: ReturnType<typeof createApp>, password = 'correct horse battery') =>
  request(app).post('/api/auth/login').set(WRITE_HEADER, '1').send({ username: 'Ana', password });

const cookieOf = (response: request.Response) =>
  String(response.headers['set-cookie']?.[0] ?? '').split(';')[0]!;

describe('reviewer passwords', () => {
  it('verify only the password they were made from', async () => {
    expect(await verifyPassword('correct horse battery', HASH)).toBe(true);
    expect(await verifyPassword('correct horse batterY', HASH)).toBe(false);
    expect(HASH).not.toContain('correct');
  });

  it('use an OWASP scrypt minimum at 32 MiB and spot hashes made with older settings', () => {
    expect(HASH.startsWith('scrypt$32768$8$3$')).toBe(true);
    expect(needsRehash(HASH)).toBe(false);
    expect(needsRehash(HASH.replace('$32768$8$3$', '$131072$8$1$'))).toBe(true);
  });

  it('still verify a hash made with the older, cheaper settings', async () => {
    const old = await oldHash('correct horse battery');
    expect(await verifyPassword('correct horse battery', old)).toBe(true);
  });
});

/** A hash in the stored format but with the settings used before (N = 2^14). */
async function oldHash(password: string): Promise<string> {
  const salt = randomBytes(16);
  const key = scryptSync(password, salt, 64, { N: 16_384, r: 8, p: 1 });
  return ['scrypt', 16_384, 8, 1, salt.toString('base64url'), key.toString('base64url')].join('$');
}

describe('signing in with an older hash', () => {
  it('replaces it with one made with the current settings', async () => {
    const { db, query } = fakeDb({ hash: await oldHash('correct horse battery') });

    const response = await signIn(createApp(db));

    expect(response.status).toBe(200);
    const update = query.mock.calls.find(([sql]) => String(sql).includes('SET password_hash'));
    expect(update).toBeDefined();
    const [, params] = update as [string, [number, string]];
    expect(params[0]).toBe(3);
    expect(params[1].startsWith('scrypt$32768$8$3$')).toBe(true);
    expect(await verifyPassword('correct horse battery', params[1])).toBe(true);
  });

  it('leaves a current hash alone', async () => {
    const { db, query } = fakeDb();

    await signIn(createApp(db));

    expect(query.mock.calls.some(([sql]) => String(sql).includes('SET password_hash'))).toBe(false);
  });
});

describe('signing in', () => {
  it('sets an HttpOnly, same-site session cookie and stores only a hash of it', async () => {
    const { db, sessions } = fakeDb();

    const response = await signIn(createApp(db));

    expect(response.status).toBe(200);
    expect(response.body.displayName).toBe('Ana Reyes');
    const header = String(response.headers['set-cookie']?.[0]);
    expect(header).toMatch(new RegExp(`^${SESSION_COOKIE}=`));
    expect(header).toContain('HttpOnly');
    expect(header).toContain('SameSite=Strict');
    const token = cookieOf(response).split('=')[1]!;
    expect(sessions.size).toBe(1);
    expect(sessions.has(token)).toBe(false);
  });

  it('refuses a wrong password, and counts the failure', async () => {
    const { db, query } = fakeDb();

    const response = await signIn(createApp(db), 'wrong password here');

    expect(response.status).toBe(401);
    expect(response.headers['set-cookie']).toBeUndefined();
    expect(query.mock.calls.some(([sql]) => sql.includes('failed_logins + 1'))).toBe(true);
  });

  it('gives the same answer for an unknown username', async () => {
    const { db } = fakeDb();

    const response = await request(createApp(db))
      .post('/api/auth/login')
      .set(WRITE_HEADER, '1')
      .send({ username: 'nobody', password: 'whatever it is' });

    expect(response.status).toBe(401);
    expect(response.body.error).toBe('Username or password is not right');
  });

  it('refuses a locked account', async () => {
    const { db } = fakeDb({ locked: true });

    expect((await signIn(createApp(db))).status).toBe(429);
  });

  it('needs the request header, which a form on another site cannot send', async () => {
    const { db } = fakeDb();

    const response = await request(createApp(db))
      .post('/api/auth/login')
      .send({ username: 'ana', password: 'correct horse battery' });

    expect(response.status).toBe(403);
  });

  it('answers a malformed body with 400, not a server error', async () => {
    const { db } = fakeDb();

    const response = await request(createApp(db))
      .post('/api/auth/login')
      .set(WRITE_HEADER, '1')
      .set('Content-Type', 'application/json')
      .send('{"username": ');

    expect(response.status).toBe(400);
  });
});

describe('writing a review', () => {
  it('needs a signed-in reviewer', async () => {
    const { db } = fakeDb();

    const response = await request(createApp(db))
      .post('/api/reviews')
      .set(WRITE_HEADER, '1')
      .send({ contractId: 5, status: 'explained' });

    expect(response.status).toBe(401);
  });

  it('stores the status and note under the signed-in reviewer', async () => {
    const { db, query } = fakeDb();
    const app = createApp(db);
    const cookie = cookieOf(await signIn(app));

    const response = await request(app)
      .post('/api/reviews')
      .set(WRITE_HEADER, '1')
      .set('Cookie', cookie)
      .send({
        contractId: 5,
        status: 'explained',
        note: '  Checked the notice; lots.  ',
        runId: 26,
      });

    expect(response.status).toBe(201);
    const insert = query.mock.calls.find(([sql]) => sql.includes('INSERT INTO contract_reviews'))!;
    expect(insert[1]).toEqual([5, 'explained', 'Checked the notice; lots.', 3, 26]);
  });

  it('refuses an unknown status or a note that is too long', async () => {
    const { db } = fakeDb();
    const app = createApp(db);
    const cookie = cookieOf(await signIn(app));
    const send = (body: object) =>
      request(app).post('/api/reviews').set(WRITE_HEADER, '1').set('Cookie', cookie).send(body);

    expect((await send({ contractId: 5, status: 'corrupt' })).status).toBe(400);
    expect(
      (await send({ contractId: 5, status: 'explained', note: 'x'.repeat(2001) })).status,
    ).toBe(400);
  });
});

describe('reading reviews', () => {
  it('is public, never cached, and ignores junk ids', async () => {
    const { db, query } = fakeDb();

    const response = await request(createApp(db))
      .get('/api/review-status')
      .query({ ids: `1,2,abc,-4,${Array.from({ length: 300 }, (_, i) => i + 10).join(',')}` });

    expect(response.status).toBe(200);
    expect(response.headers['cache-control']).toBe('no-store');
    const ids = query.mock.calls.find(([sql]) => sql.includes('FROM contract_reviews'))![1]![0];
    expect((ids as number[]).slice(0, 2)).toEqual([1, 2]);
    expect((ids as number[]).length).toBe(200);
  });
});

const signInAs = (app: ReturnType<typeof createApp>, username: string) =>
  request(app)
    .post('/api/auth/login')
    .set(WRITE_HEADER, '1')
    .send({ username, password: 'whatever it is' });

const ran = (query: ReturnType<typeof fakeDb>['query'], text: string) =>
  query.mock.calls.filter(([sql]) => String(sql).includes(text));

describe('sign-in lockout', () => {
  it('counts a failure per hashed username and address, with a higher account limit', async () => {
    const { db, query } = fakeDb();

    await signIn(createApp(db), 'wrong password here');

    const [insert] = ran(query, 'INSERT INTO login_failures');
    const [userKey, clientKey, limit] = insert![1] as [string, string, number];
    expect(userKey).toMatch(/^[0-9a-f]{64}$/);
    expect(clientKey).toMatch(/^[0-9a-f]{64}$/);
    expect(JSON.stringify(insert)).not.toContain('ana');
    expect(limit).toBe(5);
    const [account] = ran(query, 'last_failed_at = now()\n           WHERE id = $1');
    expect(account![1]).toEqual([3, 50, 15]);
  });

  it('refuses a locked-out address even with the right password', async () => {
    const { db, sessions } = fakeDb({}, { addressLocked: true });

    expect((await signIn(createApp(db))).status).toBe(429);
    expect(sessions.size).toBe(0);
  });

  it('counts and locks unknown usernames the same way, so a lockout reveals nothing', async () => {
    const locked = fakeDb({}, { addressLocked: true });
    expect((await signInAs(createApp(locked.db), 'nobody')).status).toBe(429);

    const open = fakeDb();
    expect((await signInAs(createApp(open.db), 'nobody')).status).toBe(401);
    expect(ran(open.query, 'INSERT INTO login_failures')).toHaveLength(1);
    expect(ran(open.query, 'UPDATE reviewers')).toHaveLength(0);
  });

  it('refuses a disabled account even with the right password', async () => {
    const { db, sessions } = fakeDb({ disabled: true });

    expect((await signIn(createApp(db))).status).toBe(401);
    expect(sessions.size).toBe(0);
  });

  it('forgets the address failures after a successful sign-in', async () => {
    const { db, query } = fakeDb();

    await signIn(createApp(db));

    expect(ran(query, 'DELETE FROM login_failures')).toHaveLength(1);
  });
});

describe('session cookie', () => {
  it('answers a malformed cookie with 401, not a server error', async () => {
    const { db } = fakeDb();

    const response = await request(createApp(db))
      .get('/api/auth/me')
      .set('Cookie', `${SESSION_COOKIE}=%E0%A4%A`);

    expect(response.status).toBe(401);
  });
});

describe('password hashing', () => {
  it('runs many at once without mixing up results', async () => {
    const results = await Promise.all(
      Array.from({ length: 6 }, (_, i) =>
        verifyPassword(i % 2 ? 'correct horse battery' : 'wrong', HASH),
      ),
    );
    expect(results).toEqual([false, true, false, true, false, true]);
  });
});

describe('what a reviewer writes', () => {
  async function signedInApp() {
    const { db, query } = fakeDb();
    const app = createApp(db);
    const cookie = cookieOf(await signIn(app));
    const post = (path: string, body: object) =>
      request(app).post(path).set(WRITE_HEADER, '1').set('Cookie', cookie).send(body);
    return { post, query };
  }
  const reply = { organization: 'City Engineering Office', summary: 'Sent the records.' };

  it('refuses a note that names wrongdoing, since notes are public', async () => {
    const { post, query } = await signedInApp();

    const response = await post('/api/reviews', {
      contractId: 5,
      status: 'needs_follow_up',
      note: 'Looks like Fraud to me',
    });

    expect(response.status).toBe(400);
    expect(response.body.error).toContain('"fraud"');
    expect(ran(query, 'INSERT INTO contract_reviews')).toHaveLength(0);
  });

  it('refuses a reply summary that names wrongdoing', async () => {
    const { post } = await signedInApp();

    const response = await post('/api/responses', {
      ...reply,
      contractId: 5,
      summary: 'They say the bidding was not rigged.',
      receivedOn: '2026-11-01',
    });

    expect(response.status).toBe(400);
  });

  it('refuses dates that do not exist and ids too large for the database', async () => {
    const { post } = await signedInApp();
    const respond = (body: object) => post('/api/responses', { ...reply, ...body });

    expect((await respond({ contractId: 5, receivedOn: '2024-02-30' })).status).toBe(400);
    expect((await respond({ contractId: 5, receivedOn: '2024-13-45' })).status).toBe(400);
    expect((await respond({ contractId: 1e20, receivedOn: '2024-02-28' })).status).toBe(400);
    expect((await post('/api/reviews', { contractId: 1e20, status: 'explained' })).status).toBe(
      400,
    );
  });

  it('stores no run for a run number too large for the database', async () => {
    const { post, query } = await signedInApp();

    await post('/api/reviews', { contractId: 5, status: 'explained', runId: 1e20 });

    const [insert] = ran(query, 'INSERT INTO contract_reviews');
    expect((insert![1] as unknown[])[4]).toBeNull();
  });
});
