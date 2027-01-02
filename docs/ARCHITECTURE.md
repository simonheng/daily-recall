# How Daily Recall works inside

For everyone who wants to read or change the code. What the app is and how to run it is in the
[README](../README.md).

## How it works

### From notes to cards

Notes are pasted, or uploaded as a `.md`, `.txt`, `.pdf` or `.pages` file. [importers.py](../quiz/notes/importers.py) gets the
plain text out of a file, and [routes/notes.py](../quiz/web/routes/notes.py) saves it with its topic.

The cards are then made in the background by [card_job.py](../quiz/generation/card_job.py), because a model can take minutes. It
splits the notes into sections of about 1,500 characters ([chunking.py](../quiz/notes/chunking.py)) and asks the model for
cards twice per section ([card_requests.py](../quiz/llm/card_requests.py)):

- once for multiple-choice and free-text cards, one for every idea worth remembering: usually 6 to 10, and never
  more than 10. A section often says "he" where the one before it has the name, so that one is sent along, only to
  say who the notes are about. A card about it is dropped, because its quote is not in the section.
- once for one card of a special type, such as sort into groups. The special types take turns.

Not every good card is worth a place in the quiz. When the normal cards of a section are saved, the model is asked, in
one more request, to rate each of them from 1 to 3 ([importance.py](../quiz/llm/importance.py)). The ones about a small
detail are set aside: they are in no quiz, and the topic page lists them under "Left out", where you can put them back.
Here the model may use what it knows besides your notes, because it only chooses: no question, answer or quote changes.
When the request fails, all cards stay.

The free-text cards that stay are then checked for a question that is unfair ([fairness.py](../quiz/llm/fairness.py)):
one to which another answer is right too, so that a reader who knows the subject would be marked wrong. The card maker
says which ones it suspects, and may use its own knowledge for that. The answer checker grades the other answer as if you
had typed it. When it is not accepted, the card maker writes a new question, which gets the same checks. A card for which
that does not work is left out, and "Left out" shows the other answer. The other answer never gets into a card. When a
request fails, the cards stay as they are. A card you answered, removed or edited meanwhile, or that the quiz is asking
right now, is not touched.

With this many cards, making them takes a while: on a small home computer about 1.5 minutes per section for the
normal cards (with 2 to 4 cards it was about 45 seconds), not counting the checks below.

Some cards cost one request more: the model is asked whether the card is good.

- An order, match, sort or defend-a-view card ([puzzle_checks.py](../quiz/llm/puzzle_checks.py)). Only a yes keeps it.
- Every free-text card ([free_text.py](../quiz/question_types/free_text.py)). What you type is compared with its
  answer, so that answer must hold what the question asks for and nothing more. The model does not get the notes
  here: with them in view it finds everything in the same sentence fitting. A card that does not answer its question
  is dropped. For a card with something extra it is asked for a shorter answer, in one more request. The app only
  takes it when it is a clean cut of the old one, from a comma, a semicolon or "and". Otherwise the card keeps its whole answer.

Every card is checked before it is saved ([checks.py](../quiz/cards/checks.py)). It must be complete, and all its quotes
must be in the notes. A quote has the words of the notes: models slip when they copy, and when one changed a word, the
card gets the whole sentence from the notes instead ([texts.py](../quiz/notes/texts.py)). Some types have a rule of their
own: a clue of "Who am I?" can't contain the answer. Cards that fail are dropped.

The app's own checks only see the form of a card, not whether it makes sense. That is what the extra request is for.
So a section often gives no puzzle or view, on purpose.

After the last section, [comparisons.py](../quiz/generation/comparisons.py) looks for sections of your other topics that go
well with the new notes. They become up to two questions that compare two topics.

Meanwhile the topic page shows how far it is, and the home page says which topics cards are being made for. Cards are
saved as soon as they are ready, so a later problem does not lose them. A free-text card, a puzzle or a view is ready
only after its check. A card that the check refuses drops only that card. When the request for that check fails (the
model gives no answer), the card is not saved, and for a free-text card neither are the free-text cards of the section
that still waited for their check. When the model answers a request for cards without a list of cards, the topic page
says so, and the other sections go on. If the app stops halfway, the notes are marked as failed at the next start, and
"Regenerate cards" starts again.

### Questions from the internet

The topic page has a button, "Generate 5 questions". It is the one way to get cards with facts that are not made from
your notes (the [timeline](#the-timeline) can also look up missing years), and nothing presses it for you: a search costs money. It works when the card maker is Claude, or the mock for the demo.

**One request per tap.** [ai_chosen_job.py](../quiz/generation/ai_chosen_job.py) runs it in the background. It sends the
title of the topic and all its questions, also removed and left-out ones, and not the notes. It asks for the basics that
those questions miss and for facts that show something bigger, not for trivia
([ai_chosen.py](../quiz/llm/ai_chosen.py)). Claude searches at most 3 times (`MAX_SEARCHES` in
[base.py](../quiz/llm/base.py)). When Claude pauses a long search, the app lets it go on, at most 3 times, and the limit
of 3 searches holds for all of it together. Nothing is repeated by itself: not after a failure, also not by the package
`anthropic`, and not after a restart, because a request that broke off can have cost money. The panel says so when the
connection broke off ([anthropic.py](../quiz/llm/anthropic.py)). The route checks that the button works and notes that a
search runs under one lock, so a double tap or a second device starts nothing more.

**Every question is checked** ([checks.py](../quiz/cards/checks.py)): a question, four different choices with the answer
among them, an explanation, and an address that is exactly one of the pages the search found. A question the topic has
already, apart from case and punctuation, is not saved. It is looked up when saving, so questions from notes that were
added meanwhile count too.

**The special source.** The cards belong to one `NoteSource` per topic with `ai_chosen` set and an empty text, made at
the first tap. That gives the search a status and an error, "interrupted" after a restart, and deletion along with its
topic. It is not notes: `Topic.notes` leaves it out, it can't be regenerated or deleted on its own, and with an empty
text it has no sections to compare. A restore is refused while a search runs, as while cards are made.

**Nothing left.** A search that worked and gave nothing new makes the button grey, with the reason
(`NoteSource.nothing_left`). New cards from notes of the topic make it work again. A search of which the check refused a
question does not show that nothing is left. A failure never makes it grey: the panel says what went wrong. It is a
failure, too, when the search found no pages, gave no answer after its last search, or every question was refused.
[ai_questions_panel.py](../quiz/web/ai_questions_panel.py) works out what the panel shows.

**Web pages are not trusted.** A page can hold instructions for the model. The model can only search: it can't open an
address of its own choice, so it can't pass your questions on through one. It never gets your notes. The app takes
nothing but the fixed form from it, at most 5 cards, the address must be from the search results, and all texts are
shown as plain text. What remains is a wrong or silly question, or a link to a bad page. For that there are the mark,
the host name next to the link, and **Remove**.

### The timeline

A topic marked as History or Philosophy has a panel "Timeline". Its one button, "Make timeline questions", reads the
notes for the people, events and empires in them with their years, looks up the years that are missing, and makes
questions that ask when they were. The panel lists what was found. Making cards asks nothing extra, so new notes are
"not read yet" until you tap. The button works with every card maker. It is grey while cards are made, and while "Place
in time" is switched off in Settings.

**Reading.** [timeline_job.py](../quiz/generation/timeline_job.py) reads the unread notes one after another in the
background. Notes are cut into pieces of at most 10,000 characters, one request each
([timeline.py](../quiz/llm/timeline.py)), and a later request is told the groups found so far, such as "Kings of
England", so that one group does not get two names. Notes are saved as a whole or not at all. When a request fails, the
reading stops, what was read stays, and the button tries again. The panel tells what went wrong. Like a search for
AI-chosen questions, a reading is started under a lock, so a double tap starts one, and a restore is refused while it runs.

**Every thing is checked** ([timeline/checks.py](../quiz/timeline/checks.py)), so that no year comes from the model's
own knowledge. The quote must be in the notes. It must hold the words that say the time, and for a person or an empire
also the name. The model's years must be numbers that those words can mean: "1914-18" means 1914 and 1918, and "the
fifth century BC" means the fifth century. "BC" or "AD" in the words counts before what the model says, except that in
"from 27 BC to 14" the one "BC" may be for the first year alone. A number such as "5th" that is no century is not a
year, a century above 21 is none, and a millennium or a stretch of time such as "200 years later" has no place on the
timeline. The end can't be before the start, and the name of an event can't hold its year. A thing that fails is dropped
and logged. People and empires without a year are kept, events without one are not.

The words for the time are saved without a leading "in", so "In 879" is "879", and the times of a question look alike.
"In or around 879" stays as it is.

**The list** ([entries.py](../quiz/timeline/entries.py)) is made when the page is shown: each name and kind once, in
order of time, with the time in the words of the notes, and the things without a year after them. When the notes give
one thing different years, it is left out. Exact years and a century do not differ, so the exact ones stay. Nor does an
event of one year differ from the same one over several years that starts in it. A person with years, such as when they
lived, is not listed a second time without years, such as when they ruled. The list is folded away, and an update
replaces only its number and its rows, so it stays as you left it.

**Missing years.** People and empires that the notes give no year are looked up on the internet after the reading, when
the card maker can search and AI-chosen questions are on. It is one request per tap, for at most 12 names, with at most
3 searches, and it gets the names and never the notes. So a topic whose notes have all their years costs nothing extra.
What comes back is checked as the cards from the internet are: the app takes only names it asked, years it can read and
a page that the search found, with words of that page that have the years. It writes the words for the time itself. The
list shows which years are from the internet, each with its link. The request is not made in the reading, because notes
are read in pieces: each piece would search, and the notes would be sent along with every search. The job is started
under the same lock as a reading, and its thread is what says that it runs, so a double tap or a second device starts
one. After a restart the button is there again. A failure is shown above the button and is never repeated by itself. The
rules are in [QUESTION-TYPES.md](QUESTION-TYPES.md#years-that-the-notes-dont-have).

**The questions** are made when the reading and the search are over, also after a failure, by the app and without a
model ([timeline_questions.py](../quiz/generation/timeline_questions.py)): it compares the years. Which things go in one
question, and when nothing is asked twice, is in [QUESTION-TYPES.md](QUESTION-TYPES.md#timeline). While AI-chosen
questions are off, they are made from the years of the notes alone. Each question holds its own names, times and quotes,
so nothing that happens to the list changes it. When another topic has a timeline too, a few [questions about both of
them](QUESTION-TYPES.md#questions-about-two-topics) are made as well. The panel says how many are new, and waits until
they are saved. After that it says that they are in "Timeline questions". With all notes read, all years looked up and
no question, it says that one takes at least three people, or three events, whose years give a clear order.

Questions can be missing although all notes are read, such as after deleting the notes that a question belonged to, when
other notes have the same things. The page sees that by working out the new questions, and then has the button too. A
tap starts the same job, which then only makes them, without a model.

What was read belongs to the notes, so deleting them or their topic deletes it. "Regenerate cards" leaves it as it is,
with the timeline questions, because the notes are the same; when it asks you to confirm, it says so. Without its category a topic has no panel and gets no new
questions. What was read and the questions it has stay.

### The daily quiz

[sessions.py](../quiz/sessions.py) chooses the cards: the ones that are due first, those due longest first, then new
ones. Cards that are equally urgent come in random order: those due on the same quiz day, and all new ones, from all
topics. The order is drawn when a quiz starts. Types switched off in Settings are left out, and so are AI-chosen cards
while those are off. There is at most one long question a day (compare
across topics or defend a view), and it comes last. A card is due for the whole quiz day in which its due time falls,
and a card already answered today is not chosen again.

The chosen cards are saved as today's quiz ([daily_quiz.py](../quiz/daily_quiz.py)). All devices share it, so a quiz started
on the phone goes on at the same card on a computer. The list stays the same until the quiz is done, also when new cards
are made meanwhile. A card that was removed, left out or deleted since is skipped. After it, you can do an extra round
with other cards.

Tap questions are checked by the app itself. A typed answer goes to the answer checker
([grading.py](../quiz/llm/grading.py)), which suggests a rating: how well you knew it, from "Not at all" through
"Partly" and "Well" to "Perfectly". You decide: the suggested one is selected, and you can select another. For "Who am
I?" the number of clues you needed gives the suggestion. In the code these are Again, Hard, Good and Easy.

"Next" saves the answer with the selected rating and moves on to the next card. [scheduler.py](../quiz/scheduler.py) works out
when the card comes back, with the spaced repetition method FSRS. After the last card, the day counts for your streak. A
day runs until 4 in the morning.

The schedule is in whole days, because there is one quiz a day: a card that FSRS would show again after some minutes
would only be seen the next day, and the ratings would seem to do the same. So the learning steps of minutes are off, and
so is fuzzing, which moves due times a little at random. FSRS counts quiz days, not hours, so it does not matter at what
time of day you do the quiz. A card you did not know at all comes back the next day. A card you knew well waits at least
2 days, and one you knew perfectly at least 4, also when you missed it a few times before. For the questions the app
checks itself, the answer page says when the card comes back.

## Architecture

```
browser on a phone or a computer
      |  taps and forms       ^  pages, or pieces of a page
      v                       |
quiz/web/      routes and templates
      |
      v
quiz/          the core: cards, question types, today's quiz   <-->   quiz/llm/   prompts and the model
      |
      v
data/          one SQLite file
```

A route in `quiz/web/` reads the form, asks the core to do the work, and shows the result with a template. The core
decides which cards you get, whether an answer is right and when a card comes back. It knows nothing about web pages and
never imports from `quiz/web/`, so its rules can be tested without a browser.

### Pages

The server makes the HTML, and the browser keeps no data of its own. There is no JavaScript except
[HTMX](https://htmx.org), and there are four kinds of requests:

- **Going to another page** is a normal link or form. The button "Start today's quiz" sends a form, and the server answers
  by sending the browser on to the quiz page.
- **Changing a part of the page** goes through HTMX. A tap in the quiz sends a small request, the server returns only the
  HTML of the question, and HTMX puts it in place.
- **Asking how far it is** happens while cards are being made: the topic page every 2 seconds, the home page every 5. So
  do the panels about the timeline while notes are read and years looked up, and about AI-chosen questions while it
  searches, each with an update of its own. The address says what the page shows now, so the server can answer "nothing changed" and HTMX
  leaves the page alone. When notes are done, the search is over or the timeline questions are made, the answer brings
  the panels with the result and says that the cards changed, and the page then asks for its lists, as below. The form to
  add notes is never part of an update, so what you are typing there stays. Cards can also be made, or fail, before the
  topic page has loaded. So adding notes leads to `/topics/5?added=12`, and the page says on top what came of those notes.
  And when the Back button brings the topic page from the browser's cache, it loads itself again, because its button
  would still say "Adding…".
- **Searching while typing** is the field "Search cards" on top of each folded section of cards on the topic page:
  "Cards from your notes", "AI-chosen cards" and "Timeline questions". It asks for `/topics/5/cards/notes?search=…` (or
  `…/ai-chosen`, `…/timeline`) 0.3
  seconds after the last key, and a newer request of the same field stops the older one. The answer is the results or the
  whole list of that section, and for their own places its two numbers. It is also how the page is refreshed: whatever
  changes the cards, such as Remove or Put back, answers with the header `HX-Trigger`, and every field then asks for its
  list with what is in it. The answer for the notes also brings the list of notes and the left-out cards, and the other
  ones never do, so two answers can't undo each other. The panels stay open or folded. A topic
  without AI-chosen cards has their section on the page too, hidden by the style sheet, so it can appear without a reload.
  So does a topic with a timeline for its timeline questions.
  [card_sections.py](../quiz/web/card_sections.py) says which cards are in which section.

The colours are in [style.css](../quiz/web/static/style.css), one block of variables per colour scheme, and nowhere else.
`data-scheme` on `<html>` says which block counts. [helpers.py](../quiz/web/helpers.py) gives every whole page the scheme
chosen on the settings page, so no route has to. A new scheme is a block there and a name in
[preferences.py](../quiz/preferences.py). The tests check that the two match and that all text can be read.

[quiz_pages.py](../quiz/web/quiz_pages.py) makes the quiz pages and their pieces from the same templates:
[quiz.html](../quiz/web/templates/quiz.html) is the page around the question, and the question inside it is the piece that
HTMX replaces.

A half-finished puzzle, the clues seen so far or a debate exist only in the open page, in hidden form fields that go along
with every tap. So do a typed answer and the model's feedback on it, until you tap "Next". The database holds finished
answers only. On another device, such a question starts from its beginning.

### Other websites

The app has no login, so a harmful website that is open in a browser at home could send a form to the app's address,
for example to delete a topic. [other_websites.py](../quiz/web/other_websites.py) refuses that, before any route runs and
before the body is read. It checks every request that can change something, which is all methods except GET, HEAD and
OPTIONS, so a new form is covered without doing anything. So a GET route must not change anything that a link from
elsewhere could misuse.

The browser says where a request comes from, in one of two headers:

1. `Sec-Fetch-Site`: only `same-origin` and `none` are allowed. `same-site` is not, because another port on the same
   machine is another website.
2. Browsers leave that one out on plain `http` addresses such as `http://192.168.1.20:8000`. Then the host and port of
   `Origin` must be those of the `Host` header. So a reverse proxy in front of the app has to pass on the `Host` header as
   the browser sent it. The scheme is not compared, so the proxy may end `https`.

A request with neither header is allowed: it comes from curl or a script, as every current browser sends `Origin` with a
form. A refused request gets status 403 and a page that says why. HTMX does not put such an answer on the page. Reading
is not checked, so a dashboard on another site can show the app in an iframe, and the forms in it are the app's own.

This does not help against a website that points its own domain name at the app's address (DNS rebinding): to the
browser and to the app, its requests are then the app's own.

### History

`/history` lists the quiz days with answers, and `/history/2026-12-27` shows the answers of one day. Both only read
([history.py](../quiz/history.py)). They are made from the saved reviews, so their count for today is the number on the
home page. A removed card is only hidden from quizzes, so its answers stay, and you can put it back: find it with the
search in its section of cards on the page of its topic. It keeps its schedule, so when its day has passed it is due at once. Deleting
a topic or notes, or "Regenerate cards", deletes the cards and with them their answers. "Regenerate cards" leaves the
timeline questions of the notes. What a typed answer got as feedback from the model is saved with the review.

### Question types

Every card has a question, an answer and a quote. The one exception is an [AI-chosen
card](QUESTION-TYPES.md#ai-chosen-cards): a multiple-choice card with a fact from the internet, with an empty quote, and
an explanation and a link instead (see [Questions from the internet](#questions-from-the-internet)). A timeline question
with a year from the internet has its quotes, is marked as AI-chosen too, and keeps the link in its content. The class of a
question type describes what it has *besides* those. A sort card also has groups and statements, so
[SortGroups](../quiz/question_types/sort_groups.py) says how they are checked, edited and shown. A free-text card has
nothing extra, so [FreeText](../quiz/question_types/free_text.py) is almost empty.

```
QuestionType              a normal card
├── MultipleChoice
├── SameTime
├── SpotMistake
├── PlacementQuestion     things are put in places, with a second try
│   ├── OrderEvents
│   ├── MatchPairs
│   ├── TimelineOrder
│   └── SortGroups
└── TypedQuestion         the answer is typed, and rated by the user
    ├── FreeText
    ├── WhoAmI
    ├── CompareTopics
    └── DefendView
```

An object of such a class is the content of one card. [registry.py](../quiz/question_types/registry.py) makes it from what is
stored in the database. The rest of the app asks that object, and does not need to know which type it has:

| The app asks | For a sort card, the answer is |
|---|---|
| `content.quotes()` | One quote per statement. All of them must be in the notes, and `content.with_quotes()` puts in the words of the notes |
| `content.solution()` | Each group with its statements, in words |
| `content.editable_texts()` | The names of the groups and the texts of the statements |
| `content.first_step(card)` | What the question page needs before the first tap |

[base.py](../quiz/question_types/base.py) has all these questions with their normal answer, which is mostly "nothing special".
The rules of each type, and how a new one is added, are in [docs/QUESTION-TYPES.md](QUESTION-TYPES.md).

### Answering a question

Every route that answers a card gets the current question as a ready-made object, from `open_question()` in
[current_question.py](../quiz/web/current_question.py). One request goes like this:

1. `open_question()` opens the database and finds the card the quiz is on.
2. If the form is about another card, the route does not run and the current card is shown. So a double tap, an old tab or
   a second device does no harm.
3. The route runs. With `must_be` it names the question types that can send its form, and gets the content of the card. Then
   it works out what comes next. An answer that is finished is saved with `save()`, which also moves the quiz on.
4. Everything the route changed is saved, or undone when it failed.
5. The page is sent. Because saving comes first, "This card comes back in 2 days." on the page is always true.

A form can hold anything. A value that can't come from the page, or a form of another question type, is refused with
status 422, and nothing is saved.

### Language model

Every model has one method, `complete_json(system, user, schema)`: two texts and the form of the answer go in, a dictionary
comes out. [Ollama](../quiz/llm/ollama.py), [Claude](../quiz/llm/anthropic.py), [OpenAI](../quiz/llm/openai.py) and
the [mock](../quiz/llm/mock.py) for the demo all have it. The code that asks something does not know which model
answers.

Claude and the mock have a second method, `search_and_complete_json`: the model searches the internet before it answers,
and the pages it found come with the answer. The code calls such a model a `WebSearcher`
([base.py](../quiz/llm/base.py)), and only the requests for AI-chosen cards and for the missing years of a timeline use it.

There are two roles. The **card maker** is asked for almost everything while cards are being made: the cards, their
checks, shorter answers, which cards are small details, which questions are unfair and how to rewrite them, and
comparisons. It also reads the notes for a timeline and looks up
its missing years. The **answer checker** is asked for everything in a quiz: the grade, a guess, the objection and the verdict
of a debate. It has one job while cards are made: grading the other answer to a question that may be unfair. `.env` says for each role which provider and model
it has ([config.py](../quiz/config.py)), and usually both are the same. The app and the scripts do not start until all
that the two roles need is filled in: one message names what is missing. When one model fails, the app does not try the
other: that could send notes to Anthropic or OpenAI unasked.

Ollama, Claude and OpenAI are all given the form of the answer to keep to. Claude does not know every part of such a
form, such as the most items a list may have. The package `anthropic` turns that part into words, and a puzzle with too
many items is dropped by the app's own checks. OpenAI only takes a form in which every object lists all it has and
allows nothing more, so all forms are written that way ([schemas.py](../quiz/llm/schemas.py)). The app sends OpenAI its
one request itself, without a package, and asks it not to store what the model writes.

Ollama's answer is read while the model writes it ([ollama_stream.py](../quiz/llm/ollama_stream.py)). Some models write a
complete answer and then only blank characters without end. The app stops reading there, which stops the model too, and
adds the closing brackets that are missing. An answer also ends after a fixed number of tokens at the latest.

The model is never simply believed. Its cards are checked, and its grades are suggestions.

Each real provider reports the tokens of a request to a function it gets when it is made. The app saves them per role.
When the database is busy that count is lost, so that an answer never waits for it
([token_counts.py](../quiz/token_counts.py)). The mock and the programs in `scripts/` count nothing.

### Database

| Table | One row is |
|---|---|
| `Topic` | What notes are about, such as a book, an article or a course, and the categories you marked it with |
| `NoteSource` | One paste or uploaded file, with its text, how far making cards is and whether it was read for the timeline. Or the special source of a topic for its AI-chosen cards, with an empty text |
| `TimelineEntry` | A person, event or empire that notes are about, with its years and the quote of the notes, or the page on the internet, that says them |
| `Card` | One question, with its schedule |
| `Review` | One answer, with its rating and, for a typed answer, the model's feedback |
| `StudyDay` | A day on which the quiz was finished |
| `DailyQuiz` | The quiz of one day: its cards and how many are done |
| `Preferences` | The settings: questions a day, question types, whether AI-chosen cards are asked, and the colour scheme. There is one row at most |
| `TokenCount` | The tokens one role has used since its first count, read and written. There is a row per role, once something was counted |

The tables are in [models.py](../quiz/models.py). All question types share the `Card` table. What only one type needs, such as
the events to put in order, is JSON in the column `content`, and the class of the type checks it.

A topic can have categories, such as History, which you tick when you add or edit it. Nothing guesses them, and a topic
needs none. [categories.py](../quiz/categories.py) has the list, and which of them give a [timeline](#the-timeline).
`Topic.categories` holds their names. A name that is not in the list is not saved and not shown.

The core changes rows but does not save them by itself. The code that opened the database does, and it saves everything
together or nothing at all ([db.py](../quiz/db.py)). So a rating is never saved without the step to the next card. At every
start, [migrations.py](../quiz/migrations.py) brings a database from an older version of the app up to date.

A job in the background has no database session open while it waits for a model, which can take minutes. Afterwards it looks
again whether what it wants to change is still there: notes can be deleted meanwhile, and cards answered or edited.

The database has a number, `DATABASE_VERSION`, which SQLite keeps in the file (`PRAGMA user_version`). It is 0 in a
database from before the numbers, and every change to the tables, or to rows that are there, raises it, as does a new
kind of card, which an older app can't read. A database with tables and a lower number is copied before it is updated.
The copy, the missing tables and columns and the new number all happen under one write lock: all of it, or nothing, and
then the app does not start. A database from a newer version starts and keeps its number. The update steps look at what
is missing, not at the number. The oldest database they update is one of the first published version. To use an older
version of the app again, see [docs/SETUP-LLM.md](SETUP-LLM.md#going-back-to-an-older-version).

A copy made before an update or a restore is next to the database, with the local time in its name
(`daily_recall.before-update-2026-12-30-141205.db`, or `before-restore`). The newest three of each stay. People keep files
of their own there too, so [copies.py](../quiz/copies.py) only lists and deletes files whose whole name is one it gives its
copies.

**Download backup** in Settings sends the whole database as one file: a copy made in a temporary folder with SQLite's own
backup, which has all of a save or none of it. The copy is deleted after it is sent.

**Restore a backup** takes two steps ([backup.py](../quiz/backup.py)). First the file, or a copy the app made, is checked
in a temporary folder: is it a database of this app, intact and not from a newer version? It is brought up to date as at a
start, and every value is read and has to be of the right type, JSON also of the right shape. Then a page shows what is in
the app and what is in the file. Only that page has the random token that "Replace everything" sends, so another website
can't restore. Under one write lock the app copies what is there and replaces the rows of every table. The database file is
never swapped, because open connections would go on writing to the old one. All of it happens, or nothing. While cards are
being made or notes are read it refuses, as that job would add to the restored notes. The checked file is removed after the restore, or
when the app shuts down, and an old confirmation page restores nothing a second time.

The database is `data/daily_recall.db`, unless `DATABASE_URL` in `.env` names another one.

## Files

```
quiz/                 the app, without web pages
quiz/notes/           from a file to clean pieces of text
quiz/question_types/  one file per question type
quiz/cards/           what holds for every card
quiz/timeline/        the rules of the timeline, and what the database has of it
quiz/generation/      from notes to saved cards
quiz/llm/             the language models, and the requests to them that are not about one question type
quiz/web/             pages, forms and what they do
samples/              two example notes, to try it with
scripts/              small tools to run by hand
tests/                mostly one test file per module
docs/                 guides
data/                 your notes and progress (not in git)
```

[Dockerfile](../Dockerfile), [docker-compose.yml](../docker-compose.yml) and [.dockerignore](../.dockerignore) are for running it
with Docker. With Docker your notes are not in `data/` but in a volume.

**1. Core: `quiz/`**

| File | What it does |
|---|---|
| [models.py](../quiz/models.py) | The database tables |
| [categories.py](../quiz/categories.py) | The categories a topic can be marked with |
| [scheduler.py](../quiz/scheduler.py) | When a card comes back. A thin layer around the `fsrs` package, in whole quiz days |
| [quiz_days.py](../quiz/quiz_days.py) | The time now, and the quiz day, which runs from 4 in the morning to 4 in the morning |
| [sessions.py](../quiz/sessions.py) | Chooses today's cards and draws their order, saves reviews, counts the streak |
| [history.py](../quiz/history.py) | The answers of every quiz day, to look back at. Also which reviews belong to a quiz day |
| [daily_quiz.py](../quiz/daily_quiz.py) | Today's quiz, shared by all devices: starting it, its current card, moving on |
| [library.py](../quiz/library.py) | Adding, editing and deleting topics and notes, how far the cards of notes are, and the source of the AI-chosen questions |
| [preferences.py](../quiz/preferences.py) | What the settings page saves |
| [token_counts.py](../quiz/token_counts.py) | The tokens used by the card maker and the answer checker: adding to them without ever waiting, and loading them |
| [config.py](../quiz/config.py) | What `.env` sets: the database, and the card maker and answer checker |
| [db.py](../quiz/db.py), [migrations.py](../quiz/migrations.py) | Open the database and update older ones |
| [copies.py](../quiz/copies.py) | Copies of the database: making them, and deleting the old ones |
| [backup.py](../quiz/backup.py) | The backup: checking such a file and restoring it |

From a file to clean pieces of text, in `quiz/notes/`:

| File | What it does |
|---|---|
| [importers.py](../quiz/notes/importers.py), [pages_document.py](../quiz/notes/pages_document.py) | Get plain text out of `.md`, `.txt`, `.pdf` and `.pages` files |
| [chunking.py](../quiz/notes/chunking.py) | Splits notes into sections of about 1,500 characters |
| [texts.py](../quiz/notes/texts.py) | Compares texts: do two say the same, is a quote really in the notes, and what may a card quote? Also puts a text on one line |

The question types, in `quiz/question_types/`:

| File | What it does |
|---|---|
| [base.py](../quiz/question_types/base.py) | What every type has and can do: its name, label and prompt, its quotes and checks, its texts in the edit form and what its question page needs. Also `TypedQuestion`, the base of the types where you type the answer |
| [kinds.py](../quiz/question_types/kinds.py) | Only the names of the types, such as `Kind.SORT_GROUPS` |
| [registry.py](../quiz/question_types/registry.py) | The list of all types, and `load_content()`, which turns a card's stored content into an object of its type |
| [placement.py](../quiz/question_types/placement.py) | `PlacementQuestion`, the base of order, match, timeline and sort: placing things, checking them, the second try |
| [one_retry.py](../quiz/question_types/one_retry.py) | The rating of order, match, timeline, sort and spot the mistake: Good, Hard or Again after one or two tries |
| [multiple_choice.py](../quiz/question_types/multiple_choice.py), [free_text.py](../quiz/question_types/free_text.py) | Multiple choice, free text |
| [order_events.py](../quiz/question_types/order_events.py), [match_pairs.py](../quiz/question_types/match_pairs.py), [sort_groups.py](../quiz/question_types/sort_groups.py) | Order events, match pairs, sort into groups |
| [timeline_order.py](../quiz/question_types/timeline_order.py) | Place in time: names to tap to their times, from the timeline. Also "What came first?", about two topics |
| [same_time.py](../quiz/question_types/same_time.py) | Around the same time: who or what of another topic was there then, from two timelines |
| [spot_mistake.py](../quiz/question_types/spot_mistake.py), [who_am_i.py](../quiz/question_types/who_am_i.py) | Spot the mistake, who or what am I |
| [compare_topics.py](../quiz/question_types/compare_topics.py), [defend_view.py](../quiz/question_types/defend_view.py) | Compare across topics, defend a view |

What holds for every card, in `quiz/cards/`:

| File | What it does |
|---|---|
| [checks.py](../quiz/cards/checks.py) | Is a new card complete, and are its quotes in the notes, or for an AI-chosen card: did the search find its page? |
| [new_card.py](../quiz/cards/new_card.py) | The row of a new card, with its first schedule, for every card that is saved |
| [states.py](../quiz/cards/states.py) | Removing a card, setting it aside and putting it back, and the lists of a topic's cards: all, or those left out |
| [editing.py](../quiz/cards/editing.py) | The edit form: what you can change in a card, and what is refused |
| [search.py](../quiz/cards/search.py) | Finds, among the cards of a section, those with the words you type, also removed and left-out ones |

The timeline, in `quiz/timeline/`. Only `database.py` knows the database, and no question type imports the package. Inside it,
imports go one way: `time_words.py`, then `entries.py`, then `checks.py` and `ordering.py`, then `between_topics.py`.

| File | What it does |
|---|---|
| [time_words.py](../quiz/timeline/time_words.py) | What the words of a time mean: numbers, ordinals, eras and the years they cover |
| [checks.py](../quiz/timeline/checks.py) | What is kept of what a model wrote about a thing and its years |
| [entries.py](../quiz/timeline/entries.py) | One list out of many entries: each thing once, whose years are looked up, and what a search found for them |
| [ordering.py](../quiz/timeline/ordering.py) | Which things have a clear order, and which of them each question asks |
| [between_topics.py](../quiz/timeline/between_topics.py) | Which things of two timelines can be in one question, and which it asks |
| [database.py](../quiz/timeline/database.py) | What the database has of the timeline: its entries, the reading of the notes and the questions made from it |

From notes to saved cards, in `quiz/generation/`:

| File | What it does |
|---|---|
| [background.py](../quiz/generation/background.py) | What every job in the background needs: its thread, finding its notes again, and the message when it can't go on, also after a restart |
| [card_job.py](../quiz/generation/card_job.py) | Makes the cards in the background after you add notes |
| [ai_chosen_job.py](../quiz/generation/ai_chosen_job.py) | Searches the internet for AI-chosen questions in the background, once for each tap, and saves the new ones |
| [timeline_job.py](../quiz/generation/timeline_job.py) | Reads the unread notes of a topic for its timeline, looks up the missing years and makes its questions, in the background after a tap |
| [timeline_questions.py](../quiz/generation/timeline_questions.py) | Makes the timeline questions from what was read, without a model |
| [comparisons.py](../quiz/generation/comparisons.py) | Finds sections of two topics that are worth comparing |

**2. Language model: `quiz/llm/`**

| File | What it does |
|---|---|
| [base.py](../quiz/llm/base.py) | The one method every model has, and the one that only some have to search the internet |
| [providers.py](../quiz/llm/providers.py) | Makes the card maker and the answer checker that `.env` asks for |
| [ollama.py](../quiz/llm/ollama.py), [anthropic.py](../quiz/llm/anthropic.py), [openai.py](../quiz/llm/openai.py) | The three real ones |
| [ollama_stream.py](../quiz/llm/ollama_stream.py) | Reads Ollama's answer while it is written, and ends one that only goes on with blanks |
| [mock.py](../quiz/llm/mock.py), [mock_cards.py](../quiz/llm/mock_cards.py) | No model, only rules. For the demo |
| [fake.py](../quiz/llm/fake.py) | Prepared answers, for the tests |
| [card_prompts.py](../quiz/llm/card_prompts.py) | What all card prompts share, and the prompt for multiple choice and free text. The others are with their type |
| [answer_prompts.py](../quiz/llm/answer_prompts.py) | The prompt that grades what you typed. Checking a guess, the debate and the check of a new free-text card are with their type |
| [schemas.py](../quiz/llm/schemas.py) | Small helpers to describe the form of the model's answers |
| [card_requests.py](../quiz/llm/card_requests.py) | Asks the model for cards |
| [importance.py](../quiz/llm/importance.py) | Asks the model which normal cards are about small details |
| [fairness.py](../quiz/llm/fairness.py) | Is another answer to a new typed question right too? Rewrites the question, or says to leave the card out |
| [numbered_cards.py](../quiz/llm/numbered_cards.py) | How the rating and the fairness check send a section's cards in one request, and read the answer |
| [puzzle_checks.py](../quiz/llm/puzzle_checks.py) | Asks the model whether a new order, match or sort puzzle, or a view to defend, is good. What it asks about each is with its type |
| [grading.py](../quiz/llm/grading.py) | Grades a typed answer |
| [ai_chosen.py](../quiz/llm/ai_chosen.py) | Asks the card maker to search the internet for basics and bigger facts that the topic's questions miss |
| [timeline.py](../quiz/llm/timeline.py) | Asks the card maker for the people, events and empires in notes, with their years, and to search for those that are missing |

**3. Web: `quiz/web/`**

| File | What it does |
|---|---|
| [app.py](../quiz/web/app.py) | Puts the app together |
| [other_websites.py](../quiz/web/other_websites.py) | Refuses changes that another website asks for |
| [helpers.py](../quiz/web/helpers.py) | Shared by the routes: database, templates, the colour scheme of a page, dates, the two models |
| [routes/](../quiz/web/routes/) | One file per group of pages. Three are the quiz: `quiz.py` (home page, start, next, rate, remove, and the types with four choices: multiple choice and around the same time), `puzzles.py` (the other tap questions) and `typed_answers.py` (what you type). `topics.py` has the topics and the page of one, `notes.py` the notes of a topic and the update while cards are made from them, `topic_panels.py` the buttons of the panels about the timeline and AI-chosen questions, and their updates. `history.py` has the two history pages, `backup.py` downloading and restoring a backup |
| [current_question.py](../quiz/web/current_question.py) | How a route that answers a card starts: with the current question as one object |
| [quiz_pages.py](../quiz/web/quiz_pages.py) | Makes the quiz pages: question, answer and done screen |
| [making_panel.py](../quiz/web/making_panel.py) | What the panel on top of the topic page shows: how far the cards of new notes are, and what came of those that are done |
| [timeline_panel.py](../quiz/web/timeline_panel.py) | What the panel "Timeline" on the topic page shows: the button, or that its work goes on, how many questions are new, and the list |
| [ai_questions_panel.py](../quiz/web/ai_questions_panel.py) | What the panel about AI-chosen questions on the topic page shows: the button, why it is grey, or the search |
| [card_sections.py](../quiz/web/card_sections.py) | The sections of cards on the topic page: which cards each one has, and what its list shows |
| [templates/](../quiz/web/templates/) | The HTML. Each question type has one file in `questions/` and one in `answers/`; match pairs and timeline share their form, `partials/match_places.html`. A few have one in `asked/`, which the history and the lists of cards on the topic page show with the question |
| [static/](../quiz/web/static/) | The style sheet with its colour schemes, and a copy of HTMX so the app also works without internet. The style sheet's address changes with its content, so a browser does not keep an old copy after an update |

## Tests

```bash
uv run pytest -q
```

No test uses the internet or a real model. There are two kinds:

- **Per module:** for example, does `build_daily_session()` choose the right cards?
- **Through the pages:** [tests/quiz_page.py](../tests/quiz_page.py) reads a page as a user would, chooses radio buttons and taps
  buttons by their label: `page.choose("Well").tap("Next")`. These tests break when a page offers a wrong next step. They don't run HTMX
  itself.

`uv run ruff check .` and `uv run ruff format .` keep the style the same everywhere.
