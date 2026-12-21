CREATE TABLE setups (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  symbol TEXT NOT NULL,
  drawing_id INTEGER NOT NULL,
  direction TEXT NOT NULL,
  trigger TEXT NOT NULL,
  tf TEXT NOT NULL,
  line_tf TEXT NOT NULL,
  tp REAL,
  sl REAL,
  size REAL NOT NULL,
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
CREATE UNIQUE INDEX setups_symbol_drawing ON setups (symbol, drawing_id);
