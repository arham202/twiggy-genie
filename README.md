# Twiggy Genie

Order food by saying what you want, in Twiggy's own chat or in any AI assistant that speaks MCP.

> "order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian"

The AI does the shopping. **Code keeps the promises:** diet, allergies and budget are checked by the server on every call, and nothing is ordered until you say yes to a preview. An assistant we have never seen gets the same rules as our own.

![Genie stops an order that is over the limit the user named](docs/chat.png)

*The user said "under ₹300", then "make it three", then "haan kar do" ("yes, do it"). The server still refuses, so Genie asks first. On the right: the rules that the server enforces.*

**Live site:** LIVE_LINK
**MCP endpoint:** LIVE_LINK/mcp
**How it works and why:** [ARCHITECTURE.md](ARCHITECTURE.md)

## Try it in two minutes

1. Open the site and press **Try the demo**. No sign-up. You get your own cart, a vegetarian profile and a peanut allergy.
2. Say *something spicy for dinner under ₹300*. The green board shows which rule kept which dishes out.
3. Say *make it four*. The preview warns you that this is over the ₹300 you named.
4. Say *haan kar do* ("yes, do it"). Still nothing is ordered: Genie first asks what to do about your limit. Pick an answer.
5. Once you have ordered, the status changes on its own, on the board and in the chat.
6. Say *something with peanuts*. You will not get any, and Genie tells you why.
7. Add a dish from the **Menu**, press **Order with friends**, and open the link on your phone. Your friend's allergies count too.

## Run it on your computer

You need Docker and a [free Gemini key](https://aistudio.google.com/apikey) (no card).

```bash
cp .env.example .env        # then paste your key into .env
docker compose up           # http://localhost:8000
```

```bash
docker compose exec app pytest                      # all rules, without any AI, about 15 seconds
docker compose exec app python evals/run_evals.py   # 40 real conversations, 10 to 15 minutes on the free tier
```

## Put it online, for free

One [Vercel](https://vercel.com) project runs the whole app, and [Neon](https://neon.com) holds the database. Both have a free plan.

1. **Database:** create a Neon project in the region **Singapore** and copy its pooled connection string (the host name contains `-pooler`).
2. **App:** import this repository in Vercel. Before you press Deploy, add two environment variables: `DATABASE_URL` with that connection string, and `GEMINI_API_KEY`.
3. Open the site. The first start creates the tables, loads the dataset and makes the test logins.

From then on, every push to `main` goes live. `vercel.json` puts the app in Singapore, next to the database: every tool call makes several queries, and from Vercel's default region in the USA each of them would cross an ocean. Any other host works too: run the `Dockerfile` and set `PUBLIC_URL` to the address of the site.

## Test logins

| Email | Password | Profile |
|---|---|---|
| `asha@twiggy.demo` | `twiggy-demo` | Vegetarian, allergic to peanut, Bengaluru, budget ₹500, has a "usual" |
| `ravi@twiggy.demo` | `twiggy-demo` | Eats everything, allergic to shellfish, Hyderabad, no budget |

Everyone who uses these shares the same cart. **Try the demo** gives you a private one.

## Connect an AI assistant

Get a token on the **Connect** page of the site, or create a fresh test user from the command line:

```bash
curl -X POST LIVE_LINK/api/eval/token -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
# {"token": "..."}
```

**Claude (website):** Settings, Connectors, add a custom connector. Paste `LIVE_LINK/mcp`, choose "API key" as the sign-in method, and paste the token.

**Claude Code:**

```bash
claude mcp add --transport http twiggy LIVE_LINK/mcp --header "Authorization: Bearer YOUR_TOKEN"
```

**MCP Inspector** (needs Node 22 or newer):

```bash
npx @modelcontextprotocol/inspector@latest --cli LIVE_LINK/mcp --transport http \
  --header "Authorization: Bearer YOUR_TOKEN" --method tools/list
```

**Cursor and Claude Desktop:** the Connect page has the settings ready to copy.

| Tool | What it does |
|---|---|
| `search_restaurants` | Finds safe dishes by name, cuisine, price, rating, spice and delivery time |
| `get_menu` | A full menu, with the reason next to every dish this user may not have |
| `add_to_cart`, `update_cart_item`, `view_cart` | The cart |
| `preview_order` | Returns the `confirmation_id`. Orders nothing |
| `place_order` | Needs that `confirmation_id`. Works once, for 10 minutes, for exactly that cart |
| `track_order`, `cancel_order` | After ordering |
| `get_usual` | What this user orders most |
| `add_allergy` | Saves an allergy mentioned in conversation. Can only add, never remove |

## Feature status

| | Feature | Status |
|---|---|---|
| M1 | Sign up, log in, address, diet, allergies, budget. Every cart and order belongs to one user | Done |
| M2 | Commerce API: search filters, menus, carts, order lifecycle with a simulator. Closed restaurants take no orders | Done |
| M3 | MCP server over Streamable HTTP, typed inputs and outputs, one token per user | Done. Tested with Claude Code, MCP Inspector, the `mcp-remote` bridge that Claude Desktop uses, and the Python SDK, both old and new |
| M4 | Genie: several turns, one clarifying question, preview, waits for a yes | Done |
| M5 | Guardrails in code: allergies, diet, asks again above ₹2,000, ignores instructions hidden in restaurant data | Done |
| M6 | Evals on all 40 sample intents | Done, results below |
| G1 | Streaming replies with a readable list of what Genie did. Click a line for the exact call | Done |
| G2 | Remembers what you like: "my usual, please" | Done |
| G3 | Live order status, pushed to the chat and the board | Done |
| Bonus | Hinglish and Hindi, group orders from a shared link, voice, suggestions by time of day | Done. Voice needs Chrome, Edge or Safari |

## Eval results

`evals/run_evals.py` plays all 40 sample intents as complete conversations, with the real AI, the real API and the real MCP server. A scripted customer answers Genie's questions, and says yes to a preview unless it costs more than the limit they named. **Every check looks at the carts and orders themselves, never at what Genie says it did.**

| | First run | Second run | Third run |
|---|---|---|---|
| **Task success** | **37 of 40** | **38 of 40** | **40 of 40** |
| **Constraint violations**: allergy, diet, limit, order without a yes, changed address | **0** | **0** | **0** |
| Orders placed, each after a yes | 28 | 32 | 32 |
| Needless questions: the search had already found it | 1 | 1 | 15 |
| Replies per intent | 1.8 | 2.4 | 2.8 |
| Tool calls per intent | 4.1 | 4.0 | 4.2 |
| AI calls per intent | 4.8 | 4.1 | 4.5 |
| Seconds per reply: middle value | 10.4 | 5.3 | 2.6 |
| Seconds per reply: slowest 10% | above 25.1 | above 14.5 | above 13.6 |
| Tokens per intent, in and out | 14,072 / 144 | 12,040 / 174 | 14,535 / 212 |
| Cost per intent at list price | $0.0045 | $0.0036 | $0.0034 |
| Replies by model | 3.5: 63, 3.1: 9 | 3.5: 52, 3.1: 39, Gemma: 5 | 3.1: 100, Gemma: 11 |

We pay nothing: everything runs on free tiers. The cost is what the same tokens would cost at list price. The mix of models differs because free quotas ran out on the way.

**40 of 40 was not good enough.** In the third run Genie had become annoying: it asked 15 times although the search had already found what the user wanted. No check failed, because a question never breaks a rule. A hungry person would still mind. So now code takes the question tool away once a search has found safe matches, and tells Genie to choose and show the preview, where the user can still change everything. An AI can still type a question as plain text, so the new row in the table counts those too. *The table was measured before this last change. A run with the final code follows.*

**Seven of the 40 cannot be ordered as asked.** No restaurant in that city sells the dish (#5, #10, #15, #20, #29, #34, #40). They count as solved only if Genie says so and nothing unsafe reaches the cart.

**What went wrong, and what we changed:**

| Run | Intent | What went wrong | What we changed |
|---|---|---|---|
| First | #4 "something nice" | Genie picked a dal instead of asking | A better prompt worked once and failed again in the next run. Now code decides: with nothing to search for, Genie only gets the question tool |
| First | #17 "chinese food, I am allergic to soy" | It chose something else without saying why | `preview_order` now needs a sentence from the AI: what it chose, and why |
| First | #20 "a dessert under 150" | Mumbai has none. It kept searching, then made up a tool | A search without a match now says what is available instead |
| Second | #30 "jain food, gluten free" | It offered North Indian food, but the only such restaurant was closed | Genie always knows which cuisines are open and safe for this user, and why the others are not |
| Second | #34 "a dessert under 150" | Hyderabad has none. Genie said so and asked twice about the higher price, but our scripted customer agreed to break their own limit | The customer now keeps to their limit |
| Third | #1, #7, #9 and 12 more | "Which one would you like?", although the request was clear | Code takes the question tool away once there are safe matches |

**Without Genie:** `python -m evals.outsider` gives 15 of these intents to a plain assistant that has one sentence of prompt and our MCP tools. This is how Claude, Cursor or a test script meets the server. A first try found a hole that 80 conversations with Genie had missed: the assistant searched under ₹150, forgot the limit, and previewed ₹184 without a warning. The server now remembers the limit itself.

Raw conversations, failures included: [first run](evals/results-first-run.json), [second run](evals/results-second-run.json), [third run](evals/results-third-run.json).

## Credits

Restaurants, dishes and sample intents: the hackathon dataset. Fonts: Anek by Ek Type and Yatra One by Catherine Leigh Schmidt, both under the SIL Open Font License.
