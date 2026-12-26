// The parts of D1 the Worker uses, over SQLite in memory, with its migrations.

import { readFileSync, readdirSync } from 'node:fs';
import { DatabaseSync } from 'node:sqlite';

const MIGRATIONS = new URL('../migrations/', import.meta.url);

export function fakeD1() {
  const raw = new DatabaseSync(':memory:');
  for (const file of readdirSync(MIGRATIONS).sort()) raw.exec(readFileSync(new URL(file, MIGRATIONS), 'utf8'));
  const statement = (sql, values = []) => ({
    bind: (...bound) => {
      if (bound.includes(undefined)) throw new TypeError(`D1 can't bind undefined: ${sql}`);
      return statement(sql, bound);
    },
    first: async () => raw.prepare(sql).get(...values) ?? null,
    all: async () => ({ results: raw.prepare(sql).all(...values) }),
    run: async () => ({ results: raw.prepare(sql).all(...values) }),
  });
  return {
    raw,
    prepare: (sql) => statement(sql),
    async batch(statements) {
      raw.exec('BEGIN');
      try {
        const results = [];
        for (const each of statements) results.push(await each.all());
        raw.exec('COMMIT');
        return results;
      } catch (error) {
        raw.exec('ROLLBACK');
        throw error;
      }
    },
  };
}
