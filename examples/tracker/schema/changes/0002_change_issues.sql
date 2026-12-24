-- Written by primegen. You may change this file until it has run on a database;
-- after that, make another. primegen apply runs it in one transaction.

alter table "issues" add column "parent" bigint references "issues" ("key");

alter table "issues" add column "due" timestamptz;
