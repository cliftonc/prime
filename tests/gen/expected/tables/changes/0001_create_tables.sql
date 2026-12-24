-- Written by primegen. You may change this file until it has run on a database;
-- after that, make another. primegen apply runs it in one transaction.

create table "projects" (
  "key" bigint not null generated always as identity primary key,
  "name" text not null
);

create table "issues" (
  "key" bigint not null generated always as identity primary key,
  "project" bigint not null references "projects" ("key"),
  "title" text not null,
  "status" bigint not null,
  "priority" bigint not null,
  "urgent" boolean not null
);
