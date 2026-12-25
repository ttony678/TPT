CREATE TABLE `watchlists` (
  `user_id` text PRIMARY KEY NOT NULL,
  `symbols` text NOT NULL,
  `updated_at` integer NOT NULL
);
