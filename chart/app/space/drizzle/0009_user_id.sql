ALTER TABLE `drawings` ADD COLUMN `user_id` text NOT NULL DEFAULT 'tony';
--> statement-breakpoint
ALTER TABLE `setups` ADD COLUMN `user_id` text NOT NULL DEFAULT 'tony';
--> statement-breakpoint
ALTER TABLE `last_view` ADD COLUMN `user_id` text NOT NULL DEFAULT 'tony';
--> statement-breakpoint
ALTER TABLE `indicator_prefs` ADD COLUMN `user_id` text NOT NULL DEFAULT 'tony';
--> statement-breakpoint
ALTER TABLE `tpt_setups_mirror` ADD COLUMN `user_id` text NOT NULL DEFAULT 'tony';
--> statement-breakpoint
CREATE INDEX `drawings_user_symbol` ON `drawings` (`user_id`, `symbol`);
--> statement-breakpoint
CREATE INDEX `setups_user_symbol` ON `setups` (`user_id`, `symbol`);
