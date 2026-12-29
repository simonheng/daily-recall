# Connecting an LLM

Daily Recall needs an LLM (a language model) to make cards from your notes and to grade what you type. There are two
kinds to choose from:

1. **Ollama** (recommended): free, and your notes stay at home. It can run on the computer that runs Daily Recall, or on
   another one in your home network.
2. **The Claude API**: nothing to install, but it needs an API key and sends your notes to Anthropic.

One model can do both jobs. You can also let one make the cards and another check your answers, see
[part 3](#3-one-model-for-the-cards-another-for-the-answers).

You choose in the file `.env` in the project folder. If you don't have that file yet, copy `.env.example` and name the
copy `.env`. After every change in `.env`, stop the app and start it again.

Without a working LLM you can still take quizzes. For typed questions you then see the answer and rate yourself. Only
making new cards has to wait.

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
   LLM_PROVIDER=ollama
   OLLAMA_URL=http://localhost:11434
   OLLAMA_MODEL=gemma4:12b
   ```

   When Ollama runs on another computer, put its address instead of `localhost`, such as `http://192.168.1.20:11434`. With
   Docker, see [Running in Docker](#running-in-docker).

2. Check that it works. Run this in the project folder:

   ```
   uv run python scripts/check_llm.py
   ```

   It says what is wrong if something does not work yet.

### If it can't reach Ollama

- Open the address from `OLLAMA_URL` (or `CARDS_OLLAMA_URL`) in a browser on the computer that runs Daily Recall. It
  should say that Ollama is running.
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
> and spend your credit if you use the Claude API. Use it only on your home network, or through a private network you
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
   LLM_PROVIDER=anthropic
   ANTHROPIC_API_KEY=your-key
   ANTHROPIC_MODEL=claude-haiku-5-5
   ```

   Keep the key only in `.env`. Git ignores that file. Never put the key in `.env.example`.
3. Check that it works: `uv run python scripts/check_llm.py`. This sends one small built-in example to Claude and never
   shows your key.

`claude-haiku-5-5` is the cheap choice. For cards from a stronger Claude model, set `CARDS_MODEL` to its name, as in
[part 3](#3-one-model-for-the-cards-another-for-the-answers). Your answers are then still checked by `ANTHROPIC_MODEL`.

## 3. One model for the cards, another for the answers

The app asks a model for two jobs:

- The **card maker** makes the cards from your notes. It works once for every piece of notes you add.
- The **answer checker** judges what you type in a quiz. It works every day.

So you can let a strong model make your cards, and a free one at home check your answers.

The settings from part 1 or 2 are for both jobs. Three more settings are only for the card maker. Leave them out, or
leave them empty, and one model does both.

| | Checks your answers, and makes the cards | Only if another model makes the cards |
|---|---|---|
| Which kind | `LLM_PROVIDER` | `CARDS_PROVIDER`: `ollama`, `anthropic` or `mock` |
| Which model | `OLLAMA_MODEL` or `ANTHROPIC_MODEL` | `CARDS_MODEL`, of the kind that makes the cards |
| Where Ollama runs | `OLLAMA_URL` | `CARDS_OLLAMA_URL` |
| The Claude key | `ANTHROPIC_API_KEY` | the same one |

What you leave out on the right comes from the left. For example, Claude makes the cards and Ollama checks your answers:

```
LLM_PROVIDER=ollama
OLLAMA_URL=http://192.168.1.20:11434
OLLAMA_MODEL=gemma4:12b
CARDS_PROVIDER=anthropic
ANTHROPIC_API_KEY=your-key
```

With Claude as card maker your notes are sent to Anthropic; the answers you type stay at home when Ollama checks them.
The app also makes questions that compare two topics. So new notes on one topic can send pieces of your other topics to
Anthropic too, also of topics you added when everything stayed at home.

Good to know:

- An API key alone sends nothing to Anthropic. Only `LLM_PROVIDER=anthropic` or `CARDS_PROVIDER=anthropic` does.
- `CARDS_MODEL` is a model of the kind that makes the cards. When you change `CARDS_PROVIDER`, check `CARDS_MODEL` too.
  When Claude would make the cards and `CARDS_MODEL` does not start with `claude`, the app does not start. Set
  `CARDS_PROVIDER=ollama` for a model of Ollama, or fill in a Claude model.
- `CARDS_OLLAMA_URL` is only for Ollama. When it is set and Claude would make the cards, the app does not start, so that
  your notes don't go to Anthropic by mistake. Set `CARDS_PROVIDER=ollama` to use that Ollama, or leave
  `CARDS_OLLAMA_URL` empty.
- When one model does not work, the app does not use the other one instead. It shows what is wrong.
- Cards you already have stay as they are. "Regenerate cards" makes new ones with the card maker of now. It first
  deletes the cards of those notes, with their answers in the history. So run `scripts/check_llm.py` before you press
  it, to know that the new model works.

Check that both work: `uv run python scripts/check_llm.py`. The Settings page of the app also says which model does
what.

## Running in Docker

How to start the app with Docker is in the [README](../README.md#run-it-with-docker). `.env` and the models are the same
as above, with these differences.

After a change in `.env`, run `docker compose up -d`. A restart of the container does not read the file again.

`DATABASE_URL` in `.env` is not used: in Docker the database is always `/data/daily_recall.db`.

In a container, `localhost` is the container itself. For Ollama on the same computer as Docker, use:

```
OLLAMA_URL=http://host.docker.internal:11434
```

The same goes for `CARDS_OLLAMA_URL`. On Linux, Ollama then has to accept connections from outside this computer
(`OLLAMA_HOST=0.0.0.0:11434`), because the container counts as another computer. If this computer has a firewall, it
must also let Docker's own network reach port 11434.

For Ollama on another computer, use its address, such as `http://192.168.1.20:11434`. A name that ends in `.local` may not
be found from a container.

To check that the model works, with the app running:

```
docker compose exec app python scripts/check_llm.py
```

### Take your notes along

To move the topics, cards and streak you already have into Docker, stop the app that runs without Docker. Then run this in
the project folder that has your `data/daily_recall.db`. If your file is called `data/book_recall.db`, from when the app
was called Book Recall, write that name after `/import/`. It **replaces** what is in the Docker version:

```
docker compose build
docker compose stop
docker compose run --rm --user root -v "$PWD/data:/import:ro" app install -o app -g app -m 644 /import/daily_recall.db /data/daily_recall.db
docker compose up -d
```

From then on use only the Docker version, because the two copies don't stay in sync.

## Going back to an older version

Topics were called books at first. A newer version converts such a database at its first start, after making a copy next
to it: `book_recall.before-topics.db` for `book_recall.db`.

- An older version does not start on a converted database: it stops with `no such column: note_sources.book_id`.
- To go back: stop the app, move the converted file away, give the copy (`book_recall.before-topics.db`) the original
  name, and start the older version. What you did after the conversion is not in the copy.

## Just trying out the app

With `LLM_PROVIDER=mock` the app uses no LLM at all. It makes simple cards with fixed rules and grades by counting words, so
you can see how everything works. If your `.env` has `CARDS_PROVIDER`, also make that one empty (`CARDS_PROVIDER=`), or
that model still makes your cards.
