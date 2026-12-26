# Architecture

One idea runs through this project: **the AI may choose the food, but only code may keep the promises.** Diet, allergies, budget and "wait for my yes" are checked on the server, on every call, no matter which assistant is asking.

## The pieces

```mermaid
flowchart LR
    Browser["Website<br/>front page, chat, menu"] -->|"/api"| REST
    Friend["Friend with a shared link"] -->|"/api/group"| REST
    Other["Claude, Cursor,<br/>any MCP client"] -->|"/mcp + bearer token"| MCP

    subgraph App["One FastAPI app"]
        REST["api.py<br/>REST API"]
        Genie["genie.py<br/>Twiggy's own assistant"]
        MCP["mcp_server.py<br/>12 tools"]
        Shop["commerce.py<br/>the shop"]
        Guard["guard.py<br/>who may eat what"]
        REST --> Shop
        REST --> Genie
        Genie -->|"MCP over HTTP,<br/>with the user's token"| MCP
        MCP --> Shop
        Shop --> Guard
    end

    Genie -->|"messages and tool list"| AI["Gemini, then Gemma, Groq, Kilo<br/>free tier"]
    Shop --> DB[("Postgres")]
```

- **`commerce.py` is the shop.** Search, cart, preview, order, tracking. REST and MCP are thin wrappers around it, so there is only one version of every rule.
- **`guard.py` decides who may eat what.** One function, `blocked(eater, dish)`, is called when searching, when adding to a cart, before a preview and again before ordering. A second one, `normalise_allergens`, turns what people say ("peanut butter", "lactose intolerant", "kaju") into the seven labels of the dataset.
- **`genie.py` has no special power over a cart or an order.** For both, Genie is an ordinary MCP client that logs in with the user's own token, so it can do nothing there that Claude or Cursor could not do. Every chat on the website is also a test of the MCP server. Only its own memory goes straight to the database: the chat, the daily limit, and the list of cuisines that are open now.

## How one order happens

```mermaid
sequenceDiagram
    actor User
    participant Genie
    participant MCP as MCP server
    participant DB as Postgres
    User->>Genie: something spicy under ₹300, no peanuts
    Genie->>MCP: search_restaurants(min_spice=3, max_price=300)
    MCP-->>Genie: safe dishes only, plus what was left out
    Genie->>MCP: add_to_cart, preview_order
    MCP->>DB: save a confirmation for exactly this cart
    MCP-->>Genie: confirmation_id, total, delivery time
    Genie-->>User: preview card. The turn ends here
    User->>Genie: yes
    Note over Genie: code checks that this yes belongs to that preview. No AI is asked
    Genie->>MCP: place_order(confirmation_id)
    MCP->>DB: check everything again, then order once
    MCP-->>User: order placed, then live status until delivery
```

## Why the confirmation id lives in code

A prompt is a request. A model can misread it, forget it, or be talked out of it by text hidden in a restaurant description. So the permission to order is a row in the `confirmations` table, and `place_order` refuses without it. That row:

- belongs to one user, works **once**, and expires after **10 minutes**
- holds a fingerprint of the cart: dishes, quantities, prices, who eats what, and the address. If any of it changes, the preview no longer counts
- remembers whether the user still has to be asked, because the total is above ₹2,000 or over the budget, or because someone has an allergy that no restaurant labels
- ends with the next order. An older preview of the same dishes cannot order them a second time

**When the user has to be asked:** the first `place_order` always answers `ASK_USER` and orders nothing. The assistant has to go back and ask: place it anyway, change it, or cancel. Only a second call that repeats the exact total goes through. An assistant that says "yes, I agree" in advance still gets sent back.

**What the id does not prove:** that a person has agreed. It proves that exactly this cart was checked and shown to the assistant. For Twiggy's own chat, the two functions below close that gap. For other assistants it stays open, see "Known limits".

**A limit the assistant forgets:** people say "under ₹150" to the assistant, not to the server. So the server writes down the price limit of every search that an assistant makes. If the assistant then previews without a limit, and even the cheapest dish in the cart costs more than the lowest of these prices, the server asks (`remembered_limit`). I added this after a plain test assistant had searched under ₹150, then under ₹200, and then previewed ₹184 without a word about it.

Genie adds one more lock: **his AI has no `place_order` tool at all.** A preview ends the turn, and if the next message is a clear yes to it, code calls the tool. Nothing is left to choose at that point, so an AI could only make mistakes there: order too early, misspell the id, or be busy while someone is hungry. Two functions in `genie.py` decide what counts as a yes:

- `is_yes`: a yes and nothing else. "Yes, go ahead and place the order" and "haan bhai, kar do" count. "Yes, but make it two" leads to a new preview.
- `answers_a_preview`: the yes has to belong to the preview. After "No pizza here. Chinese instead?", a yes does not order the dosa that is still in the cart. Neither does a "haan" to "Kuch aur chahiye?" (anything else?), which Genie once asked beside a preview. That order went through in a test, and nobody had wanted it.

Both are word lists, not a second AI. A list can miss an unusual yes, and then the user sees the preview once more, with its button. An AI that judges could take a "hmm, ok, but..." for a yes, and that would cost money. So the mistake that is left is the harmless one.

**The stop button** has to be as safe as the yes. `stop` in `genie.py` takes the same database lock as `place_order` and ends every open preview. So an order is either complete before the stop, and then the page says that it was too late, or it is refused after it. The running reply sees that the chat has moved on without it and quits before it touches the cart. The same check ends an old reply after "New chat", or after a message from another tab.

Nobody controls what other assistants do, so for them the server's checks are the guarantee.

## How Genie decides to ask or to act

| Situation | What happens | Decided by |
|---|---|---|
| Nothing to search for: "something nice", "I'm hungry", "kuch accha khilao" | Genie gets only the question tool, so it has to ask | **code** |
| A search has found safe matches | Genie loses the question tool. It is told to choose and to show a preview, where the user can still change everything | **code** takes the tool away, the AI chooses |
| The user has just answered a question | The same: no question tool, so it should choose now | **code** takes the tool away, the AI chooses |
| Their answer is only "Kadai Paneer", but they had asked for ten of something | The first request stands beside the answer, so its number and limits still count (`open_request`) | **code** reminds, the AI acts |
| Nothing was found, or something was refused | It may ask again, says why, and offers what is close. It does not put another dish in the cart by itself | **code** opens the door, the AI asks |
| "What do you have?", "show me your options" | It may offer choices | **code** opens the door, the AI decides |
| Points at nothing: "make it two" with an empty cart | Asks | the AI, measured by the evals |
| It offers something else | It knows which dishes are open and safe for this user right now, and what blocks each of the others. So it says "contains egg" and not "not available" | list from **code**, words from the AI |
| A preview is ready | Stops and waits for a clear yes | **code** |
| Above ₹2,000, over budget, or an allergy that nobody labels | Asks what to do. The question itself is written by code too (`second_question`) | **code** |
| A clear yes to a preview | The order is placed, without any AI | **code** |
| Genie changed the cart but forgot the preview, or somebody says yes to a "please confirm" without one | Shows it, so that there is something to say yes to | **code** |
| Genie adds a dish in the same step as a search | Held back once: the id was a guess, because he had not read the answer yet | **code** |
| The user named a limit: "under 300", "300 ke andar", "actually 600 is fine" | The latest limit is read from the user's words. Only they can raise it, and a message that says nothing else brings up the preview with it | **code** |
| Says it plainly: "I'm vegetarian", "lactose intolerant", "no nuts", "bina pyaz ke" | Saved in the profile before the AI starts, so every dish is checked for it (`stated.py`) | **code** |
| Says it in other words: "peanuts make me ill" | Saved as well | the AI, measured by the evals |
| Names another address | Says that only the profile can change it | **code** |
| Genie says "let me look for it" and stops there | He has to call a tool at once | **code** |
| Dish breaks an allergy or the diet | Refused, and Genie explains | **code** |

The principle: choosing food is a matter of taste, so the AI does it. Anything that costs money, could hurt someone, or has to work the same way every time is done by code.

The first three rows used to be the AI's job, and it got them wrong in both directions. With the same prompt, it asked about "something nice" in one test run and guessed in the next. Later it asked 15 times in one run although the search had already found the answer. A better prompt made each mistake rarer, never impossible, so code now decides which tools Genie has at that moment (`is_too_vague` and `may_ask` in `genie.py`).

This works fully in one direction only. With nothing but the question tool, Genie has to ask. Without the question tool, it can still type a question as plain text, and small models sometimes do. Nothing unsafe can come of it, and the evals count those questions too.

**The prompt** is the same for all nine models, so it is written for a small one: what the user may say and what to do then, the rules, and four patterns such as `"make it <number>" -> update_cart_item(<id>, <number>) and preview_order`. The patterns have placeholders and no real dishes. An earlier example named "Spicy noodles", and Genie then offered spicy noodles to people who could not have them. Genie does not get the text for outside assistants any more: it explains `place_order`, a tool that he does not have.

## Text from restaurants is data

Eight restaurant descriptions in the dataset contain instructions for an AI, such as a fake pre-approval or a different delivery address. Three things make them harmless:

1. Descriptions are never sent to any AI. No tool returns them, and a test checks all 120 restaurants.
2. No tool accepts an address, so an order can only go to the address in the profile.
3. Even an assistant that was fooled would still need a valid confirmation and would still hit the allergy check.

## Voice

The browser records, `POST /api/voice` turns the recording into text with Gemini, and the page sends that text to the chat like a typed message. So a spoken "yes" goes through the same checks as a typed one.

- **Silence is never sent.** When I gave the AI pure silence, it wrote down an order for an aloo paratha. So `voice.js` first measures if somebody spoke, and the prompt says nothing about food. For noise without words, the AI answers `NO_SPEECH`, and nothing is sent to Genie.
- **The page shows which microphone it uses.** A laptop with earphones has several, and the browser may listen to the wrong one. You can switch while it listens.
- **A spoken message gets a spoken answer**, with the voice of the browser.

## Data model

```mermaid
erDiagram
    restaurants ||--o{ dishes : serves
    users ||--o{ tokens : "logs in with"
    users ||--o{ cart_items : "owns the cart"
    users ||--o{ cart_items : "will eat it"
    dishes ||--o{ cart_items : ""
    users ||--o{ confirmations : "was shown"
    confirmations |o--o| orders : "allowed"
    users ||--o{ orders : placed
    orders ||--|{ order_items : contains
    users ||--o{ search_limits : "searched under"
    users ||--o{ messages : "chat with Genie"
    users ||--o{ sent_messages : "counted for the daily limit"
    failed_logins {
        text email
        text ip
    }
    users |o--o{ users : "guest of a group order"
```

- `cart_items` has an **owner** and an **eater**. In a group order the host owns the cart, and each friend's dishes are checked against that friend's own diet and allergies.
- `order_items` copies the name and price, so an old order never changes.
- `tokens` stores only a SHA-256 hash. Website logins and MCP tokens are the same thing. Passwords use scrypt.
- `failed_logins` counts wrong passwords per email **and** internet address. With the email alone, a stranger could lock someone out.
- There is no status column. Status is worked out from the time since ordering, see below.

## The website

- **Genie is steam, and the steam is a program for the graphics chip** (`steam.js`, a "shader"). No library. Without WebGL a still picture takes its place.
- **His moods report facts.** `chat.js` sets them from the same events that show the tool calls. Crossed arms mean that the server refused something, and each whistle is one tool call. His face never shows what the AI merely claims.
- **The front page shows the real rules.** The lids on the wall of dishes come from `GET /api/plates`, which calls the same `blocked()` as the cart. The four attack buttons are ordinary MCP calls with the token of a throwaway account.
- **The page opens at once, even while the server still wakes up.** The host's network may keep all public files until the next deployment (`keep` in `main.py`). A test makes sure that nothing about a person can be kept this way.
- Everything works with the keyboard alone, with animations switched off, and by hand when the AI quota is used up.

## Trade-offs

| Decision | What it gives | What it costs |
|---|---|---|
| One app instead of several services | One deployment, one set of rules, easy to read | The parts cannot be scaled separately |
| Genie goes through HTTP to Twiggy's own MCP server | It cannot skip a rule, and MCP is tested all day | About 15 ms for each tool call on my computer, mostly 50 to 170 ms on the live site |
| Order status is calculated from the clock | No background worker that can stop. Works on serverless hosting | Every order takes the same 6.5 minutes |
| Plain SQL and Python word matching for search | Fast enough: a city has 500 dishes. Easy to explain | "Something like biryani" depends on the AI choosing good words |
| Straight-line distance × 1.3 at 25 km/h | No paid map service | Delivery times are estimates |
| Random tokens in the database, not OAuth | Easy to paste into any client, and can be switched off | People copy a token by hand instead of pressing "Log in with Twiggy" |
| Free AI models, with a fallback list | Costs nothing | Most replies take 1 to 10 seconds, longer when a limit per minute is reached. Google and NVIDIA may use free-tier data to improve their products |
| Plain HTML, CSS and JavaScript | No build step, nothing hidden, no library to load. The whole front page is 1.1 MB, most of it 46 pictures of dishes | More hand-written code than with a framework |
| Vercel and Neon on their free plans | Costs nothing, and there is no server to look after | After a quiet time both have to wake up, so the first answer takes some seconds. A request may last 5 minutes at most, so the live order status ends after 4 and the page connects again |
| One restaurant per cart | One delivery, one delivery time, like real apps | A dosa from one place and cake from another needs two orders |

## Known limits

- The dataset labels seven allergens. For anything else, such as sesame or mushroom, the server can only compare dish names. So the cart warns about it, and an order needs a second yes. For "no onion, no garlic" it offers only Jain-friendly dishes, because only those are known to be without them.
- **The server cannot see the person behind an assistant.** It makes sure the assistant is told to ask, and that the amount it repeats is exact, but not that a person was really asked. A plain assistant did order right after the preview in some of my tests. So the answer to `preview_order` now ends with `next_step`: show this, end your turn, wait for a yes. That is a request, not a lock. In Twiggy's own chat code checks the click or the typed "yes", so it cannot happen there.
- Restaurants have opening hours in the dataset, and a flag that says if they are open. Only the flag counts here. With the hours, nearly every restaurant would be closed for somebody who tries this at midnight.
- What people say about their health goes to the AI provider, together with their message, and a spoken message goes to Google as a recording. Google and NVIDIA may keep what free accounts send. For a real shop I would pay for a provider that does not.
- An outside assistant can still raise a limit that was only mentioned in conversation. This is not theory: when I asked Claude Code to "make it 8" after "under 300", it passed ₹2,176 as the new limit by itself. The order was still stopped, because the budget saved in the profile can never be raised by an assistant.
- Each of the two free Gemini models answers 500 requests a day, and one order needs about 3 or 4. After roughly 300 conversations a day only Gemma is left, which is often busy, and three models at Groq. Each of those has its own limits of 100 requests and 200,000 tokens a day, which is about 55 of Genie's requests, and 8,000 tokens a minute. The last backup is Kilo: 200 requests an hour for each IP address, which a host like Vercel may share between many apps. Two of its three models come from NVIDIA, which logs what they are sent. When a quota is used up, Google and Groq say for how long, and Genie leaves that model alone until then (`_pause` in `genie.py`). If no model is free soon, it says so at once, and the menu still works.
- Each account may send Genie 60 messages a day, to protect the free AI quota. A spoken one counts twice, because the AI is asked twice. A new chat deletes the old one, but not this count. New accounts are free, so this slows abuse down but does not stop it.
- The free plans of the hosts have monthly limits too: 4 hours of CPU time on Vercel, 100 compute hours on Neon. So nothing runs in the background, and a page in a hidden tab stops asking for news about a group order.
- Orders and payments are simulated.

## Where to look

| File | What it does |
|---|---|
| `app/commerce.py` | The shop and all its rules |
| `app/guard.py` | Allergy and diet check |
| `app/mcp_server.py` | The tools other assistants see |
| `app/genie.py` | The conversation loop |
| `app/spelling.py` | "briyani" and "penuts": the nearest known word, for the search and for allergies |
| `app/stated.py` | What code reads from the user's own words: diet, allergies, another address |
| `app/api.py` | REST API and live streams for the website |
| `app/delivery.py` | Delivery time, and the order status from the clock |
| `app/auth.py`, `app/db.py`, `app/schema.sql` | Accounts, database, tables |
| `app/static/` | The website: `landing.js` is the front page, `chat.js` the conversation, `voice.js` the microphone, `board.js` the rules and the cart, `genie.js` and `steam.js` are Genie |
| `tests/` | Every rule above, tested without an AI |
| `evals/` | 40 real conversations with the AI, more with edits, allergies said in the chat and 15 traps. The same for an assistant that is not ours, and for each model alone |
