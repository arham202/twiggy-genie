"""Accounts, passwords and tokens.

A token is a long random string. We store only its SHA-256 hash, so a leaked database gives
nobody a working login. Browser sessions and MCP bearer tokens are the same thing.
"""

import asyncio
import hashlib
import hmac
import secrets

from .delivery import CITIES
from .guard import Refusal, normalise_allergens
from .models import Login, Profile, SignUp


FAILED_LOGINS = 10  # in 15 minutes, from one address on the internet


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}${digest.hex()}"


def password_matches(password: str, stored: str) -> bool:
    salt = bytes.fromhex(stored.split("$")[0])
    return hmac.compare_digest(hash_password(password, salt), stored)


def _sha256(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def new_token(conn, user_id, days: int = 60) -> str:
    token = secrets.token_urlsafe(32)
    await conn.execute(
        "insert into tokens (token_hash, user_id, expires_at) values (%s, %s, now() + make_interval(days => %s))",
        (_sha256(token), user_id, days),
    )
    return token


async def user_for_token(conn, token: str) -> dict | None:
    query = "select u.* from users u join tokens t on t.user_id = u.id where t.token_hash = %s and t.expires_at > now()"
    return await (await conn.execute(query, (_sha256(token),))).fetchone()


async def delete_token(conn, token: str) -> None:
    await conn.execute("delete from tokens where token_hash = %s", (_sha256(token),))


async def delete_other_tokens(conn, user_id, token: str) -> None:
    await conn.execute("delete from tokens where user_id = %s and token_hash <> %s", (user_id, _sha256(token)))


def _profile_columns(profile: Profile) -> dict:
    """Profile fields ready for the users table: clean allergens, and a location to deliver to."""
    lat, lng = CITIES[profile.city]
    if profile.lat is not None and profile.lng is not None:
        lat, lng = profile.lat, profile.lng
    return {
        "name": profile.name,
        "diet": profile.diet,
        "allergens": normalise_allergens(profile.allergens),
        "city": profile.city,
        "address": profile.address or f"City centre, {profile.city}",
        "lat": lat,
        "lng": lng,
        "budget": profile.budget,
    }


async def create_user(conn, profile: Profile, email: str | None = None, password: str | None = None, guest_of=None) -> dict:
    values = _profile_columns(profile) | {
        "email": email and email.lower(),
        "password_hash": password and await asyncio.to_thread(hash_password, password),  # slow on purpose, so not on the main thread
        "guest_of": guest_of,
    }
    query = f"insert into users ({', '.join(values)}) values ({', '.join(['%s'] * len(values))}) on conflict (email) do nothing returning *"
    user = await (await conn.execute(query, list(values.values()))).fetchone()
    if not user:
        raise Refusal("EMAIL_TAKEN", "An account with this email already exists. Log in instead.")
    return user


async def sign_up(conn, form: SignUp) -> dict:
    return await create_user(conn, form, form.email, form.password)


async def log_in(conn, form: Login, ip: str) -> dict | None:
    """The user, or None if the email or password is wrong. The limit counts per address too: with the email alone, a
    stranger could lock someone out."""
    who = (form.email.lower(), ip)
    failed = await (await conn.execute(
        "select count(*) as n from failed_logins where email = %s and ip = %s and failed_at > now() - interval '15 minutes'", who)).fetchone()
    if failed["n"] >= FAILED_LOGINS:
        raise Refusal("TOO_MANY_TRIES", "Too many wrong passwords. Please wait 15 minutes and try again.")
    user = await (await conn.execute("select * from users where email = %s", (form.email.lower(),))).fetchone()
    # Hash something even when the email is unknown, so timing does not reveal who has an account.
    stored = user["password_hash"] if user else await asyncio.to_thread(hash_password, "nobody")
    if await asyncio.to_thread(password_matches, form.password, stored) and user:
        return user
    await conn.execute("insert into failed_logins (email, ip) values (%s, %s)", who)
    return None


async def update_profile(conn, user: dict, profile: Profile) -> dict:
    values = _profile_columns(profile)
    query = f"update users set {', '.join(f'{column} = %s' for column in values)} where id = %s returning *"
    return await (await conn.execute(query, [*values.values(), user["id"]])).fetchone()
