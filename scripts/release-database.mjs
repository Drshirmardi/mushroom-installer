import { createHash } from 'node:crypto';
import { readdirSync, readFileSync } from 'node:fs';
import { createRequire } from 'node:module';

const sha = (data) => createHash('sha256').update(data).digest('hex');
const roots = { main: 'prisma/migrations', chat: 'prisma/chat/migrations' };
const mode = process.argv[2];

function history(migrations) {
  return Object.fromEntries(Object.keys(roots).map((db) => [
    db, sha(JSON.stringify(Object.entries(migrations[db]).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0))),
  ]));
}

if (mode === 'image') {
  const migrations = Object.fromEntries(Object.entries(roots).map(([db, root]) => [
    db, Object.fromEntries(readdirSync(root, { withFileTypes: true })
      .filter((entry) => entry.isDirectory())
      .map(({ name }) => [name, sha(readFileSync(root + '/' + name + '/migration.sql'))])),
  ]));
  const schema = ['prisma.config.ts', 'prisma.chat.config.ts', 'prisma/schema.prisma', 'prisma/chat/schema.prisma']
    .map((file) => [file, sha(readFileSync(file))]);
  const applied = history(migrations);
  console.log(JSON.stringify({ migrations, history: applied, fingerprint: sha(JSON.stringify([schema, applied])) }));
} else if (mode === 'live') {
  const { Client } = createRequire(process.cwd() + '/package.json')('pg');
  async function applied(url) {
    const schema = new URL(url).searchParams.get('schema') ?? 'public';
    if (!/^[a-zA-Z_][a-zA-Z0-9_]*$/u.test(schema)) throw new Error('Unsupported database schema name');
    const client = new Client({ connectionString: url, connectionTimeoutMillis: 10000, statement_timeout: 10000 });
    await client.connect();
    try {
      await client.query('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY');
      const { rows: [table] } = await client.query('SELECT to_regclass($1) AS history', [`"${schema}"._prisma_migrations`]);
      if (!table.history) {
        const { rows: [state] } = await client.query(
          "SELECT EXISTS(SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=$1 AND c.relkind IN ('r','p','v','m','f','S')) AS populated", [schema],
        );
        if (state.populated) throw new Error('Existing objects without Prisma history');
        return {};
      }
      const { rows } = await client.query(`SELECT migration_name, checksum, finished_at FROM "${schema}"._prisma_migrations WHERE rolled_back_at IS NULL`);
      const result = Object.create(null);
      for (const row of rows) {
        if (!row.finished_at || !/^[0-9a-f]{64}$/u.test(row.checksum) || Object.hasOwn(result, row.migration_name)) {
          throw new Error('Incomplete or ambiguous migration history');
        }
        result[row.migration_name] = row.checksum;
      }
      return result;
    } finally {
      await client.end();
    }
  }
  try {
    const { DATABASE_URL, CHAT_DATABASE_URL } = process.env;
    const identity = (url) => {
      const parsed = new URL(url);
      return [parsed.hostname, parsed.port || '5432', parsed.pathname].join(':');
    };
    if (!DATABASE_URL || !CHAT_DATABASE_URL || identity(DATABASE_URL) === identity(CHAT_DATABASE_URL)) {
      throw new Error('Two separate database connections are required');
    }
    console.log(JSON.stringify(history({ main: await applied(DATABASE_URL), chat: await applied(CHAT_DATABASE_URL) })));
  } catch {
    console.error('Cannot verify the applied migration history of both databases.');
    process.exitCode = 1;
  }
} else {
  throw new Error('Expected image or live database inspection mode');
}
