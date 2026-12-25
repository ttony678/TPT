// Migration 0009: existing rows become Tony's, none are lost,
// and the scope the Space applies hides any other user's rows.
import { Database } from "bun:sqlite";
import { expect, test } from "bun:test";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { SPACE_USER_ID } from "./user";

const DIR = join(import.meta.dir, "../../drizzle");
const files = readdirSync(DIR).filter((f) => f.endsWith(".sql")).sort();
function apply(db: Database, names: string[]) {
  for (const name of names) db.exec(readFileSync(join(DIR, name), "utf8"));
}

test("0009 hands every existing row to Tony and loses none", () => {
  const db = new Database(":memory:");
  apply(db, files.filter((f) => f < "0009"));
  db.exec(`
    INSERT INTO drawings (symbol,type,a_time,a_price,created_at,updated_at)
      VALUES ('BTCUSDT','h',1,2,3,4),('ETHUSDT','h',1,2,3,4);
    INSERT INTO setups (symbol,drawing_id,direction,trigger,tf,line_tf,category,status,created_at,updated_at)
      VALUES ('BTCUSDT',1,'long','close','1d','1d','reps','watching',1,1);
    INSERT INTO last_view VALUES (1,'BTCUSDT','1d',1);
    INSERT INTO indicator_prefs VALUES (1,'{}',1);
    INSERT INTO tpt_setups_mirror VALUES (1,'{}',1);`);
  apply(db, files.filter((f) => f >= "0009"));
  const counts: Record<string, number> = {
    drawings: 2,
    setups: 1,
    last_view: 1,
    indicator_prefs: 1,
    tpt_setups_mirror: 1,
  };
  for (const [table, n] of Object.entries(counts)) {
    const row = db
      .query(`SELECT count(*) AS n FROM ${table} WHERE user_id = ?`)
      .get(SPACE_USER_ID) as { n: number };
    expect([table, row.n]).toEqual([table, n]);
  }
});

test("chart_cache stays shared: no user_id", () => {
  const db = new Database(":memory:");
  apply(db, files);
  const cols = db.query("PRAGMA table_info(chart_cache)").all() as {
    name: string;
  }[];
  expect(cols.map((c) => c.name)).toEqual(["key", "payload", "as_of"]);
});

test("every user-data query in actions.ts is scoped", () => {
  const src = readFileSync(join(import.meta.dir, "actions.ts"), "utf8");
  // Each .where( must use mine(), except the shared cache.
  const wheres = src.match(/\.where\(\s*[^\n]*(\n[^\n]*)?/g) ?? [];
  const bare = wheres.filter(
    (w) => !w.includes("mine(") && !w.includes("chartCache"),
  );
  expect(bare).toEqual([]);
  expect(wheres.length).toBeGreaterThan(15);
  // No unfiltered select/delete/update on a user table.
  const open = src.match(
    /\.(from|delete)\(schema\.(drawings|setups|lastView|indicatorPrefs|tptSetupsMirror|watchlists)\)(?!\s*\.where)/g,
  );
  expect(open).toBeNull();
});
