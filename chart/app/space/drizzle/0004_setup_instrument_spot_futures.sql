CREATE TABLE setups_new (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  symbol TEXT NOT NULL,
  drawing_id INTEGER NOT NULL,
  direction TEXT NOT NULL,
  trigger TEXT NOT NULL,
  tf TEXT NOT NULL,
  line_tf TEXT NOT NULL,
  tp REAL,
  sl REAL,
  instrument TEXT NOT NULL DEFAULT 'spot',
  size REAL,
  margin REAL,
  leverage REAL,
  category TEXT NOT NULL,
  status TEXT NOT NULL,
  entry_price REAL,
  entry_time REAL,
  exit_drawing_id INTEGER,
  exit_price REAL,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
--> statement-breakpoint
INSERT INTO setups_new (id, symbol, drawing_id, direction, trigger, tf, line_tf, tp, sl, instrument, size, margin, leverage, category, status, entry_price, entry_time, exit_drawing_id, exit_price, created_at, updated_at)
SELECT id, symbol, drawing_id, direction, trigger, tf, line_tf, tp, sl, 'spot', size, NULL, NULL, category, status, entry_price, entry_time, exit_drawing_id, exit_price, created_at, updated_at FROM setups;
--> statement-breakpoint
DROP TABLE setups;
--> statement-breakpoint
ALTER TABLE setups_new RENAME TO setups;
--> statement-breakpoint
CREATE UNIQUE INDEX setups_symbol_drawing ON setups (symbol, drawing_id);
