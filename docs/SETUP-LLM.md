# Connecting an LLM

Daily Recall needs an LLM (a language model) to make cards from your notes and to grade what you type. There are three
kinds to choose from:

1. **Ollama** (recommended): free, and your notes stay at home. It can run on the computer that runs Daily Recall, or on
   another one in your home network.
2. **The Claude API**: nothing to install, but it needs an API key and sends your notes to Anthropic.
3. **The OpenAI API**: the same as Claude, with OpenAI. It has not been tried with the real OpenAI yet, see
   [part 3](#3-the-openai-api).

One model can do both jobs. You can also let one make the cards and another check your answers, see
[part 4](#4-one-model-or-two).

You choose in the file `.env` in the project folder. If you don't have that file yet, copy `.env.example` and name the
copy `.env`. After every change in `.env`, stop the app and start it again.

When a model does not work, for example because the computer with Ollama is asleep, you can still take quizzes. For
typed questions you then see the answer and rate yourself. Only making new cards has to wait.

## The settings

A model has two jobs:

- the **card maker** makes the cards from your notes,
- the **answer checker** judges what you type in a quiz. While cards are made it also grades a possible other answer to
  some new cards, to check that the question is fair.

For each job, `.env` says which kind of model does it, called the provider, and which model. The providers are `ollama`,
`anthropic` (that is Claude), `openai` and `mock` (no model at all, see
[Just trying out the app](#just-trying-out-the-app)).

| Setting | What to fill in | Needed |
|---|---|---|
| `CARD_LLM_PROVIDER` | `ollama`, `anthropic`, `openai` or `mock` | always |
| `CARD_LLM_MODEL` | the name of the model that makes the cards | unless its provider is `mock` |
| `ANSWER_LLM_PROVIDER` | `ollama`, `anthropic`, `openai` or `mock` | always |
| `ANSWER_LLM_MODEL` | the name of the model that checks your answers | unless its provider is `mock` |
| `OLLAMA_URL` | the address of Ollama | when a job uses `ollama` |
| `ANTHROPIC_API_KEY` | your key for Claude | when a job uses `anthropic` |
| `OPENAI_API_KEY` | your key for OpenAI | when a job uses `openai` |

Nothing is filled in by itself, and neither job takes a setting from the other. When something is missing, the app does
not start, and it says which settings to fill in.

One model for both jobs, with Ollama on the same computer (this is what `.env.example` has):

```
CARD_LLM_PROVIDER=ollama
CARD_LLM_MODEL=gemma4:12b
ANSWER_LLM_PROVIDER=ollama
ANSWER_LLM_MODEL=gemma4:12b
OLLAMA_URL=http://localhost:11434
```

Claude makes the cards, and Ollama on another computer checks your answers:

```
CARD_LLM_PROVIDER=anthropic
CARD_LLM_MODEL=claude-haiku-5-5
ANSWER_LLM_PROVIDER=ollama
ANSWER_LLM_MODEL=gemma4:12b
OLLAMA_URL=http://192.168.1.20:11434
ANTHROPIC_API_KEY=your-key
```

## 1. Ollama

Menu names in this part may be different in your version of Ollama or of your system.

### Install Ollama and the model

On the computer that will run Ollama:

1. Install Ollama from [ollama.com](https://ollama.com/download) and open it. On a Mac it needs macOS 14 or newer. If you
   already have Ollama, update it first: old versions can't run this model, or ignore the fixed form in which the app
   asks for answers. It was tested with version 0.40.26. This says which version is running:

   ```
   curl http://localhost:11434/api/version
   ```

2. Open a terminal and download the model. This is a download of about 8 gigabytes:

   ```
   ollama pull gemma4:12b
   ```

### Let other computers use Ollama

By default only the computer with Ollama can use it. Skip this part when Daily Recall runs on that same computer, except
with Docker on Linux. Afterwards, find the address of the computer with Ollama in your home network, such as
`192.168.1.20`. Your router can tell you the address, and can keep it the same.

> **Who can use it?** Ollama has no password. After this, everyone on your home network can use your Ollama. That is
> usually fine at home, but never open it to the internet: don't forward port 11434 in your router.

#### On macOS

1. Open the settings of the Ollama app and turn on the option to expose Ollama to the network. If you can't find that
   option, run this in Terminal, then quit Ollama and open it again. The Mac forgets this when it restarts, so then you
   have to do it again:

   ```
   launchctl setenv OLLAMA_HOST "0.0.0.0:11434"
   ```

   If macOS asks whether Ollama may accept incoming connections, allow it.
2. Instead of the address you can use the name of the Mac in the network. Run `scutil --get LocalHostName` in Terminal and
   put `.local` behind the result, such as `my-mac.local`.
3. Keep the Mac awake. In System Settings, under Energy, turn on the option that prevents automatic sleeping when the
   display is off.

#### On Linux and Windows

Set the environment variable `OLLAMA_HOST` to `0.0.0.0:11434` and restart Ollama.
[Ollama's FAQ](https://docs.ollama.com/faq) says how to do that on your system. If a firewall is on, let your home network
reach port 11434. Don't let the computer go to sleep while you need it.

### Tell Daily Recall where Ollama is

1. Put this in `.env`:

   ```
   CARD_LLM_PROVIDER=ollama
   CARD_LLM_MODEL=gemma4:12b
   ANSWER_LLM_PROVIDER=ollama
   ANSWER_LLM_MODEL=gemma4:12b
   OLLAMA_URL=http://localhost:11434
   ```

   When Ollama runs on another computer, put its address instead of `localhost`, such as `http://192.168.1.20:11434`. With
   Docker, see [Running in Docker](#running-in-docker).

2. Check that it works. Run this in the project folder:

   ```
   uv run python scripts/check_llm.py
   ```

   It says what is wrong if something does not work yet.

### If it can't reach Ollama

- Open the address from `OLLAMA_URL` in a browser on the computer that runs Daily Recall. It should say that Ollama is
  running.
- If it does not: is the computer with Ollama awake, is Ollama open, and are both computers on the same network? Guest
  Wi-Fi is often a separate network. Then look at [Let other computers use Ollama](#let-other-computers-use-ollama) again.
- On macOS, when the browser works but the check script does not, macOS may be blocking Terminal. In System Settings, under
  Privacy & Security, look for Local Network and allow the program you start Daily Recall from.

### If Ollama on macOS still has the old version after an update

A running Ollama stays the old version until it is restarted. When you installed it with Homebrew and start it with a file
of your own in `~/Library/LaunchAgents`, macOS can also refuse the new version, because it remembers the old one. Then
register the file again, with its own name instead of `com.ollama.server`:

```
launchctl bootout gui/$(id -u)/com.ollama.server; sleep 3; launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.ollama.server.plist
```

### If other programs use the same Ollama

A computer with 16 GB of memory can hold only one model of this size. If another program, such as Home Assistant, asks for
a different model, Ollama has to load the other one each time. Using the same model for both avoids that. While cards are
being made, requests of other programs have to wait.

### Or run the whole app on the computer with Ollama

This helps when that computer is always on: your phone can then use Daily Recall while your other computers are off, and
Ollama does not have to accept connections from the network.

1. Install [uv](https://docs.astral.sh/uv/) on that computer, copy the project folder to it, and run `uv sync` in that
   folder.
2. In `.env`, set `OLLAMA_URL=http://localhost:11434`.
3. Run `uv run python scripts/check_llm.py`, and then start the app:

   ```
   uv run uvicorn quiz.web.app:app --host 0.0.0.0 --port 8000
   ```

4. On your phone, open `http://192.168.1.20:8000`, with the address of that computer.

> **Who can use it?** Daily Recall has no password, so everyone who can reach it can read and delete your topics and notes,
> and spend your credit if you use Claude or OpenAI. Use it only on your home network, or through a private network you
> trust, such as a VPN, and never forward port 8000 in your router.

Your topics, cards and streak are in the folder `data`. To take them along, stop the app before you copy that folder, and
from then on use the app only on that computer. Two copies don't stay in sync.

If your file is called `data/book_recall.db`, from when the app was called Book Recall, and the app was already started on
the new computer, first move the new, empty `data/daily_recall.db` there away. When both are there, the app uses
`daily_recall.db`.

## 2. The Claude API

With Claude, your notes, the cards made from them and the answers you type are sent to Anthropic. Using the API costs money;
see Anthropic's website for the prices.

1. Create an API key on the [API keys page](https://platform.claude.com/keys/api-keys) of the Claude Console. You pay for
   the API separately from a Claude subscription.
   - When it asks where your code runs, choose "Somewhere else". The other choices work without a key, but this app needs
     one.
   - Linked account: yourself. Scope: one workspace, not the whole organization, because the app does not say which
     workspace it is for.
   - A key can expire. Then making cards or checking answers stops until you make a new one.
2. Put this in `.env`, with your own key:

   ```
   CARD_LLM_PROVIDER=anthropic
   CARD_LLM_MODEL=claude-haiku-5-5
   ANSWER_LLM_PROVIDER=anthropic
   ANSWER_LLM_MODEL=claude-haiku-5-5
   ANTHROPIC_API_KEY=your-key
   ```

   Keep the key only in `.env`. Git ignores that file. Never put the key in `.env.example`.
3. Check that it works: `uv run python scripts/check_llm.py`. This sends one small built-in example to Claude and never
   shows your key.

`claude-haiku-5-5` is the cheap choice. For cards from a stronger Claude model, put its name in `CARD_LLM_MODEL`. Your
answers are then still checked by the model in `ANSWER_LLM_MODEL`.

### Questions from the internet

With Claude as card maker, the page of a topic has a button, **Generate 5 questions**. Claude searches the internet and
adds up to 5 questions with facts that your questions don't cover yet: basics that they miss, and facts that show
something bigger. Each is marked "AI-chosen" and has a link to its source. They can be wrong.

- **Each tap costs extra.** Claude charges for searching the internet, on top of its usual price. In one trial with Sonnet
  5.6, in December 2026, a tap on a topic with 196 questions cost about 14 cents. The price
  depends on how much Claude has to read, so it can differ from tap to tap.
- Nothing is searched by itself, and a search that failed is not repeated.
- Web search can be switched off for your account in the Claude Console, under Capabilities. The button then says so
  after a tap.

**Missing years of a timeline** are looked up the same way. A topic marked as History or Philosophy has the button **Make
timeline questions**. When your notes name a person or an empire and never say when, Claude searches for the years after
reading the notes. They are marked "AI-chosen", with a link to their source. A tap makes at most one such search request,
with at most 3 searches, for at most 12 names. It only costs extra when years are missing. Turning off **AI-chosen
questions** in Settings turns this off too, and the timeline questions with such years are then not asked.

## 3. The OpenAI API

> **This has only been tested with made-up answers, not with the real OpenAI.** Run `scripts/check_llm.py` first, as in
> step 3, before you add your notes.

With OpenAI, your notes, the cards made from them and the answers you type are sent to OpenAI. Using the API costs
money, separately from a ChatGPT subscription; see [OpenAI's prices](https://developers.openai.com/api/docs/pricing). By
default OpenAI does not train on what is sent to its API, and may keep it for up to 30 days to look for abuse. The app
also asks OpenAI not to save what the model writes. The details are on
[OpenAI's page about your data](https://developers.openai.com/api/docs/guides/your-data).

1. Create an API key on the [API keys page](https://platform.openai.com/api-keys) of the OpenAI platform.
2. Put this in `.env`, with your own key:

   ```
   CARD_LLM_PROVIDER=openai
   CARD_LLM_MODEL=gpt-6-luna
   ANSWER_LLM_PROVIDER=openai
   ANSWER_LLM_MODEL=gpt-6-luna
   OPENAI_API_KEY=your-key
   ```

   Keep the key only in `.env`. Git ignores that file. Never put the key in `.env.example`.
3. Check that it works: `uv run python scripts/check_llm.py`. This sends one small built-in example to OpenAI and never
   shows your key.

`gpt-6-luna` is the cheap choice. `gpt-6.2-sol` is stronger, for example to make the cards: put its name in
`CARD_LLM_MODEL`.

## 4. One model or two

The app asks a model for two jobs:

- The **card maker** makes the cards from your notes. It works once for every piece of notes you add, and reads them
  once more when you tap **Make timeline questions**.
- The **answer checker** judges what you type in a quiz. It works every day. While cards are made it also grades a
  possible other answer to some new cards: the card maker suspects that it is right too, and the answer checker says
  whether you would be marked right for typing it.

So you can let a strong model make your cards, and a free one at home check your answers. With the same provider and
model for both, that is one model. Both jobs use the same Ollama, and the same key for Claude or for OpenAI.

What leaves your home, where "a company" is Anthropic (Claude) or OpenAI:

- With Ollama for both jobs, nothing.
- With a company's model as card maker, your notes are sent to that company. The app also makes questions that compare
  two topics. So new notes on one topic can send pieces of your other topics too, also of topics you added when
  everything stayed at home. When Ollama checks your answers, what you type stays at home.
- With a company's model as answer checker, the answers you type are sent to that company, each with its card and the
  piece of your notes it was made from. So are some new cards, each with its quote, while cards are made: those to which
  another answer may be right too.
- With Claude as card maker, a tap on **Generate 5 questions** sends the title and the questions of that topic to
  Anthropic, which searches the internet with them. Nothing of this is sent without a tap, and your notes are not part
  of it.
- A tap on **Make timeline questions** sends the notes that were not read for the timeline yet to the card maker. With
  a company's model, that is the second time that they are sent. With Claude, it can then search the internet for years
  that your notes don't have. That search gets the title of the topic and the names, with their kind
  and group, and not the notes.

Good to know:

- An API key alone sends nothing. Only a provider that is `anthropic` or `openai` does.
- **Generate 5 questions** works only with `anthropic` as card maker, not with Ollama or OpenAI. With one of those the
  button is grey and says why. **Make timeline questions** works with all of them, but only with `anthropic` does it look
  up missing years.
- When you change a provider, change its model too. The app does not check at the start that they fit. With `anthropic`
  or `openai` and a model of Ollama it starts, and your notes or answers are sent to the company before it says that it
  does not know the model.
- A wrong key, a wrong model name or an Ollama that is off does not stop the app from starting. It shows when the model
  is used.
- When one model does not work, the app does not use the other one instead. It shows what is wrong.
- Cards you already have stay as they are. "Regenerate cards" makes new ones with the card maker of now. It first
  deletes the cards of those notes, with their answers in the history. So run `scripts/check_llm.py` before you press
  it, to know that the new model works.

Check that both work: `uv run python scripts/check_llm.py`. The Settings page of the app also says which model does
what. It also shows how many tokens each job has used.

## Running in Docker

How to start the app with Docker is in the [README](../README.md#run-it-with-docker). `.env` and the models are the same
as above, with these differences.

After a change in `.env`, run `docker compose up -d`. A restart of the container does not read the file again.

When the page does not open, run `docker compose logs app`. When settings are missing, it says which ones.

`DATABASE_URL` in `.env` is not used: in Docker the database is always `/data/daily_recall.db`.

In a container, `localhost` is the container itself. For Ollama on the same computer as Docker, use:

```
OLLAMA_URL=http://host.docker.internal:11434
```

On Linux, Ollama then has to accept connections from outside this computer (`OLLAMA_HOST=0.0.0.0:11434`), because the
container counts as another computer. If this computer has a firewall, it must also let Docker's own network reach port
11434.

For Ollama on another computer, use its address, such as `http://192.168.1.20:11434`. A name that ends in `.local` may not
be found from a container.

To check that the model works, with the app running:

```
docker compose exec app python scripts/check_llm.py
```

### Take your notes along

To move the topics, cards and streak you already have from the app without Docker into Docker:

1. In the app you use now, open **Settings** and tap **Download backup**.
2. Stop that app, and start the one in Docker as in the [README](../README.md#run-it-with-docker).
3. In the Docker version, open **Settings**, choose the file under **Restore a backup** and tap **Check this backup**.
4. The next page shows what is in the app and what is in the file. **Replace everything** replaces what is in the Docker
   version.

From then on use only the Docker version, because the two copies don't stay in sync.

## Going back to an older version

An update that changes the database first saves a copy next to it, such as
`daily_recall.before-update-2026-12-30-141205.db`, and the last three of these stay. To go back to the version from
before an update:

1. Stop the app.
2. Get the older version, and with Docker build it: `docker compose build`.
3. Look at the date in the name of the copy. Is there none from the time of that update? Then the update did not change the
   database, and you skip this step. Otherwise put the copy in place. With Docker, use the commands under **Your data** in
   the [README](../README.md#run-it-with-docker). Without Docker, move `daily_recall.db` away, with
   `daily_recall.db-journal` if there is one, and give the copy the name `daily_recall.db`.
4. Start the older version. With Docker that is `docker compose up -d`, because `docker compose start` would start the newer
   one again.

What you did after the update is not in the copy.

### From before topics

Topics were called books at first. A newer version converts such a database at its first start, after making a copy next
to it: `book_recall.before-topics.db` for `book_recall.db`.

- An older version does not start on a converted database: it stops with `no such column: note_sources.book_id`.
- To go back: stop the app, move the converted file away, give the copy (`book_recall.before-topics.db`) the original
  name, and start the older version. What you did after the conversion is not in the copy.

## Just trying out the app

With `CARD_LLM_PROVIDER=mock` and `ANSWER_LLM_PROVIDER=mock` the app uses no LLM at all, and needs no model, address or
key. It makes simple cards with fixed rules and grades by counting words, so you can see how everything works.
