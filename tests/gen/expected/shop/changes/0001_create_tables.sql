-- Written by primegen. You may change this file until it has run on a database;
-- after that, make another. primegen apply runs it in one transaction.

create table "orders" (
  "key" bigint not null generated always as identity primary key,
  "group" text not null,
  "paid" boolean not null
);

create table "news" (
  "where_at" text not null,
  "code" bigint not null generated always as identity primary key,
  "live" boolean not null
);

create table "order_items" (
  "id" bigint not null generated always as identity primary key,
  "order_ref" bigint not null references "orders" ("key"),
  "product" bigint not null references "news" ("code"),
  "select" text not null
);

create table "categories" (
  "key" bigint not null generated always as identity primary key,
  "user" text not null
);
