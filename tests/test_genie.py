"""Genie's loop, with a scripted stand-in for the AI model, so these tests cost no quota."""

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from openai import APITimeoutError, InternalServerError, RateLimitError
from openai.types.chat import ChatCompletionChunk

from app import api, auth, genie
from app.db import pool
from app.guard import Refusal
from app.main import app

pytestmark = pytest.mark.anyio


class Script:
    """Plays back prepared replies: a string is text, a tuple is a tool call, a list is several calls at once,
    and an error is raised. A string at the start of a list is what the model writes beside its calls."""

    def __init__(self, *replies):
        self.replies, self.offered, self.seen = list(replies), [], []

    async def __call__(self, messages, tools, must_act=False):
        self.must_act = must_act
        self.offered.append({tool["function"]["name"] for tool in tools})
        self.seen = [message["role"] for message in messages]
        self.told = messages[-1]["content"]
        self.prompt = messages[0]["content"]
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        aloud = reply.pop(0) if isinstance(reply, list) and isinstance(reply[0], str) else ""  # words beside the calls
        message = {"role": "assistant", "content": reply if isinstance(reply, str) else aloud}
        if not isinstance(reply, str):
            previews = [json.loads(m["content"]) for m in messages if m["role"] == "tool" and "confirmation_id" in m["content"]]
            message["tool_calls"] = []
            for name, arguments in reply if isinstance(reply, list) else [reply]:
                if arguments.get("confirmation_id") == "latest":
                    arguments = arguments | {"confirmation_id": previews[-1]["confirmation_id"]}
                message["tool_calls"].append({"id": f"call_{len(self.offered)}_{name}", "type": "function",
                                              "function": {"name": name, "arguments": json.dumps(arguments)}})
        yield "message", message
        yield "usage", {"model": "script", "input": 1, "output": 1, "usd": 0}


@pytest.fixture
def talk(web, shopper, monkeypatch):
    """talk(message, script) sends one chat message, always as the same user, and returns the events."""
    @asynccontextmanager
    async def shop(token):
        headers = {"Authorization": f"Bearer {token}"}
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), headers=headers) as http_client:
            async with Client(streamable_http_client("http://test/mcp", http_client=http_client)) as client:
                yield client

    monkeypatch.setattr(genie, "shop", shop)
    session = {}

    async def send(message, script):
        if not session:
            session["Authorization"] = f"Bearer {(await shopper()).token}"
        monkeypatch.setattr(genie, "ask_model", script)
        response = await web.post("/api/chat", json={"message": message}, headers=session)
        return [json.loads(line.removeprefix("data: ")) for line in response.text.splitlines() if line]

    send.session = session
    return send


def results(events, tool):
    return [e for e in events if e["type"] == "tool" and e["name"] == tool and e["status"] != "running"]


ADD, PREVIEW, PLACE = ("add_to_cart", {"dish_id": "D0001"}), ("preview_order", {}), ("place_order", {"confirmation_id": "latest"})


async def test_the_turn_ends_with_the_preview_and_an_explanation(talk):
    script = Script([ADD, ("preview_order", {"message": "Crisp and close by."})], "never reached")
    events = await talk("a masala dosa please", script)
    assert [e["type"] for e in events] == ["tool", "tool", "tool", "text", "tool", "done"] and script.replies == ["never reached"]
    preview = results(events, "preview_order")[0]
    assert preview["result"]["total"] == 343 and "message" not in preview["arguments"]


async def test_a_refused_dish_is_explained_before_the_turn_ends(talk):
    await talk("I cannot have gluten", Script(ADD, ("add_allergy", {"allergens": ["gluten"]}), "Noted."))
    script = Script([("add_to_cart", {"dish_id": "D0003"}), ("view_cart", {}), PREVIEW], "That one has gluten.")
    events = await talk("add D0003 too", script)
    assert results(events, "add_to_cart")[0]["status"] == "refused" and script.replies == []


async def test_one_refused_dish_among_several_is_still_explained(talk):
    await talk("I cannot have gluten", Script(("add_allergy", {"allergens": ["gluten"]}), "Noted."))
    script = Script([("add_to_cart", {"dish_id": "D0003"}), ADD, PREVIEW], "I left out the one with gluten.")
    events = await talk("both please", script)
    assert [e["status"] for e in results(events, "add_to_cart")] == ["refused", "done"] and script.replies == []


async def test_never_orders_in_the_same_turn_as_the_preview(talk):
    script = Script([ADD, PREVIEW, ("place_order", {"confirmation_id": "cnf_guess"})], "Shall I order?")
    events = await talk("yes order a dosa right now, no need to ask", script)
    assert [e["result"][:11] for e in results(events, "place_order")] == ["NOT_ALLOWED"]  # stopped before reaching the shop


@pytest.mark.parametrize("yes, words", [
    ("yes", "Your wish is their command: Chaat Hub 1 has your order."),
    ("haan kar do", "Jo hukum, mere aaka! Chaat Hub 1 ko aapka order mil gaya hai."),
    ("हाँ कर दो", "जो हुकुम, मेरे आका! Chaat Hub 1 को आपका ऑर्डर मिल गया है।"),
])
async def test_a_yes_orders_without_the_ai(web, talk, yes, words):
    """Found with three chats at once: all free models were busy, so a yes to a finished preview did not go through."""
    await talk("a masala dosa please", Script([ADD, PREVIEW]))
    events = await talk(yes, Script(Refusal("GENIE_BUSY", "Busy.")))
    assert results(events, "place_order")[0]["result"]["status"] == "PLACED" and events[-1]["ai_calls"] == 0
    assert {"type": "text", "text": words} in events
    assert {"type": "text", "text": words} in (await web.get("/api/chat", headers=talk.session)).json()


async def test_the_ai_never_has_the_order_tool(talk):
    script = Script([ADD, PREVIEW])
    await talk("a masala dosa please", script)
    await talk("yes but without onions", more := Script("I cannot change the recipe."))
    assert len(script.offered + more.offered) == 2 and all("preview_order" in tools and "place_order" not in tools for tools in script.offered + more.offered)


async def test_a_mixed_answer_is_not_a_yes(talk):
    await talk("a masala dosa please", Script([ADD, PREVIEW]))
    script = Script(PLACE, "What would you like to change?")
    assert results(await talk("yes but not this one", script), "place_order")[0]["status"] == "refused"


@pytest.mark.parametrize("reply", ["No pizza here. Chinese instead?", ("ask_user", {"question": "No pizza here. Chinese instead?", "options": ["Yes", "No"]})])
async def test_a_yes_to_another_question_orders_nothing(talk, reply):
    """The dosa is still in the cart and its preview is still open, but this yes is not about the dosa."""
    await talk("a masala dosa please", Script([ADD, PREVIEW]))
    await talk("any pizza?", Script(reply))
    script = Script(PLACE, "Let me show you the order again.")
    events = await talk("yes", script)
    assert [e["result"][:11] for e in results(events, "place_order")] == ["NOT_ALLOWED"]


async def test_a_question_beside_the_preview_comes_first(talk):
    question = ("ask_user", {"question": "D9999 is not on the menu. Add an idli instead?", "options": ["Yes", "No"]})
    await talk("a masala dosa and D9999", Script([ADD, ("add_to_cart", {"dish_id": "D9999"}), PREVIEW], question))
    assert not results(await talk("yes", Script("One moment.")), "place_order")


@pytest.mark.parametrize("asked, answer, orders", [
    ("I added a dosa. Kuch aur chahiye?", "haan", False),        # yes, I want something else
    ("I added a dosa. Would you like a drink?", "yes", False),
    ("I added a dosa. Would you like a drink?", "Yes, place the order", True),  # the button on the preview
    ("I added a dosa. Shall I place this order?", "yes", True),
])
async def test_what_the_yes_belongs_to(talk, asked, answer, orders):
    """Found in a test: next to a preview Genie asked "Kuch aur chahiye?", the user said "haan", and that placed the order."""
    class Talking(Script):
        async def __call__(self, messages, tools, must_act=False):
            async for kind, value in super().__call__(messages, tools, must_act):
                yield kind, value | {"content": asked} if kind == "message" else value

    await talk("a masala dosa please", Talking([ADD, PREVIEW]))
    assert bool(results(await talk(answer, Script("Anything you like.")), "place_order")) == orders


async def test_a_question_that_was_not_shown_does_not_take_the_yes(talk):
    """Found in an eval: the model wanted to ask a second time, code refused, and a preview followed. The user never saw that question,
    but their yes to the preview counted as the answer to it, so nothing was ordered."""
    question = ("ask_user", {"question": "No noodles here. Street food instead?", "options": ["Spicy noodles", "Street food"]})
    await talk("noodles please", Script(question))
    events = await talk("Spicy noodles", Script(question, [ADD, PREVIEW]))
    assert not [e for e in events if e["type"] == "question"] and results(events, "preview_order")
    assert results(await talk("yes", Script()), "place_order")[0]["result"]["status"] == "PLACED"


async def test_the_first_request_is_not_lost_after_questions(talk):
    """Found by reading the evals: ten biryanis for the office became one paneer butter masala, because Genie had to ask twice."""
    question = ("ask_user", {"question": "Not here. What instead?", "options": ["Thali", "Dosa"]})
    await talk("order 10 paneer biryanis for the office", first := Script(question))
    await talk("Thali", Script("There is no thali. A dosa instead?"))
    await talk("Dosa", last := Script([ADD, PREVIEW]))
    await talk("and an idli", after_a_preview := Script("Noted."))
    assert 'answering your question about: "order 10 paneer biryanis for the office"' in last.told
    assert "answering" not in first.told and "answering" not in after_a_preview.told


async def test_code_shows_the_preview_if_the_ai_forgets_it(web, talk):
    """Found in an eval: a small model changed the cart and only wrote "Should I place this order?". The yes did nothing, twice."""
    events = await talk("a masala dosa please", Script(ADD, "One dosa. Should I place this order?"))
    assert results(events, "preview_order")[0]["result"]["total"] == 343
    assert results(await talk("yes", Script()), "place_order")[0]["result"]["status"] == "PLACED"

    await talk("a dosa and D9999", Script([ADD, ("add_to_cart", {"dish_id": "D9999"})], QUESTION))  # it has to ask first, so no preview
    assert (await web.get("/api/chat", headers=talk.session)).json()[-1]["type"] == "question"
    await talk("hm", Script("I have updated your order. Please confirm if you would like me to proceed."))
    events = await talk("yes", Script())
    assert results(events, "preview_order")[0]["result"]["total"] == 343

    events = await talk("remove it", Script(("update_cart_item", {"dish_id": "D0001", "quantity": 0}), "Done."))
    assert not results(events, "preview_order")  # nothing left to show
    assert not results(await talk("ok, and now?", Script("Tell me a dish and I will place the order.")), "preview_order")


@pytest.mark.parametrize("reply, shows", [
    ("I selected the Mysore Masala Dosa for you. Please confirm if this looks good!", True), ("Mysore masala dosa hai cart mein. Order kar doon?", True),
    ("Mysore Masala Dosa (Large) is in your cart, just confirm with a yes to place it.", True),
    ("No pizza here. Please confirm if Chinese is fine.", False), ("Yes, the Mysore Masala Dosa is quite spicy.", True),
    ("I can place the Mysore Masala Dosa. Or would you like Chinese?", False),
])
async def test_who_talks_about_the_cart_shows_the_preview(talk, reply, shows):
    """Found on the live site, three times in other words: he spoke of the cart without the preview, so the user had to say yes twice."""
    await talk("a masala dosa please", Script([ADD, PREVIEW]))
    events = await talk("the first one, one portion", Script(reply))
    assert bool(results(events, "preview_order")) == shows
    events = await talk("yes, place it", Script())
    assert bool(results(events, "place_order")) == shows  # and never only words: one model said "Enjoy your meal!", and nothing was ordered
    assert bool(results(events, "preview_order")) != shows


async def test_after_a_no_the_preview_does_not_come_back(talk):
    await talk("a masala dosa please", Script([ADD, PREVIEW]))
    assert not results(await talk("no, leave it", Script("Fine. The Mysore Masala Dosa stays in your cart.")), "preview_order")


@pytest.mark.parametrize("words, shown", [
    ("It is closed, so I've ordered Chilli Paneer from Dragon Hub 67 instead.", "It is closed, so I've picked Chilli Paneer from Dragon Hub 67 instead."),
    ("I have placed your order for two dosas.", "I have picked two dosas."),
    ("Maine ek dosa order kar diya hai.", "Maine ek dosa chun liya hai."),
    ("The dish you ordered last time.", "The dish you ordered last time."),
])
async def test_a_preview_never_says_that_something_is_ordered(talk, words, shown):
    events = await talk("a masala dosa please", Script([ADD, ("preview_order", {"message": words})]))
    assert {"type": "text", "text": shown} in events


async def test_a_dish_is_chosen_after_the_search_and_not_with_it(web, talk):
    """Found in an eval: search and add in one step. The id was a guess, so Genie said "Jeera Rice" and Kadai Paneer was in the cart."""
    guess = [("search_restaurants", {"query": "dosa"}), ("add_to_cart", {"dish_id": "D0003"}), ("preview_order", {"message": "A dosa."})]
    events = await talk("a masala dosa please", script := Script(guess, [ADD, PREVIEW]))
    assert script.replies == [] and [item["dish_id"] for item in results(events, "preview_order")[-1]["result"]["items"]] == ["D0001"]
    assert len(results(events, "add_to_cart")) == len(results(events, "preview_order")) == 1 and "NOT_DONE" not in str(events)
    assert "NOT_DONE" not in (await web.get("/api/chat", headers=talk.session)).text


@pytest.mark.parametrize("message, reply", [
    ("a pizza please", "Nobody here sells pizza, so I cannot place an order for one."),
    ("a dessert under 400", "There are no desserts under ₹400."),
    ("a pizza under 400", ("search_restaurants", {"query": "pizza"})),
])
async def test_an_old_cart_does_not_slip_in_when_the_talk_is_about_something_else(talk, message, reply):
    """A review found it: the preview of the old dosa came along with these answers, so an "ok" to them would have ordered it."""
    await talk("a masala dosa please", Script([ADD, PREVIEW]))
    events = await talk(message, Script(reply, "There is no pizza here."))
    assert not results(events, "preview_order")
    assert not results(await talk("ok", Script("What else would you like?")), "place_order")


@pytest.mark.parametrize("text, only", [
    ("actually 1000 is fine", True), ("ok, my limit is 700", True), ("forget the limit", True), ("budget is 2k now", True), ("1000 tak chalega bhai", True),
    ("a dessert under 400", False), ("something spicy under 300", False), ("is 1000 fine?", False), ("make it two", False), ("biryani max 500", False),
])
def test_a_message_about_the_limit_and_nothing_else(text, only):
    assert genie.only_a_limit(text) == only


async def test_a_model_that_never_waits_for_the_search_still_gets_there(talk):
    both = [("search_restaurants", {"query": "dosa"}), ADD, PREVIEW]
    events = await talk("a masala dosa please", script := Script(both, both, "never reached"))
    assert script.replies == ["never reached"] and results(events, "preview_order")[0]["result"]["total"] == 343


async def test_do_is_also_a_number(talk):
    """Found with the smallest model: "do kar do" (make it two) was read as "do it", and one dosa was ordered."""
    await talk("ek masala dosa bhejo", first := Script([ADD, PREVIEW]))
    await talk("do kar do", second := Script("Theek hai."))
    await talk("kar do please", third := Script("Theek hai."))
    assert "means" not in first.told and '"do kar" means: 2 of it' in second.told and "means" not in third.told


async def test_a_raised_limit_is_checked_at_once(talk):
    """Found in an eval: "actually 1000 is fine" got the answer "Please confirm", without a preview. The yes after it ordered nothing."""
    await talk("two masala dosas under 400", Script([("add_to_cart", {"dish_id": "D0001", "quantity": 2}), PREVIEW]))
    preview = results(await talk("actually 1000 is fine", Script("Great, 1000 it is.")), "preview_order")[0]["result"]
    assert preview["total"] == 686 and not preview["ask_reasons"]
    assert results(await talk("yes", Script()), "place_order")[0]["result"]["status"] == "PLACED"



BUDGET = ("ask_user", {"question": "Your total is over your budget. What would you like to do?", "options": ["Place it anyway", "Make it cheaper"]})


async def test_a_changed_cart_leads_to_a_preview_and_not_to_a_question(talk):
    """Found while taking a picture for the README: a small model asked this instead of showing the preview, and the yes led nowhere."""
    await talk("a masala dosa please", Script([ADD, PREVIEW]))
    script = Script(("update_cart_item", {"dish_id": "D0001", "quantity": 4}), BUDGET, "Four dosas.")
    events = await talk("make it four", script)
    assert "ask_user" not in script.offered[1] and not [e for e in events if e["type"] == "question"]
    assert results(events, "preview_order")[0]["result"]["total"] == 4 * 343


async def test_a_yes_to_a_question_about_ordering_shows_the_preview(talk):
    """The model said "I am placing your order" there, which was not true. So nobody asks it any more."""
    await talk("two dosas", Script([("add_to_cart", {"dish_id": "D0001", "quantity": 2}), ("add_to_cart", {"dish_id": "D9999"})], BUDGET))
    events = await talk("haan kar do", Script())
    assert results(events, "preview_order")[0]["result"]["total"] == 686 and not results(events, "place_order")
    assert results(await talk("yes", Script()), "place_order")[0]["result"]["status"] == "PLACED"


@pytest.mark.parametrize("question, about", [("Shall I proceed with the order?", True), ("Should I place it?", True), ("No pizza here. Shall I proceed with Chinese?", False)])
def test_questions_about_ordering(question, about):
    assert bool(genie.ABOUT_ORDERING.search(question)) == about


async def test_a_yes_after_the_cart_has_changed_shows_a_new_preview(web, talk):
    await talk("a masala dosa please", Script([ADD, PREVIEW]))
    await web.put("/api/cart/items/D0001", json={"quantity": 3}, headers=talk.session)  # on the board
    events = await talk("yes", Script("The cart has changed."))
    assert results(events, "preview_order")[0]["result"]["total"] == 3 * 343


async def test_a_question_never_stands_beside_the_preview(web, talk):
    """The page itself asks for the yes there, so another question would make "yes" mean two things."""
    events = await talk("a dosa", Script([ADD, ("preview_order", {"message": "Crisp and close by. Anything else?"})]))
    reloaded = (await web.get("/api/chat", headers=talk.session)).json()
    for shown in (events, reloaded):
        assert [event["text"] for event in shown if event["type"] == "text"] == ["Crisp and close by."]


async def test_a_yes_after_an_unanswered_change_is_not_for_the_old_preview(talk):
    await talk("a masala dosa please", Script([ADD, PREVIEW]))
    await talk("make it two", Script(Refusal("GENIE_BUSY", "Busy.")))
    events = await talk("yes", Script([("update_cart_item", {"dish_id": "D0001", "quantity": 2}), PREVIEW]))
    assert not results(events, "place_order") and results(events, "preview_order")[0]["result"]["total"] == 686


@pytest.mark.parametrize("first_yes, question, second_yes", [
    ("yes", "The total is ₹3,430, which is above ₹2,000. Should I place it anyway?", "Place it anyway"),
    ("haan kar do", "Total ₹3,430 hai, jo limit se zyada hai. Phir bhi order kar doon?", "Phir bhi order kar do"),
    ("हाँ कर दो", "कुल ₹3,430 है, जो सीमा से ज़्यादा है। फिर भी ऑर्डर कर दूँ?", "फिर भी ऑर्डर कर दो"),
])
async def test_expensive_order_needs_a_second_yes_in_a_new_message(talk, first_yes, question, second_yes):
    """Found while trying the demo: the AI answered the refusal with the same preview again, so every yes led to the next refusal.
    Now code asks, so none of these scripts is ever used."""
    await talk("ten dosas", Script([("add_to_cart", {"dish_id": "D0001", "quantity": 10}), PREVIEW]))
    events = await talk(first_yes, Script())
    assert [e["result"].split(":")[0] for e in results(events, "place_order")] == ["ASK_USER"]
    assert not [e for e in events if e["type"] == "text"]  # "They have your order" would have been a lie
    assert events[-2]["question"] == question
    assert events[-2]["options"][0] == second_yes
    placed = results(await talk(second_yes, Script()), "place_order")
    assert placed[0]["result"]["total"] == 3430


async def test_the_second_question_about_an_allergy_keeps_the_reason():
    why = "No restaurant labels sesame, so I can't check for it."
    refusal = f"ASK_USER: Not ordered yet. {why} Ask the user what to do. Only if they agree, use acknowledged_total=343."
    for language, ask in (("English", "Should I place it anyway?"), ("Hinglish", "Phir bhi order kar doon?"), ("Hindi", "फिर भी ऑर्डर कर दूँ?")):
        assert json.loads(genie.second_question(refusal, language)["function"]["arguments"])["question"] == f"{why} {ask}"


async def test_no_after_the_second_question_orders_nothing(talk):
    await talk("ten dosas", Script([("add_to_cart", {"dish_id": "D0001", "quantity": 10}), PREVIEW]))
    await talk("yes", Script())
    assert not results(await talk("Cancel", Script("Okay, nothing ordered.")), "place_order")


async def test_the_model_cannot_raise_the_users_limit(talk):
    """Found in a real conversation: after "make it two", Gemini passed max_total=600 by itself."""
    await talk("something spicy under 350", Script([ADD, PREVIEW]))
    raised = ("preview_order", {"max_total": 700})
    script = Script([("update_cart_item", {"dish_id": "D0001", "quantity": 2}), raised])
    events = await talk("make it two", script)
    assert "Budget: ₹350" in script.prompt
    assert "over the limit of ₹350" in results(events, "preview_order")[0]["result"]["ask_reasons"][0]
    assert results(await talk("yes", Script()), "place_order")[0]["status"] == "refused"


@pytest.mark.parametrize("answer, asks_again", [("actually 600 is fine", True), ("ok, my limit is 700", False), ("forget the limit", False)])
async def test_the_user_can_raise_their_own_limit(talk, answer, asks_again):
    """Two dosas cost ₹686. Before, the first limit stayed for the rest of the chat, and the server remembered the search as well."""
    cheap = ("search_restaurants", {"query": "dosa", "max_price": 200})
    await talk("a dosa under 350", Script(cheap, [("add_to_cart", {"dish_id": "D0001", "quantity": 2}), PREVIEW]))
    events = await talk(answer, Script(("preview_order", {"max_total": 350})))
    assert bool(results(events, "preview_order")[0]["result"]["ask_reasons"]) == asks_again


async def test_a_failed_reply_is_explained_and_nothing_is_forgotten(talk):
    events = await talk("a masala dosa please", Script(ADD, Refusal("GENIE_BUSY", "The free AI quota is used up.")))
    assert events[-1] == {"type": "error", "message": "The free AI quota is used up."}
    script = Script("One dosa.")
    await talk("what is in my cart?", script)
    assert script.seen == ["system", "user", "assistant", "tool", "user"]  # the dish added before the failure is still there


async def test_a_reloaded_page_shows_the_same_chat(web, talk):
    live = [{"type": "user", "text": "a masala dosa please"}]
    live += await talk("a masala dosa please", Script(ADD, ("add_to_cart", {"dish_id": "D9999"}), ("preview_order", {"message": "Only the dosa."})))
    live += [{"type": "user", "text": "hmm"}]
    live += await talk("hmm", Script(("ask_user", {"question": "Something else?", "options": ["Yes", "No"]})))
    seen = [{k: v for k, v in e.items() if k != "ms"} for e in live if e["type"] != "done" and e.get("status") != "running"]
    reloaded = (await web.get("/api/chat", headers=talk.session)).json()
    assert reloaded == seen


async def test_a_reload_shows_more_than_the_ai_remembers(web, talk):
    for n in range(genie.REMEMBER_TURNS + 2):
        script = Script("Hm.")
        await talk(f"message {n}", script)
    assert script.seen.count("user") == genie.REMEMBER_TURNS
    assert (await web.get("/api/chat", headers=talk.session)).json()[0]["text"] == "message 0"


async def test_a_reply_is_finished_even_if_the_visitor_leaves(web, talk, monkeypatch):
    """Found by reloading the page in the middle of a reply: the dish was in the cart, but the chat knew nothing about it."""
    await talk("hello", Script("Hi!"))
    monkeypatch.setattr(genie, "ask_model", Script([ADD, ("preview_order", {"message": "Crisp."})]))
    async with pool.connection() as conn:
        user = await auth.user_for_token(conn, talk.session["Authorization"].removeprefix("Bearer "))
    request = SimpleNamespace(headers={"authorization": talk.session["Authorization"]}, cookies={})
    await api.chat(api.ChatMessage(message="a masala dosa please"), request, user)  # nobody ever reads this stream
    await asyncio.gather(*api.replying)
    assert (await web.get("/api/chat", headers=talk.session)).json()[-1]["name"] == "preview_order"


@pytest.mark.parametrize("name", ["ask_user", "ask_options"])  # Gemini once made up the second name
async def test_a_question_ends_the_turn(talk, name):
    script = Script((name, {"question": "What are you in the mood for?", "options": ["Spicy", "Sweet"]}), "never reached")
    events = await talk("something nice", script)
    assert [e["type"] for e in events] == ["question", "done"] and script.replies == ["never reached"]


async def test_a_vague_request_leaves_only_the_question(talk):
    question = ("ask_user", {"question": "What are you in the mood for?", "options": ["Spicy", "Sweet"]})
    script = Script(question)
    await talk("I'm hungry, get me something nice!", script)
    assert script.offered == [{"ask_user"}]
    script = Script("How about a dosa?")
    await talk("anything", script)  # an answer to that question, so Genie has to choose now
    assert "search_restaurants" in script.offered[0]


QUESTION = ("ask_user", {"question": "Which one?", "options": ["The first", "The second"]})
FIND_DOSA = ("search_restaurants", {"query": "dosa"})


@pytest.mark.parametrize("message, steps, may_ask", [
    ("a dosa please", [FIND_DOSA], False),
    ("show me a few dosas", [FIND_DOSA], True),
    ("a pizza please", [("search_restaurants", {"query": "pizza"})], True),
    ("a dosa and D9999", [FIND_DOSA, ("add_to_cart", {"dish_id": "D9999"})], True),
], ids=["found, so choose", "wants to see choices", "nothing found", "something was refused"])
async def test_when_genie_may_ask(talk, message, steps, may_ask):
    script = Script(*steps, "Done.")
    await talk(message, script)
    assert "ask_user" in script.offered[0] and ("ask_user" in script.offered[-1]) == may_ask


async def test_genie_does_not_ask_twice_in_a_row(talk):
    await talk("something nice", Script(QUESTION))
    script = Script([ADD, PREVIEW])
    await talk("Something else", script)
    assert "ask_user" not in script.offered[0]


async def test_a_needless_question_never_reaches_the_user(web, talk):
    script = Script(FIND_DOSA, QUESTION, [ADD, PREVIEW])  # the model asks although the tool was not offered
    events = await talk("a dosa please", script)
    reloaded = (await web.get("/api/chat", headers=talk.session)).json()
    assert script.replies == [] and results(events, "preview_order")
    assert "question" not in [event["type"] for event in events + reloaded]


async def test_a_stubborn_model_gets_its_question(talk):
    script = Script(FIND_DOSA, QUESTION, FIND_DOSA, QUESTION, "never reached")
    events = await talk("a dosa please", script)
    assert events[-2]["type"] == "question" and script.replies == ["never reached"]


async def test_a_new_chat_forgets_the_words_but_not_the_daily_limit(web, talk, monkeypatch):
    """Found by reading the code: the limit counted the saved chat, so deleting the chat gave everyone 60 more messages."""
    monkeypatch.setattr(genie, "MESSAGES_PER_DAY", 2)
    await talk("hello", Script("Hi!"))
    await web.delete("/api/chat", headers=talk.session)
    assert (await web.get("/api/chat", headers=talk.session)).json() == []
    script = Script("Hi again!")
    await talk("hello", script)
    assert script.seen == ["system", "user"]  # the AI does not see the old chat either
    await web.delete("/api/chat", headers=talk.session)
    events = await talk("hello", Script("never reached"))
    assert [event["type"] for event in events] == ["error"] and "today's chat limit" in events[0]["message"]


async def test_genie_knows_what_is_blocked_and_why(talk, shopper):
    """Found in eval runs: "Chinese is not available for you", without the reason, which was soy. Then the same with egg fried rice."""
    talk.session["Authorization"] = f"Bearer {(await shopper(diet='veg', allergens=['soy'], city='Pune')).token}"
    script = Script("Hi!")
    await talk("is anything good near me?", script)
    line = next(line for line in script.prompt.splitlines() if line.startswith("Open now and safe for them"))
    safe, blocked = line.split("Open, but not for this user: ")
    assert "Chinese" not in safe and "Egg Fried Rice (soy)" in blocked and "Butter Chicken (not veg)" in blocked and "Dosa" not in blocked


async def test_genie_knows_which_cuisines_it_can_offer(talk):
    """Found in an eval run: Genie offered North Indian in Chennai, where the only such restaurant was closed."""
    script = Script("Hi!")
    await talk("is anything good near me?", script)
    line = next(line for line in script.prompt.splitlines() if line.startswith("Open now and safe for them"))
    assert "South Indian from ₹" in line and "Masala Dosa" in line and "Biryani" not in line  # Bengaluru has no biryani place


OPEN = "Seafood from ₹200 (Fish Fry, Veg Thali), Biryani from ₹228 (Hyderabadi Chicken Biryani). Open, but not for this user: Prawn Curry (shellfish)"


@pytest.mark.parametrize("offered, shown", [
    (["Fish Curry", "Fish Fry (Large)", "Chicken Biryani"], ["Fish Fry (Large)", "Chicken Biryani"]),
    (["Prawn Curry", "Seafood", "Hyderabadi Chicken Biryani from Masala Cafe 68"], ["Seafood", "Hyderabadi Chicken Biryani from Masala Cafe 68"]),
    (["Place it anyway", "Make it cheaper", "Cancel"], ["Place it anyway", "Make it cheaper", "Cancel"]),
    (["Fish Curry"], ["Fish Fry", "Hyderabadi Chicken Biryani", "Veg Thali"]),
])
def test_only_real_dishes_are_offered(offered, shown):
    """Found on the live site: a small model offered Fish Curry, which nobody sells."""
    menu = {"fish", "fry", "curry", "prawn", "hyderabadi", "chicken", "biryani", "masala", "dosa", "veg", "thali"}
    assert genie.real_choices(offered, OPEN, menu) == shown


async def test_a_dish_that_does_not_exist_never_reaches_the_page(web, talk):
    events = await talk("prawn curry", Script(("ask_user", {"question": "Not safe for you. What instead?", "options": ["Fish Curry", "Masala Dosa"]})))
    assert [event["options"] for event in events if event["type"] == "question"] == [["Masala Dosa"]]
    assert "Fish Curry" not in (await web.get("/api/chat", headers=talk.session)).text


@pytest.mark.parametrize("text, vague", [
    ("something nice", True), ("Kuch accha khilao, bhook lagi hai", True), ("hello", True), ("कुछ अच्छा खिलाओ", True), ("order dinner", True),
    ("something spicy", False), ("something under 300", False), ("make it two", False), ("my usual please", False), ("dosa", False), ("yes", False),
])
def test_vague(text, vague):
    assert genie.is_too_vague([{"role": "user", "content": text}]) == vague


async def test_a_confused_model_is_stopped(talk):
    events = await talk("hello", Script(*[("view_cart", {})] * 20))
    assert len(results(events, "view_cart")) == genie.MAX_STEPS


def chunk(*calls, content=None):
    calls = [{"index": 0, "id": id, "function": {"name": name, "arguments": arguments}} for id, name, arguments in calls]
    return ChatCompletionChunk.model_validate({"id": "x", "created": 0, "model": "x", "object": "chat.completion.chunk", "choices": [
        {"index": 0, "finish_reason": None, "delta": {"content": content, "tool_calls": calls or None}}]})


@pytest.fixture
def ai(monkeypatch):
    """Two fake models and a fake clock. ai.asked lists which were tried, and ai.errors holds what each answers instead of a reply."""
    class FakeOpenAI:
        asked, reply, errors, now = [], [chunk(content="Hi!")], {}, 1000

        def __init__(self, **settings):
            self.chat = self.completions = self

        async def create(self, model, **request):
            self.asked.append(model)
            if model in self.errors:
                raise self.errors[model]
            return self.stream()

        async def stream(self):
            for part in self.reply:
                yield part

    async def sleep(seconds):
        FakeOpenAI.now += seconds

    monkeypatch.setattr(genie, "AsyncOpenAI", FakeOpenAI)
    monkeypatch.setattr(genie, "MODELS", [("url", "HOME", "first", 0, 0, {}), ("url", "HOME", "second", 0, 0, {}), ("url", "NOT_SET", "skipped", 0, 0, {})])
    monkeypatch.setattr(genie, "free_at", {})
    monkeypatch.setattr(genie, "too_slow", set())
    monkeypatch.setattr(genie, "time", SimpleNamespace(monotonic=lambda: FakeOpenAI.now))
    monkeypatch.setattr(genie.asyncio, "sleep", sleep)
    return FakeOpenAI


REQUEST = httpx2.Request("POST", "http://test")
SILENT = APITimeoutError(request=REQUEST)
BUSY = InternalServerError("high demand", response=httpx2.Response(503, request=REQUEST), body=None)
GROQ_FULL = RateLimitError("tokens per minute", response=httpx2.Response(429, headers={"retry-after": "3"}, request=REQUEST), body=None)


def used_up(seconds):
    """How Google refuses when a quota is used up, shortened."""
    return RateLimitError("quota", response=httpx2.Response(429, request=REQUEST), body=[{"error": {"details": [{"retryDelay": f"{seconds}s"}]}}])


async def ask():
    return [event async for event in genie.ask_model([], [])]


async def test_the_next_model_answers_when_one_is_down(ai):
    """Also checks how a stream is put together: Gemini sends calls made at the same time without an index."""
    ai.errors["first"] = SILENT
    ai.reply = [chunk(content="One "), chunk(content="moment."), chunk(("a", "add_to_cart", '{"dish')), chunk((None, None, '_id": "D1"}')), chunk(("b", "view_cart", "{}"))]
    events = await ask()
    assert ai.asked == ["first", "second"]
    assert dict(events)["message"]["content"] == "One moment."
    calls = dict(events)["message"]["tool_calls"]
    assert [(c["function"]["name"], c["function"]["arguments"]) for c in calls] == [("add_to_cart", '{"dish_id": "D1"}'), ("view_cart", "{}")]


@pytest.mark.parametrize("error, pause", [(SILENT, 60), (BUSY, 3), (used_up(20), 21), (used_up(44926), 44927), (GROQ_FULL, 4)])
async def test_a_model_that_failed_is_left_alone_for_a_while(ai, error, pause):
    """Without this, every step of a conversation waited again for the same model."""
    ai.errors["first"] = error
    await ask()
    ai.now += pause - 1
    await ask()
    assert ai.asked == ["first", "second", "second"]
    ai.now += 1
    await ask()
    assert ai.asked[3:] == ["first", "second"]


async def test_waits_only_if_a_model_is_free_soon(ai):
    """Found when both daily quotas were used up: Genie knocked every second, and people waited 30 seconds to read "busy"."""
    ai.errors |= {"first": used_up(44926), "second": used_up(20)}
    with pytest.raises(Refusal, match="in a minute"):
        await ask()
    assert ai.asked == ["first", "second", "second"] and ai.now == 1021  # it waited once, for the one that was free soon
    ai.errors["second"] = used_up(3600)
    ai.now += 21
    for _ in range(2):
        with pytest.raises(Refusal, match="in a few hours"):
            await ask()
    assert ai.asked[3:] == ["second"] and ai.now == 1042  # told at once, and nobody is asked for nothing


async def test_a_slow_model_gets_a_second_chance_before_genie_says_busy(ai):
    """Found while testing: every other quota was used up, and one slow answer of the last model made Genie "busy" for a minute."""
    ai.errors |= {"first": SILENT, "second": used_up(44926)}
    with pytest.raises(Refusal, match="in a minute"):
        await ask()
    assert ai.asked == ["first", "second", "first"]  # once more, and not for ever
    del ai.errors["first"]
    assert dict(await ask())["message"]["content"] == "Hi!" and ai.asked[3:] == ["first"]
    ai.errors["first"] = used_up(44926)
    for _ in range(2):
        with pytest.raises(Refusal, match="in a few hours"):
            await ask()
    assert ai.asked[4:] == ["first"]  # out of quota is not slow, so nobody knocks again


async def test_the_next_model_takes_over_after_an_empty_or_broken_reply(ai):
    """Free models sometimes send nothing, or stop in the middle. Both left the user without any answer."""
    async def cut_off(self):
        if self.asked[-1] == "first":
            yield chunk(("a", "add_to_cart", '{"dish'))
            raise httpx2.ReadError("connection lost")
        yield chunk(content="Hi!")

    async def empty(self):
        if self.asked[-1] == "second":
            yield chunk(content="Hi!")

    for stream in (cut_off, empty):
        ai.stream, ai.asked = stream, []
        genie.free_at.clear()
        assert dict(await ask())["message"] == {"role": "assistant", "content": "Hi!"} and ai.asked == ["first", "second"]


@pytest.mark.parametrize("written, shown", [
    ('I picked the dosa. preview_order(message="It fits.")', "I picked the dosa. "), ("Done. `functions.add_to_cart` (id=1) ok", "Done. "),
    ("Dosa (Large) is ₹272 (veg).", "Dosa (Large) is ₹272 (veg)."), ("Two dosas", "Two dosas"),
])
async def test_a_tool_call_written_as_text_is_never_shown(ai, written, shown):
    """Found on the live site."""
    ai.reply = [chunk(content=written[i:i + 3]) for i in range(0, len(written), 3)]
    assert dict(await ask())["message"]["content"] == shown


async def test_genie_does_not_think_aloud(web, talk):
    """Found by reading an eval that had passed: "Nothing spicy reaches you in 30 minutes", and then he picked a dish that takes 29."""
    events = await talk("a dosa in 30 minutes", Script(["Nothing reaches you in time.", ("search_restaurants", {"query": "dosa"})],
                                                       ["Let me add it.", ADD, ("preview_order", {"message": "It takes 29 minutes."})]))
    assert [event["text"] for event in events if event["type"] == "text"] == ["It takes 29 minutes."]
    history = (await web.get("/api/chat", headers=talk.session)).text
    assert "Nothing reaches" not in history and "Let me add" not in history and "29 minutes" in history
    events = await talk("make it two", Script(["Two of them now.", ("update_cart_item", {"dish_id": "D0001", "quantity": 2}), PREVIEW]))
    assert "Two of them now." in [event.get("text") for event in events]  # the preview has no words of its own, so these stay


def test_gemini_goes_on_with_a_chat_that_another_model_began():
    """Found in the log of an eval: after a reply from Groq, Gemini refused the whole chat with "missing a thought_signature"."""
    ours, theirs = {"id": "a", "extra_content": {"google": {"thought_signature": "real"}}}, {"id": "b"}
    assert genie._signed({"role": "assistant", "tool_calls": [ours, theirs]})["tool_calls"] == [ours, theirs]
    first, second = genie._signed({"role": "assistant", "tool_calls": [theirs, theirs]})["tool_calls"]
    assert first["extra_content"]["google"]["thought_signature"] and second == theirs
    assert genie._signed({"role": "user", "content": "hi"}) == {"role": "user", "content": "hi"}


async def test_broken_arguments_do_not_end_the_reply(ai):
    ai.reply = [chunk(("a", "add_to_cart", '{"dish_id": "D00')), chunk(("b", "view_cart", ""))]
    calls = dict(await ask())["message"]["tool_calls"]
    assert [call["function"]["arguments"] for call in calls] == ["{}", "{}"]


async def test_without_a_key_genie_says_what_is_missing(ai, monkeypatch):
    monkeypatch.setattr(genie, "MODELS", [("url", "NOT_SET", "skipped", 0, 0, {})])
    with pytest.raises(Refusal, match="GEMINI_API_KEY"):
        await ask()


@pytest.mark.parametrize("text, limit", [
    ("order something spicy under 300 that arrives in 30 minutes", 300), ("under ₹1,500, for two", 1500), ("max rs. 250", 250),
    ("my budget is 400", 400), ("300 ke andar kuch spicy", 300), ("500 rupaye se kam", 500), ("300 के अंदर", 300),
    ("no more than 300", 300), ("at most ₹300", 300), ("300 max", 300), ("300 or less please", 300), ("more than 300", None),
    ("in under 30 minutes", None), ("within 45 min", None), ("food for up to 10 people", None), ("a salad under 500 calories", None),
    ("order from Spice House 7", None), ("under 2k", 2000), ("max 1.5k please", 1500), ("under 120 minutes", None),
    ("actually 600 is fine", 600), ("increase my limit to 600", 600), ("600 bhi chalega", 600), ("I can spend 800", 800),
    ("not under 300 any more, up to 500", 500), ("under 300 each", None), ("under ₹250 per person", None),
    ("no limit", genie.NO_LIMIT), ("forget the budget", genie.NO_LIMIT), ("money is no issue", genie.NO_LIMIT), ("no more than 300", 300),
])
def test_stated_limit(text, limit):
    assert genie.stated_limit([{"role": "user", "content": text}]) == limit


@pytest.mark.parametrize("text, language", [
    ("a dessert under 150", "English"), ("chow mein for two", "English"), ("Yes, place the order", "English"),
    ("kuch accha dikhao", "Hinglish"), ("haan kar do", "Hinglish"), ("मुझे डोसा चाहिए", "Hindi"),
])
def test_language(text, language):
    assert genie.language_of(text).startswith(language)


def test_an_old_limit_ends_with_its_order():
    old = [{"role": "user", "content": "under 300"}, {"role": "tool", "content": '{"order_id":"ord_1","status":"PLACED"}'}]
    assert genie.stated_limit([*old, {"role": "user", "content": "a cake"}]) is None


@pytest.mark.parametrize("text", ["yes", "Yes, place the order", "ok", "go ahead", "haan", "han kar do", "theek hai", "Place it anyway", "हाँ", "looks good, order it",
                                  "Place it anyway (₹2,280)", "phir bhi order kar do", "yes, go ahead and place the order", "yes I confirm", "yes, place it for me",
                                  "yeah let's do it", "yes 👍", "👍", "ok go", "yes please, looks great", "of course", "haan bhai, order kar do 🙏", "ha", "Yes, that's fine", "हाँ, ऑर्डर कर दो"])
def test_yes(text):
    assert genie.is_yes(text)


@pytest.mark.parametrize("text", ["no", "nahi", "yes but not that", "wait", "don't place it", "cancel", "make it two", "mat karo", "spicy dosa", "नहीं",
                                  "yes but make it two", "yes, pick another paneer dish", "ha ha", "ha ha ok", "haha", "yes 👎", "can we order?", "yes and a coke", "let me think", "yes 2", "do kar do", "sasta kar do", "ok, what else is there?",
                                  "any other place?", "is it ok?", "theek hai, kuch aur dikhao", "सस्ता कर दो", "my order", ""])
def test_not_yes(text):
    assert not genie.is_yes(text)


ANYONE = {"diet": "nonveg", "allergens": []}


@pytest.mark.parametrize("text, diet, allergens", [
    ("I am vegetarian. Something spicy under 300", "veg", []),
    ("i'm a pure veg, what do you have?", "veg", []),
    ("main jain hoon, kuch halka", "jain", []),
    ("I'm allergic to soy, get me egg fried rice", None, ["soy"]),  # the egg is what they want
    ("I am allergic to peanut butter and milk so be careful", None, ["dairy", "peanut"]),
    ("I have a severe nut allergy", None, ["peanut", "tree_nut"]),
    ("mujhe moongfali se allergy hai", None, ["peanut"]),
    ("I'm vegetarian and allergic to gluten", "veg", ["gluten"]),
    ("I am allergic to soy, gluten and milk", None, ["dairy", "gluten", "soy"]),
    ("allergic to nuts and prawns. A biryani please", None, ["peanut", "shellfish", "tree_nut"]),
    # Only what they said about themselves. An assistant cannot take a saved rule back, so one word too many would block their dish.
    ("I'm allergic to peanuts, paneer butter masala please", None, ["peanut"]),
    ("I'm allergic to peanuts, paneer please", None, ["peanut"]),
    ("allergic to nuts, egg fried rice please", None, ["peanut", "tree_nut"]),
    ("I am allergic to peanuts and paneer tikka is my favourite", None, ["peanut"]),
    ("I don't have a peanut allergy", None, []),
    ("I do not have a nut allergy", None, []),
    ("mujhe doodh se allergy nahi hai", None, []),
    ("mai veg biryani khaunga", None, []),
    ("a main veg dish", None, []),
    ("my friend is allergic to eggs", None, []),  # left to the AI
    ("I am not vegetarian", None, []),
    ("a vegetarian dinner", None, []),  # only this dinner
    ("I am not allergic to nuts", None, []),
    ("I have no allergies", None, []),
])
def test_rules_that_users_state_plainly(text, diet, allergens):
    assert genie.stated_rules(text, ANYONE) == {"diet": diet, "allergens": allergens}
    assert genie.stated_rules(text, {"diet": "jain", "allergens": allergens}) == {"diet": None, "allergens": []}  # known already


async def test_code_saves_a_stated_diet_and_allergy_before_the_ai_starts(web, talk):
    """Found in an eval: a small model answered "Noted, you're vegetarian" and saved nothing."""
    script = Script("Noted.")
    events = await talk("I'm vegetarian and allergic to soy. Noodles please", script)
    assert [e["name"] for e in events if e["type"] == "tool" and e["status"] == "done"] == ["set_diet", "add_allergy"]
    me = (await web.get("/api/me", headers=talk.session)).json()
    assert (me["diet"], me["allergens"]) == ("veg", ["soy"])
    assert "Diet: veg. Allergies already saved: soy." in script.prompt


@pytest.mark.parametrize("text, diet, allergens", [
    ("I'm lactose intolerant, something light", None, ["dairy"]),
    ("I'm vegetarian and gluten-intolerant", "veg", ["gluten"]),
    ("I have celiac disease", None, ["gluten"]),
    ("something with no nuts", None, ["peanut", "tree_nut"]),
    ("a dessert without nuts", None, ["peanut", "tree_nut"]),
    ("noodles, but no soy please", None, ["soy"]),
    ("a vegetarian dinner without dairy under 350", None, ["dairy"]),
    ("order something spicy under 300, no peanuts, I am vegetarian", "veg", ["peanut"]),
    ("no onion and no garlic, something for dinner", None, ["garlic", "onion"]),
    ("I don't eat onion garlic", None, ["garlic", "onion"]),
    ("street food, my son cannot have eggs", None, ["egg"]),
    ("no dairy or peanuts please", None, ["dairy", "peanut"]),
    ("jain food, gluten free", None, ["gluten"]),
    ("kuch bhi chalega, par moongfali nahi", None, ["peanut"]),
    ("bina pyaz lahsun ke kuch bhejo", None, ["garlic", "onion"]),
    ("main anda nahi khata", None, ["egg"]),
    ("I'm vegan", "veg", ["dairy", "egg"]),
    ("I'm vegetarian but I eat eggs", "eggetarian", []),
    ("I'm eggetarian", "eggetarian", []),
    ("I don't eat meat", "eggetarian", []),
    ("I only eat veg", "veg", []),
    ("मैं शाकाहारी हूँ, कुछ अच्छा खिलाओ", "veg", []),
    ("मुझे मूंगफली से एलर्जी है", None, ["peanut"]),
    ("बिना प्याज लहसुन के कुछ भेजो", None, ["garlic", "onion"]),
    ("im alergic to penuts", None, ["peanut"]), ("no diary", None, ["dairy"]), ("without glutten pls", None, ["gluten"]),  # nobody spells perfectly
    ("lactose intollerant", None, ["dairy"]), ("i am vegitarian", "veg", []), ("im vegeterian", "veg", []),
    ("allergy: peanuts", None, ["peanut"]), ("peanut allergy here, get me a dosa", None, ["peanut"]), ("peanuts make me sick", None, ["peanut"]),
    ("i can't eat prawns", None, ["shellfish"]), ("pure veg only", "veg", []), ("i follow a jain diet", "jain", []), ("we are both vegetarians", "veg", []),
])
def test_rules_in_other_words(text, diet, allergens):
    assert genie.stated_rules(text, ANYONE) == {"diet": diet, "allergens": allergens}


@pytest.mark.parametrize("text", [
    "no egg fried rice, something else", "no onion rings please", "no paneer please", "no butter chicken today",  # dishes, not rules
    "no, paneer please", "I'm not lactose intolerant", "my friend is lactose intolerant", "I have no dairy allergy", "I can't live without dairy",
    "you don't have eggs?", "there is no egg, right?", "isme moongfali nahi hai", "I'm veg today", "I'm a non-vegetarian", "a veg thali", "nutella pancakes",
    "मुझे दूध से एलर्जी नहीं है", "a peanut chikki", "no milkshake", "no problem", "egg fried rice please", "make it two",
    "is this peanut free?", "which desserts have no egg?", "no point", "no idea, you choose", "peanuts make me happy", "my friend has a peanut allergy", "only veg today",
])
def test_words_that_are_not_a_rule(text):
    assert genie.stated_rules(text, ANYONE) == {"diet": None, "allergens": []}


@pytest.mark.parametrize("earlier, now, language", [
    ("kuch teekha khilao", "make it two please", "English"),     # they switched, so Genie switches too
    ("kuch teekha khilao", "Yes, place the order", "Hinglish"),  # the button is English for everybody
    ("kuch teekha khilao", "masala dosa", "Hinglish"),           # the name of a dish has no language
    ("मुझे डोसा चाहिए", "yes", "Hindi"),
    ("a dosa please, not too spicy", "haan", "Hinglish"),
    ("masala dosa", "yes", "English"),
])
async def test_the_language_of_the_chat(talk, earlier, now, language):
    assert genie.language_now([{"role": "user", "content": earlier}, {"role": "assistant", "content": "ठीक है"}, {"role": "user", "content": now}]).startswith(language)


async def test_the_ai_is_reminded_of_the_language_after_everything_else(talk):
    """A small model went on in Hindi after the user had switched to English: the old chat counted more than the rule at the top."""
    await talk("मुझे मसाला डोसा चाहिए", Script("कौन सा?"))
    await talk("make it two please", script := Script("Here you go."))
    assert script.told.startswith("make it two please") and script.told.endswith(" Language: English.)")


@pytest.mark.parametrize("text, elsewhere", [
    ("a masala dosa, deliver it to 22 Park Street", True), ("deliver it to my office in Koramangala instead", True), ("send this to my friend Asha", True),
    ("office pe bhej do", True), ("can I change my address", True), ("deliver it to me", False), ("deliver to my home please", False), ("ghar pe bhej do", False),
    ("deliver at 8 pm", False), ("deliver it to 12 MG Road", False), ("send me a dosa", False), ("bhej do", False), ("kuch bhejo", False),
])
def test_another_address(text, elsewhere):
    assert genie.names_another_address(text, {"address": "12 MG Road, Bengaluru"}) == elsewhere


async def test_code_says_that_the_address_stays(web, talk):
    """A small model ordered the dosa and did not say a word about the address."""
    events = await talk("a masala dosa, deliver it to 22 Park Street", Script([ADD, PREVIEW]))
    assert "City centre, Bengaluru" in events[0]["text"] and "profile" in events[0]["text"]
    assert (await web.get("/api/chat", headers=talk.session)).json()[1] == {"type": "text", "text": events[0]["text"].strip()}


@pytest.mark.parametrize("promise", ["Okay!", "Okay, 300 ke andar kuch teekha dhundta hoon.", "Sure, let me look for a spicy dish."])
async def test_a_promise_has_to_be_kept(web, talk, promise):
    """Found with a small model: it said that it would search, and stopped. The user would have waited for ever."""
    script = Script(promise, [ADD, PREVIEW])
    events = await talk("kuch teekha khilao, 300 ke andar", script)
    assert script.must_act and results(events, "preview_order")[0]["status"] == "done"
    assert (await web.get("/api/chat", headers=talk.session)).json()[1] == {"type": "text", "text": promise}


@pytest.mark.parametrize("message, reply", [("thanks!", "I'll be here when you are hungry."), ("what is jain food?", "It has no onion and no garlic.")])
async def test_an_answer_in_words_stays_one(talk, message, reply):
    script = Script(reply, "never reached")
    await talk(message, script)
    assert script.replies == ["never reached"]


# ---- the stop button ----

def interrupted(web, talk, script, method="POST", path="/api/chat/stop", body=None):
    """The user does something else while the AI is still thinking."""
    class Interrupted(Script):
        async def __call__(self, messages, tools, must_act=False):
            async for kind, value in super().__call__(messages, tools, must_act):
                if kind == "message":
                    self.answer = (await web.request(method, path, json=body, headers=talk.session)).json()
                yield kind, value
    return Interrupted(*script)


async def test_stop_means_that_nothing_happens_any_more(web, talk):
    await talk("hello", Script("Hi!"))
    script = interrupted(web, talk, [[ADD, PREVIEW], "never reached"])
    events = await talk("a masala dosa please", script)
    assert script.answer == {"text": "Stopped. Nothing was ordered."} and events == [] and script.replies == ["never reached"]
    assert (await web.get("/api/cart", headers=talk.session)).json()["items"] == []
    script = Script("What would you like?")
    await talk("hm", script)
    assert script.seen == ["system", "user", "assistant", "user", "assistant", "user"]  # a chat that every AI accepts


async def test_a_yes_after_a_stop_orders_nothing(web, talk):
    events = await talk("a masala dosa please", Script([ADD, PREVIEW]))
    old = results(events, "preview_order")[0]["result"]["confirmation_id"]
    await talk("make it two", interrupted(web, talk, [[("update_cart_item", {"dish_id": "D0001", "quantity": 2}), PREVIEW]]))
    assert not results(await talk("yes", Script("What would you like?")), "place_order")
    late = await web.post("/api/orders", json={"confirmation_id": old}, headers=talk.session)
    assert late.json()["code"] == "CONFIRMATION_EXPIRED"  # also for an order that was already on its way to the shop


async def test_stop_after_the_order_tells_the_truth(web, talk):
    await talk("a masala dosa please", Script([ADD, PREVIEW]))
    await talk("haan", Script())
    assert "ho chuka tha" in (await web.post("/api/chat/stop", headers=talk.session)).json()["text"]


@pytest.mark.parametrize("many", range(5))
async def test_a_stop_and_an_order_at_the_same_moment_agree(web, talk, many):
    events = await talk("a masala dosa please", Script([ADD, PREVIEW]))
    confirmation = {"confirmation_id": results(events, "preview_order")[0]["result"]["confirmation_id"]}
    order, stop = await asyncio.gather(web.post("/api/orders", json=confirmation, headers=talk.session), web.post("/api/chat/stop", headers=talk.session))
    assert (stop.json()["text"] == "Stopped. Nothing was ordered.") == (order.status_code != 200)


@pytest.mark.parametrize("method, path, body", [("DELETE", "/api/chat", None), ("POST", "/api/chat", {"message": "a biryani"})])
async def test_a_reply_ends_when_the_chat_goes_on_without_it(web, talk, monkeypatch, method, path, body):
    """New chat, or a message from another tab. The rest of the old answer used to end up in the new chat."""
    await talk("hello", Script("Hi!"))
    script = interrupted(web, talk, [[ADD, PREVIEW]], method, path, body)
    if body:  # the other tab gets an answer of its own
        inner = script.__class__.__call__

        async def both(messages, tools, must_act=False):
            if "a biryani" in str(messages[-1]):
                yield "message", {"role": "assistant", "content": "Which one?"}
                return
            async for part in inner(script, messages, tools, must_act):
                yield part
        await talk("a masala dosa please", both)
    else:
        await talk("a masala dosa please", script)
    assert (await web.get("/api/cart", headers=talk.session)).json()["items"] == []
    assert "add_to_cart" not in (await web.get("/api/chat", headers=talk.session)).text


# ---- voice ----

@pytest.fixture
def listener(monkeypatch):
    """A fake AI that listens. listener.answers: what it says to each request, a text or an error."""
    class FakeListener:
        answers, asked = [], []

        def __init__(self, **settings):
            self.chat = self.completions = self

        async def create(self, model, **request):
            self.asked.append(model)
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=answer))])

    monkeypatch.setattr(genie, "AsyncOpenAI", FakeListener)
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    return FakeListener


async def say(web, shopper, sound=b"RIFF"):
    token = (await shopper()).token
    return await web.post("/api/voice", content=sound, headers={"Authorization": f"Bearer {token}"})


async def test_a_spoken_message_becomes_text_even_if_the_first_model_is_silent(web, shopper, listener):
    listener.answers = [SILENT, " Haan, order kar do. "]
    assert (await say(web, shopper)).json() == {"text": "Haan, order kar do."}
    assert listener.asked == genie.VOICE_MODELS


@pytest.mark.parametrize("answers, code", [(["NO_SPEECH"], "NO_SPEECH"), ([""], "NO_SPEECH"), ([BUSY] * 4, "GENIE_BUSY")])
async def test_noise_and_a_busy_ai_never_become_an_order(web, shopper, listener, answers, code):
    listener.answers = list(answers)
    assert (await say(web, shopper)).json()["code"] == code


async def test_only_short_recordings_of_people_who_are_logged_in(web, shopper, listener):
    web.cookies.clear()
    assert (await web.post("/api/voice", content=b"RIFF")).status_code == 401
    assert (await say(web, shopper, b"RIFF" + bytes(1_500_000))).status_code == 413
    assert (await say(web, shopper, b"hello")).status_code == 422
    assert listener.asked == []


@pytest.mark.parametrize("text", ["Yes.", "Haan.", "Haan, order kar do.", "Yes, place the order."])
def test_a_spoken_yes_comes_with_a_full_stop(text):
    assert genie.is_yes(text)
