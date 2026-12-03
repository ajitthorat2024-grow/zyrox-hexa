import { createHash, createHmac } from "node:crypto";

/** The same test users as scripts/e2e_seed.py. */
export const PASSWORD = "e2e-correct-horse-battery";
export const emailFor = (name: string) => `${name}@e2e.test`;

const ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

function base32Encode(bytes: Buffer): string {
  let bits = "";
  for (const byte of bytes) bits += byte.toString(2).padStart(8, "0");
  let out = "";
  for (let i = 0; i + 5 <= bits.length; i += 5) out += ALPHABET[parseInt(bits.slice(i, i + 5), 2)];
  return out;
}

function base32Decode(text: string): Buffer {
  let bits = "";
  for (const char of text.replace(/=+$/, "").toUpperCase()) {
    bits += ALPHABET.indexOf(char).toString(2).padStart(5, "0");
  }
  const bytes: number[] = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) bytes.push(parseInt(bits.slice(i, i + 8), 2));
  return Buffer.from(bytes);
}

export function secretFor(name: string): string {
  const digest = createHash("sha256").update(`zyrox-e2e:${name}`).digest().subarray(0, 20);
  return base32Encode(digest);
}

/** The 6-digit code an authenticator app shows. `steps` moves forward in 30-second steps. */
export function codeFor(secret: string, steps = 0, now = Date.now()): string {
  const counter = Math.floor(now / 1000 / 30) + steps;
  const message = Buffer.alloc(8);
  message.writeBigUInt64BE(BigInt(counter));
  const hmac = createHmac("sha1", base32Decode(secret)).update(message).digest();
  const offset = hmac[hmac.length - 1]! & 0x0f;
  const number = hmac.readUInt32BE(offset) & 0x7fffffff;
  return String(number % 1_000_000).padStart(6, "0");
}
