-- Catalogue: loaded once from the dataset.
create table if not exists restaurants (
    id          text primary key,
    name        text not null,
    city        text not null,
    cuisine     text not null,
    description text not null, -- untrusted text: never sent to an AI model
    lat         double precision not null,
    lng         double precision not null,
    rating      double precision not null,
    open_hours  text not null,
    is_open     boolean not null,
    price_band  int not null
);

create table if not exists dishes (
    id            text primary key,
    restaurant_id text not null references restaurants,
    name          text not null,
    veg_type      text not null check (veg_type in ('veg', 'egg', 'nonveg')),
    jain_friendly boolean not null,
    spice_level   int not null check (spice_level between 0 and 5),
    allergens     text[] not null,
    price         int not null check (price > 0),
    prep_minutes  int not null,
    rating        double precision not null
);
create index if not exists dishes_by_restaurant on dishes (restaurant_id);

-- People. Guests of a group order are users without an email or password.
create table if not exists users (
    id            uuid primary key default gen_random_uuid(),
    email         text unique,
    password_hash text,
    name          text not null,
    diet          text not null check (diet in ('veg', 'jain', 'eggetarian', 'nonveg')),
    allergens     text[] not null default '{}',
    city          text not null,
    address       text not null,
    lat           double precision not null,
    lng           double precision not null,
    budget        int check (budget > 0),
    share_code    text unique,                                 -- set while a group order is open
    guest_of      uuid references users on delete cascade      -- the host, for guests only
);

-- One table for browser sessions and MCP bearer tokens. Only a hash is stored.
create table if not exists tokens (
    token_hash text primary key,
    user_id    uuid not null references users on delete cascade,
    expires_at timestamptz not null
);

-- Wrong passwords, so that nobody can guess one by trying for hours.
create table if not exists failed_logins (
    email     text not null,
    ip        text not null,
    failed_at timestamptz not null default now()
);
create index if not exists failed_logins_by_email on failed_logins (email, ip, failed_at);

-- Each user has one cart. eater_id is who will eat the dish: the owner, or a group guest.
create table if not exists cart_items (
    owner_id uuid not null references users on delete cascade,
    eater_id uuid not null references users on delete cascade,
    dish_id  text not null references dishes,
    quantity int not null check (quantity between 1 and 100),
    added_at timestamptz not null default now(),
    primary key (owner_id, eater_id, dish_id)
);

create table if not exists orders (
    id            text primary key,
    user_id       uuid not null references users on delete cascade,
    restaurant_id text not null references restaurants,
    total         int not null,
    address       text not null,
    eta_minutes   int not null,
    placed_at     timestamptz not null default now(),
    cancelled_at  timestamptz
);
create index if not exists orders_by_user on orders (user_id, placed_at desc);

-- Name and price are copied so an old order never changes.
create table if not exists order_items (
    order_id text not null references orders on delete cascade,
    eater_id uuid not null references users on delete cascade,
    dish_id  text not null references dishes,
    name     text not null,
    price    int not null,
    quantity int not null
);

-- A confirmation id is a one-time permission to order exactly one cart.
create table if not exists confirmations (
    id          text primary key,
    user_id     uuid not null references users on delete cascade,
    cart_hash   text not null,
    total       int not null,
    ask_reasons text[] not null,  -- why the user must be asked again; empty for normal orders
    asked_at    timestamptz,      -- when place_order sent the agent back to ask
    created_at  timestamptz not null default now(),
    expires_at  timestamptz not null,
    order_id    text references orders
);

-- Price limits that assistants searched with, in case they forget to pass them on to preview_order.
create table if not exists search_limits (
    user_id    uuid not null references users on delete cascade,
    max_price  int not null,
    created_at timestamptz not null default now()
);
create index if not exists search_limits_by_user on search_limits (user_id, created_at);

-- When each user wrote to Genie, for the daily limit. Kept apart from the chat, so a new chat does not reset the limit.
create table if not exists sent_messages (
    user_id uuid not null references users on delete cascade,
    sent_at timestamptz not null default now()
);
create index if not exists sent_messages_by_user on sent_messages (user_id, sent_at);

-- Chat history for Genie, one JSON message per row.
create table if not exists messages (
    id         bigint generated always as identity primary key,
    user_id    uuid not null references users on delete cascade,
    message    jsonb not null,
    created_at timestamptz not null default now()
);
create index if not exists messages_by_user on messages (user_id, id);
