# Daily Recall

Daily Recall turns your notes into a short daily quiz, at home and on your own hardware. You add notes on a book, an
article, a course or anything else. A language model writes questions from them, and every day you answer about ten.
Questions you find hard come back sooner, questions you know come back later.

It is made for a home server next to [Home Assistant](https://www.home-assistant.io/), and for a phone in your hand.

- **Questions come from your notes.** Every card made from them stores its quote, and a card whose quote is not in the
  notes is thrown away. With Claude you can also ask for extra questions from the internet. Those are marked "AI-chosen"
  and link to their source.
- **Eleven types of questions**, from multiple choice and putting events in order to defending a view against an objection.
- **Say what a topic is about.** You can mark it as History, Philosophy, both or neither. The topic's page shows it.
- **A timeline** for such a topic: questions that ask when people lived or ruled and when things happened, such as which
  king of England ruled from 1485 to 1509. You tap a button for it, the model that makes the cards reads each of your
  notes once, and the app makes the questions from the years that are in them. These are the "Place in time" questions.
  With Claude, the same tap looks up years that your notes don't have. Those are marked "AI-chosen", link to their source
  and cost extra.
  With two such topics, say England and France, it also asks what came first and who ruled around the same time.
- **Your notes can stay at home.** It works with [Ollama](https://ollama.com) on a computer in your house, or with
  Claude or OpenAI if you prefer that. One model can also make the cards and another check your answers.
- **The quiz works without the model.** If it can't be reached, you see the right answer and rate yourself.
- **Look back.** For every day: the questions you got, what you answered and how well you knew it.
- **Light.** One container with one small database file.

## Home Assistant

**There is no Home Assistant app yet.** For now you run Daily Recall with Docker, next to Home Assistant. Planned are:

- an app that you install from Home Assistant and open from the sidebar, with Home Assistant's own login,
- sensors for the cards that are due, your streak, and whether today's quiz is done, so that an automation can remind you.

Until then you can add the address of the Docker version to the sidebar yourself, as a dashboard of the type *Webpage*. If
you open Home Assistant over `https`, your browser may refuse to show a page that uses `http`.

## Run it with Docker

You need Docker with Compose.

1. Get the code and make your settings file:

   ```bash
   git clone https://github.com/simonheng/daily-recall.git
   cd daily-recall
   cp .env.example .env
   ```

2. In `.env`, choose the language model. [docs/SETUP-LLM.md](docs/SETUP-LLM.md#running-in-docker) explains how to connect
   Ollama, Claude or OpenAI.
3. In `.env`, also set your time zone, because a quiz day ends at 4 in the morning. Without it the time zone is UTC:

   ```
   TZ=Europe/London
   ```

4. Is port 8000 already used on this computer? Then choose another one in `.env`, such as `APP_PORT=8012`, and open that
   one instead of 8000.
5. Start it, and open http://localhost:8000:

   ```bash
   docker compose up -d --build
   ```

> **Who can use it?** There is no password. Everyone on your network can open port 8000, read, delete, download and
> replace all your notes, and spend your credit if you use Claude or OpenAI. Use it on a home network only, and never
> forward the port in your router.

The app refuses forms that another website sends to it. If you put a reverse proxy in front of the app, let the proxy pass
on the `Host` header, or your own forms can be refused too.

**Update:** run `git pull`, then `docker compose up -d --build` again.

**Your data** is one file, `/data/daily_recall.db`, in the Docker volume `daily-recall_data`. It stays when you update or
run `docker compose down`. `docker compose down -v` deletes it. To make a backup, open **Settings** and tap **Download
backup**. Keep that file on another device: the copies the app makes itself are on the same disk as your notes. To put a
backup back, choose it under **Restore a backup** on the same page. You first see what is in it. Then it replaces
everything in the app.

Before an update changes the database, and before a restore, the app saves a copy next to it, and keeps the last three of
each. **Settings** lists them under **Earlier copies**, with a button to go back to one.

When the app does not start any more, first see why: `docker compose logs app`. A wrong setting or a full disk does not
need an older copy. If you do need one, put it back in a terminal. The second command lists the copies, with their dates in
the names. The third one keeps the database of now too, as `replaced-` and a number:

```bash
docker compose stop
docker compose run --rm app ls /data
docker compose run --rm app sh -c '
  cd /data && cp NAME-OF-THE-COPY.db new.db && old=replaced-$(date +%s) &&
  for end in db db-journal; do [ ! -e daily_recall.$end ] || mv daily_recall.$end $old.$end; done &&
  mv new.db daily_recall.db'
docker compose start
```

After an update, first get the version from before, as in
[Going back to an older version](docs/SETUP-LLM.md#going-back-to-an-older-version).

**Moving to another device**

1. On the old device, open **Settings** and tap **Download backup**.
2. Install the app on the new device, as above, with its own `.env` and keys: a backup has none of them. It has to be the
   same version of the app as on the old device, or a newer one.
3. Open the new one, go to **Settings**, choose the file and tap **Check this backup**, and then **Replace everything**.

From then on use only the new one, because the two don't stay in sync.

### Try it without a language model

The app then makes simple questions with fixed rules, which is enough to see how everything works:

```bash
docker build -t daily-recall .
docker run --rm -p 8001:8000 -e CARD_LLM_PROVIDER=mock -e ANSWER_LLM_PROVIDER=mock daily-recall
```

Open http://localhost:8001. There are two example notes in [samples/](samples/). Ctrl+C stops it, and everything you added
is gone.

## Run it without Docker

You need [uv](https://docs.astral.sh/uv/). This starts it without a language model:

```bash
uv sync
CARD_LLM_PROVIDER=mock ANSWER_LLM_PROVIDER=mock uv run uvicorn quiz.web.app:app --port 8000
```

Open http://localhost:8000. With a `.env` file, made as above, you can leave out the two `..._PROVIDER=mock` settings,
and the app uses the models of that file. Your notes are in the folder `data`. To open the app on your phone too, add
`--host 0.0.0.0`.

## Documentation

| Document | What is in it |
|---|---|
| [docs/SETUP-LLM.md](docs/SETUP-LLM.md) | Connecting Ollama, Claude or OpenAI |
| [docs/QUESTION-TYPES.md](docs/QUESTION-TYPES.md) | The rules of each question type |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | How the code works, with a list of the files |

It is built with Python, FastAPI, Jinja2, HTMX and SQLite. `uv run pytest -q` runs the tests, without the internet or a
model.

## License

[MIT](LICENSE)
