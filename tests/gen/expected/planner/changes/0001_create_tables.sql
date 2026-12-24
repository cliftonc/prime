-- Written by primegen. You may change this file until it has run on a database;
-- after that, make another. primegen apply runs it in one transaction.

create table "people" (
  "key" bigint not null generated always as identity primary key,
  "name" text not null,
  "boss" bigint references "people" ("key")
);

create table "tasks" (
  "code" bigint not null generated always as identity primary key,
  "owner" bigint not null references "people" ("key"),
  "parent" bigint references "tasks" ("code"),
  "helper" bigint references "people" ("key"),
  "due" timestamptz,
  "made" timestamptz not null,
  "note" text,
  "done" boolean,
  "effort" bigint
);
