/** Reviewer passwords, hashed with scrypt (built into Node, no extra dependency). */
import { randomBytes, scrypt, timingSafeEqual, type ScryptOptions } from 'node:crypto';

const KEY_LENGTH = 64;
// Cost parameters: one of OWASP's equivalent scrypt minimums (N = 2^15, r = 8,
// p = 3). It costs as much work as N = 2^17, p = 1 (used until November 2026)
// but needs 128 * N * r = 32 MiB per hash instead of 128 MiB, so a burst of
// sign-ins cannot run a function instance out of memory. maxmem is a ceiling,
// kept high enough to verify a hash made with the older settings.
const OPTIONS = { N: 32_768, r: 8, p: 3, maxmem: 256 * 1024 * 1024 };

/** Hashes running at once per process; further ones wait their turn. */
export const MAX_CONCURRENT_HASHES = 4;
let running = 0;
const waiting: (() => void)[] = [];

async function withHashSlot<T>(work: () => Promise<T>): Promise<T> {
  // A finished hash hands its slot straight to the next one waiting, so
  // `running` never goes above the limit.
  if (running >= MAX_CONCURRENT_HASHES) await new Promise<void>((go) => waiting.push(go));
  else running += 1;
  try {
    return await work();
  } finally {
    const next = waiting.shift();
    if (next) next();
    else running -= 1;
  }
}

export const MIN_PASSWORD_LENGTH = 12;

function derive(password: string, salt: Buffer, options: ScryptOptions): Promise<Buffer> {
  return withHashSlot(
    () =>
      new Promise<Buffer>((resolve, reject) =>
        scrypt(password, salt, KEY_LENGTH, options, (error, key) =>
          error ? reject(error) : resolve(key),
        ),
      ),
  );
}

/** "scrypt$N$r$p$salt$hash", salt and hash in base64url. */
export async function hashPassword(password: string): Promise<string> {
  const salt = randomBytes(16);
  const key = await derive(password, salt, OPTIONS);
  return [
    'scrypt',
    OPTIONS.N,
    OPTIONS.r,
    OPTIONS.p,
    salt.toString('base64url'),
    key.toString('base64url'),
  ].join('$');
}

export async function verifyPassword(password: string, stored: string): Promise<boolean> {
  const [scheme, n, r, p, salt, hash] = stored.split('$');
  if (scheme !== 'scrypt' || !salt || !hash) return false;
  const expected = Buffer.from(hash, 'base64url');
  const key = await derive(password, Buffer.from(salt, 'base64url'), {
    N: Number(n),
    r: Number(r),
    p: Number(p),
    maxmem: OPTIONS.maxmem,
  });
  return key.length === expected.length && timingSafeEqual(key, expected);
}

/**
 * True when a stored hash was made with different cost parameters than the
 * current ones, so it should be replaced after the next successful sign-in.
 * Until then an old, cheaper hash answers faster than an unknown username does.
 */
export function needsRehash(stored: string): boolean {
  const [scheme, n, r, p] = stored.split('$');
  return (
    scheme !== 'scrypt' ||
    Number(n) !== OPTIONS.N ||
    Number(r) !== OPTIONS.r ||
    Number(p) !== OPTIONS.p
  );
}

// Spent on an unknown username too, so a login answers in the same time
// whether or not the account exists.
let dummyHash: Promise<string> | null = null;
export async function spendDummyHash(password: string): Promise<void> {
  dummyHash ??= hashPassword('not-a-real-password-placeholder');
  await verifyPassword(password, await dummyHash);
}
