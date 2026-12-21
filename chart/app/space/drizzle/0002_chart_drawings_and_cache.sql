DROP TABLE entries;
--> statement-breakpoint
DROP TABLE entry_details;
--> statement-breakpoint
CREATE TABLE drawings (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  symbol TEXT NOT NULL,
  type TEXT NOT NULL,
  a_time REAL NOT NULL,
  a_price REAL NOT NULL,
  b_time REAL,
  b_price REAL,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
--> statement-breakpoint
CREATE TABLE chart_cache (
  key TEXT PRIMARY KEY,
  payload TEXT NOT NULL,
  as_of INTEGER NOT NULL
);
